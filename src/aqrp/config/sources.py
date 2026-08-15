"""Configuration sources.

A source produces a raw mapping. It does not validate, does not merge and does
not know about the configuration model - that separation is what allows a new
source (a secrets manager, a remote config service) to be added later without
touching the loader or the models.

Every source reports :meth:`ConfigSource.describe`, and the loader records the
description of each layer it applied. When an operator asks "where did this
value come from?", the answer is in the run's own log rather than in someone's
memory of the deployment.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from aqrp.core.constants import ENV_NESTED_DELIMITER, ENV_PREFIX
from aqrp.core.errors import ConfigurationError
from aqrp.utils.collections import unflatten_mapping
from aqrp.utils.serialization import read_json, read_yaml

if TYPE_CHECKING:
    from collections.abc import Mapping

    from aqrp.core.types import PathLike

__all__ = [
    "ConfigSource",
    "DotEnvSource",
    "EnvironmentSource",
    "JsonFileSource",
    "MappingSource",
    "YamlFileSource",
    "parse_scalar",
]

#: Environment variables under the platform prefix that control *how* the
#: platform starts rather than *what* it is configured to do. They are consumed
#: before the configuration tree is built, so the environment source must not
#: also try to map them onto model fields.
_CONTROL_VARIABLES: frozenset[str] = frozenset(
    {
        f"{ENV_PREFIX}ROOT_DIR",
        f"{ENV_PREFIX}CONFIG_DIR",
        f"{ENV_PREFIX}SEED",
    }
)


def parse_scalar(raw: str) -> Any:
    """Interpret an environment-variable string as a typed value.

    Environment variables are strings, but the configuration model expects
    booleans, numbers and lists. The rules, in order:

    1. ``true``/``false``/``null`` (any case) become the corresponding literal;
    2. text that parses as JSON becomes the parsed value - this is how lists
       and nested objects are supplied, for example ``["a","b"]``;
    3. anything else stays a string.

    JSON is used rather than a bespoke list syntax because it is unambiguous
    and already familiar; a comma-separated convention breaks the moment a
    value legitimately contains a comma.

    Args:
        raw: The environment-variable value.

    Returns:
        The interpreted value.

    Example:
        >>> parse_scalar("true"), parse_scalar("8080"), parse_scalar("1h")
        (True, 8080, '1h')
    """
    text = raw.strip()
    lowered = text.lower()
    if lowered in {"true", "yes", "on"}:
        return True
    if lowered in {"false", "no", "off"}:
        return False
    if lowered in {"null", "none", ""}:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


@runtime_checkable
class ConfigSource(Protocol):
    """A producer of one raw configuration layer."""

    def describe(self) -> str:
        """Return a short description used in provenance reporting."""
        ...

    def load(self) -> Mapping[str, Any]:
        """Return this layer's raw mapping, or an empty mapping when absent."""
        ...


class MappingSource:
    """A layer supplied directly as a mapping.

    Used for CLI ``--set`` overrides and for test fixtures that would otherwise
    need a temporary YAML file.
    """

    def __init__(self, values: Mapping[str, Any], *, origin: str = "in-memory mapping") -> None:
        """Initialise the source.

        Args:
            values: The layer's values. Keys may be dotted paths, which are
                expanded so that ``--set logging.level=DEBUG`` works without
                the caller building a nested dict.
            origin: Description reported by :meth:`describe`.
        """
        self._values = dict(values)
        self._origin = origin

    def describe(self) -> str:
        """Return the configured origin description."""
        return self._origin

    def load(self) -> Mapping[str, Any]:
        """Return the mapping with dotted keys expanded.

        Returns:
            The nested mapping.

        Raises:
            ValidationError: If two dotted paths conflict.
        """
        if any("." in key for key in self._values):
            return unflatten_mapping(self._values)
        return dict(self._values)


class _FileSource:
    """Shared behaviour for file-backed sources."""

    def __init__(self, path: PathLike, *, required: bool = False) -> None:
        """Initialise the source.

        Args:
            path: The file to read.
            required: Whether a missing file is an error. Base configuration is
                required; profile overlays and local overrides are not, so that
                a fresh clone runs without ceremony.
        """
        self._path = Path(path)
        self._required = required

    @property
    def path(self) -> Path:
        """Return the file this source reads."""
        return self._path

    def describe(self) -> str:
        """Return the file path, marked when the file is absent."""
        return str(self._path) if self._path.is_file() else f"{self._path} (absent)"

    def _missing(self) -> Mapping[str, Any]:
        """Handle an absent file.

        Returns:
            An empty mapping when the file is optional.

        Raises:
            ConfigurationError: If the file was required.
        """
        if self._required:
            message = "required configuration file not found"
            raise ConfigurationError(message, context={"path": str(self._path)})
        return {}

    @staticmethod
    def _require_mapping(document: Any, path: Path) -> Mapping[str, Any]:
        """Verify that a parsed document is a mapping.

        Args:
            document: The parsed document.
            path: The file it came from, for the error context.

        Returns:
            The document as a mapping; an empty document yields ``{}``.

        Raises:
            ConfigurationError: If the document is a scalar or a sequence.
        """
        if document is None:
            return {}
        if not isinstance(document, dict):
            message = "configuration file must contain a mapping at the top level"
            raise ConfigurationError(
                message,
                context={"path": str(path), "found": type(document).__name__},
            )
        return document


class YamlFileSource(_FileSource):
    """A layer read from a YAML file - the platform's canonical format."""

    def load(self) -> Mapping[str, Any]:
        """Read and parse the file.

        Returns:
            The parsed mapping, or an empty mapping when the file is absent and
            optional.

        Raises:
            ConfigurationError: If a required file is missing or does not hold
                a mapping.
            SerializationError: If the YAML is malformed.
        """
        if not self._path.is_file():
            return self._missing()
        return self._require_mapping(read_yaml(self._path), self._path)


class JsonFileSource(_FileSource):
    """A layer read from a JSON file.

    Supported because machine-generated configuration - from a deployment
    pipeline or an orchestrator - is more often JSON than YAML.
    """

    def load(self) -> Mapping[str, Any]:
        """Read and parse the file.

        Returns:
            The parsed mapping, or an empty mapping when absent and optional.

        Raises:
            ConfigurationError: If a required file is missing or does not hold
                a mapping.
            SerializationError: If the JSON is malformed.
        """
        if not self._path.is_file():
            return self._missing()
        return self._require_mapping(read_json(self._path), self._path)


class DotEnvSource:
    """A layer read from a ``.env`` file.

    A ``.env`` file holds the same variables as the environment and follows the
    same mapping rules; it exists so a developer can keep local settings out of
    both the shell profile and version control. It is deliberately loaded
    *below* the real environment, so an explicitly exported variable always
    wins over a stale file.
    """

    def __init__(self, path: PathLike, *, prefix: str = ENV_PREFIX) -> None:
        """Initialise the source.

        Args:
            path: The ``.env`` file.
            prefix: Variable prefix to strip.
        """
        self._path = Path(path)
        self._prefix = prefix

    @property
    def path(self) -> Path:
        """Return the file this source reads.

        Exposed for the same reason :class:`_FileSource` exposes it: the
        configuration cache keys on the state of every consulted file, present
        or not.
        """
        return self._path

    def describe(self) -> str:
        """Return the file path, marked when the file is absent."""
        return str(self._path) if self._path.is_file() else f"{self._path} (absent)"

    def load(self) -> Mapping[str, Any]:
        """Parse the file into a nested mapping.

        Returns:
            The nested mapping, or an empty mapping when the file is absent.

        Raises:
            ConfigurationError: If a line is neither blank, a comment, nor a
                ``KEY=value`` assignment.
        """
        if not self._path.is_file():
            return {}

        values: dict[str, str] = {}
        for number, line in enumerate(self._path.read_text(encoding="utf-8").splitlines(), 1):
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            key, separator, value = stripped.partition("=")
            if not separator:
                message = "malformed .env line"
                raise ConfigurationError(message, context={"path": str(self._path), "line": number})
            values[key.strip().removeprefix("export ").strip()] = value.strip().strip("\"'")

        return _environment_to_mapping(values, prefix=self._prefix)


class EnvironmentSource:
    """A layer read from process environment variables.

    Variables map onto the configuration tree by stripping the platform prefix,
    lowercasing, and splitting on a double underscore:
    ``AQRP_LOGGING__CONSOLE__LEVEL=DEBUG`` sets ``logging.console.level``.

    This is the layer a container orchestrator writes, so it sits near the top
    of the precedence order - above every file, below only explicit runtime
    overrides.
    """

    def __init__(
        self, *, prefix: str = ENV_PREFIX, environ: Mapping[str, str] | None = None
    ) -> None:
        """Initialise the source.

        Args:
            prefix: Variable prefix to strip.
            environ: Environment mapping to read; defaults to the process
                environment. Injectable so tests never mutate global state.
        """
        self._prefix = prefix
        self._environ = environ if environ is not None else os.environ

    def describe(self) -> str:
        """Return a description naming the prefix and how many variables matched."""
        matched = sum(
            1
            for key in self._environ
            if key.startswith(self._prefix) and key not in _CONTROL_VARIABLES
        )
        return f"environment ({self._prefix}*, {matched} variable(s))"

    def load(self) -> Mapping[str, Any]:
        """Return the nested mapping built from matching variables.

        Returns:
            The nested mapping.

        Raises:
            ValidationError: If two variables imply conflicting shapes for the
                same path.
        """
        return _environment_to_mapping(self._environ, prefix=self._prefix)


def _environment_to_mapping(
    environ: Mapping[str, str],
    *,
    prefix: str,
    delimiter: str = ENV_NESTED_DELIMITER,
) -> Mapping[str, Any]:
    """Convert prefixed environment variables into a nested mapping.

    Args:
        environ: The variables to read.
        prefix: Prefix identifying platform variables; stripped from keys.
        delimiter: Separator marking nesting.

    Returns:
        The nested mapping, with values interpreted by :func:`parse_scalar`.

    Raises:
        ValidationError: If two variables imply conflicting shapes.
    """
    flat: dict[str, Any] = {}
    for key, raw in environ.items():
        if not key.startswith(prefix) or key in _CONTROL_VARIABLES:
            continue
        path = key[len(prefix) :].lower().replace(delimiter, ".")
        if not path:
            continue
        flat[path] = parse_scalar(raw)
    return unflatten_mapping(flat)
