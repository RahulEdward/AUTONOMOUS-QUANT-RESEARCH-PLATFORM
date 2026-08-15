"""Layered configuration resolution.

The loader turns a set of sources into one validated :class:`PlatformConfig`.
Its whole job is precedence, and the precedence order is fixed:

===  ==========================  ==================================================
  1  model defaults              Declared in :mod:`aqrp.config.models`.
  2  ``config/base.yaml``        Settings true for every environment.
  3  ``config/<profile>.yaml``   Differences that define the environment.
  4  ``config/local.yaml``       A developer's private overrides. Never committed.
  5  ``.env``                    Local variables kept out of the shell profile.
  6  environment variables       What a container orchestrator injects.
  7  runtime overrides           ``--set key=value`` on the command line.
===  ==========================  ==================================================

Higher layers win, mapping-by-mapping (see
:func:`~aqrp.utils.collections.deep_merge`). The ordering encodes one
principle: **the more specific to this exact invocation a value is, the more
authority it has**. A flag typed by an operator beats a file committed months
ago, and both beat a default.

Every load records provenance - which layers existed, which contributed - and
that record is written to the log and into experiment metadata, so the question
"what configuration produced this result?" always has an answer.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError as PydanticValidationError

from aqrp.config.models import PathsConfig, PlatformConfig
from aqrp.config.profiles import Profile, resolve_profile
from aqrp.config.sources import (
    ConfigSource,
    DotEnvSource,
    EnvironmentSource,
    JsonFileSource,
    MappingSource,
    YamlFileSource,
)
from aqrp.config.versioning import migrate
from aqrp.core.constants import CONFIG_DIR_NAME, DEFAULT_PROFILE, ENV_CONFIG_DIR, ENV_PROFILE
from aqrp.core.errors import ConfigurationError
from aqrp.utils.collections import deep_merge
from aqrp.utils.hashing import hash_value
from aqrp.utils.paths import find_project_root

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

__all__ = ["ConfigLoader", "LoadedConfig", "load_config"]

#: Name of the always-loaded base layer.
BASE_FILENAME = "base.yaml"

#: Name of the developer-private override layer. Git-ignored by design.
LOCAL_FILENAME = "local.yaml"


@dataclass(frozen=True, slots=True)
class LoadedConfig:
    """A validated configuration together with how it was produced.

    Attributes:
        config: The validated configuration tree.
        profile: The profile that was resolved and applied.
        layers: One description per source consulted, in precedence order,
            each marked with whether it contributed any value.
        fingerprint: Digest of the reproducibility-relevant settings. Two runs
            with the same fingerprint saw the same configuration, regardless of
            which files or variables supplied it.
    """

    config: PlatformConfig
    profile: Profile
    layers: tuple[str, ...] = field(default=())
    fingerprint: str = ""

    def provenance(self) -> dict[str, Any]:
        """Return the provenance block recorded in logs and experiment metadata.

        Returns:
            A JSON-ready mapping describing how this configuration was built.
        """
        return {
            "profile": self.profile.value,
            "layers": list(self.layers),
            "fingerprint": self.fingerprint,
        }


class ConfigLoader:
    """Builds a :class:`PlatformConfig` from the layered sources.

    Example:
        >>> loader = ConfigLoader(profile=Profile.TESTING, overrides={"logging.level": "DEBUG"})
        >>> loaded = loader.load()
        >>> loaded.config.logging.level
        'DEBUG'
        >>> loaded.config.profile
        <Profile.TESTING: 'testing'>
    """

    def __init__(
        self,
        *,
        root: Path | str | None = None,
        config_dir: Path | str | None = None,
        profile: str | Profile | None = None,
        overrides: Mapping[str, Any] | None = None,
        environ: Mapping[str, str] | None = None,
        extra_sources: Sequence[ConfigSource] = (),
    ) -> None:
        """Initialise the loader.

        Args:
            root: Project root. Defaults to auto-detection, which is what every
                caller except a test should use.
            config_dir: Directory holding the committed configuration files.
                Defaults to ``<root>/config``, overridable with
                ``AQRP_CONFIG_DIR`` for deployments that mount configuration
                from elsewhere.
            profile: Profile to apply. Defaults to ``AQRP_PROFILE``, then
                ``development``.
            overrides: Highest-precedence values, keyed by dotted path.
            environ: Environment mapping to read. Injectable so that tests
                exercise the environment layer without mutating the process.
            extra_sources: Additional sources appended after the environment
                layer and before runtime overrides. This is the extension point
                for a secrets manager or a remote configuration service.
        """
        self._environ = environ if environ is not None else os.environ
        self._root = Path(root).resolve() if root is not None else find_project_root()
        self._config_dir = self._resolve_config_dir(config_dir)
        self._profile = resolve_profile(
            profile or self._environ.get(ENV_PROFILE) or DEFAULT_PROFILE
        )
        self._overrides = dict(overrides or {})
        self._extra_sources = tuple(extra_sources)

    @property
    def root(self) -> Path:
        """Return the resolved project root."""
        return self._root

    @property
    def config_dir(self) -> Path:
        """Return the resolved configuration directory."""
        return self._config_dir

    @property
    def profile(self) -> Profile:
        """Return the profile that will be applied."""
        return self._profile

    @property
    def overrides(self) -> Mapping[str, Any]:
        """Return the runtime overrides, as a snapshot.

        Returns:
            A copy; mutating it does not affect the loader. Read by the
            configuration cache, which keys on the override set.
        """
        return dict(self._overrides)

    def source_files(self) -> tuple[Path, ...]:
        """Return every file this loader would consult, present or not.

        Returns:
            The file paths, in precedence order. Absent files are included
            deliberately: the configuration cache keys on their state, and a
            profile overlay that has just been created must invalidate an entry
            computed without it.
        """
        return tuple(
            source.path
            for source in self.sources()
            if isinstance(source, YamlFileSource | JsonFileSource | DotEnvSource)
        )

    def sources(self) -> tuple[ConfigSource, ...]:
        """Return the sources in ascending precedence order.

        Returns:
            The source chain. Building it separately from :meth:`load` means
            ``aqrp config sources`` can show an operator exactly which files
            would be consulted, including the ones that do not exist.
        """
        chain: list[ConfigSource] = [
            YamlFileSource(self._config_dir / BASE_FILENAME, required=True),
            YamlFileSource(self._config_dir / self._profile.config_filename, required=True),
            YamlFileSource(self._config_dir / LOCAL_FILENAME),
            DotEnvSource(self._root / ".env"),
            EnvironmentSource(environ=self._environ),
        ]
        chain.extend(self._extra_sources)
        if self._overrides:
            chain.append(MappingSource(self._overrides, origin="runtime overrides"))
        return tuple(chain)

    def load(self) -> LoadedConfig:
        """Resolve, merge and validate the configuration.

        Returns:
            The validated configuration with its provenance.

        Raises:
            ConfigurationError: If a required file is missing, a layer is
                malformed, or the merged result fails validation. Validation
                failures are reported with every offending field at once, since
                fixing configuration one error per run is intolerable.
        """
        merged: dict[str, Any] = {}
        descriptions: list[str] = []

        for source in self.sources():
            layer = dict(source.load())
            marker = "applied" if layer else "empty"
            descriptions.append(f"{source.describe()} [{marker}]")
            merged = deep_merge(merged, layer)

        # Migrated before the profile and paths are stamped in, so a migration
        # sees exactly the shape the file declared rather than a partly
        # normalised one.
        merged = migrate(merged)
        merged["profile"] = self._profile.value
        merged["paths"] = self._resolve_paths(merged.get("paths", {}))

        try:
            config = PlatformConfig.model_validate(merged)
        except PydanticValidationError as exc:
            message = "configuration failed validation"
            raise ConfigurationError(
                message,
                context={
                    "profile": self._profile.value,
                    "config_dir": str(self._config_dir),
                    "errors": _format_validation_errors(exc),
                },
                cause=exc,
            ) from exc

        return LoadedConfig(
            config=config,
            profile=self._profile,
            layers=tuple(descriptions),
            fingerprint=hash_value(config.fingerprint_source()),
        )

    def _resolve_config_dir(self, explicit: Path | str | None) -> Path:
        """Determine where committed configuration lives.

        Args:
            explicit: Directory supplied by the caller.

        Returns:
            The resolved directory.

        Raises:
            ConfigurationError: If the directory does not exist. Continuing
                with defaults would produce a platform that runs but is not the
                one the operator configured.
        """
        if explicit is not None:
            candidate = Path(explicit)
        elif override := self._environ.get(ENV_CONFIG_DIR):
            candidate = Path(override)
        else:
            candidate = self._root / CONFIG_DIR_NAME

        resolved = candidate if candidate.is_absolute() else (self._root / candidate)
        resolved = resolved.resolve()
        if not resolved.is_dir():
            message = "configuration directory not found"
            raise ConfigurationError(
                message,
                context={"path": str(resolved), "env_var": ENV_CONFIG_DIR},
            )
        return resolved

    def _resolve_paths(self, configured: Mapping[str, Any]) -> dict[str, Any]:
        """Make every configured path absolute.

        Relative paths in configuration are relative to the project root, not
        to the process working directory. Notebooks, schedulers and test
        runners all set the working directory differently, and a research run
        must write to the same place regardless of who launched it.

        Args:
            configured: The merged ``paths`` section.

        Returns:
            The section with absolute paths.
        """
        resolved: dict[str, Any] = dict(configured)
        resolved["root"] = str(self._root)
        resolved["config_dir"] = str(self._config_dir)

        # Every path field is resolved, including the ones no layer mentioned.
        # Leaving an unmentioned field at its relative model default would make
        # a deployment that omits the `paths` section write relative to the
        # process working directory - which differs between a shell, a notebook
        # and a scheduler.
        for key in ("var_dir", "datasets_dir"):
            supplied = resolved.get(key)
            default = PathsConfig.model_fields[key].default
            candidate = Path(supplied) if supplied is not None else Path(str(default))
            resolved[key] = str(candidate if candidate.is_absolute() else self._root / candidate)
        return resolved


def _format_validation_errors(exc: PydanticValidationError) -> list[str]:
    """Render pydantic validation errors as readable lines.

    Args:
        exc: The validation error.

    Returns:
        One string per problem, in ``dotted.path: message`` form. Pydantic's
        own rendering includes URLs and type internals that obscure the actual
        problem for an operator editing a YAML file.
    """
    lines: list[str] = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error["loc"]) or "<root>"
        lines.append(f"{location}: {error['msg']}")
    return lines


def load_config(
    *,
    profile: str | Profile | None = None,
    overrides: Mapping[str, Any] | None = None,
    root: Path | str | None = None,
) -> LoadedConfig:
    """Load the platform configuration with default sources.

    The convenience entry point used by the CLI and the composition root.

    Args:
        profile: Profile to apply; defaults to the environment's.
        overrides: Highest-precedence values keyed by dotted path.
        root: Project root; defaults to auto-detection.

    Returns:
        The validated configuration with its provenance.

    Raises:
        ConfigurationError: If resolution or validation fails.
    """
    return ConfigLoader(profile=profile, overrides=overrides, root=root).load()
