"""The configuration manager.

:class:`ConfigLoader` resolves configuration once. :class:`ConfigManager` owns
it *over time*: it holds the current configuration, caches it against the state
of its input files, revalidates on demand, and notifies subscribers when it
changes.

Dynamic reload, carefully
-------------------------
Reload is available and is **not** automatic. A watcher that swapped
configuration mid-run would make a study's parameters change halfway through,
which produces a number describing nothing. So:

* reload happens only when something calls :meth:`ConfigManager.reload`;
* the new configuration is fully resolved and validated *before* it replaces
  the old one, so a failed reload leaves the running configuration intact;
* subscribers are notified after the swap, and a subscriber that raises is
  reported rather than allowed to abort the reload - one broken listener must
  not leave the manager in a half-applied state.

Where reload is genuinely useful: a long-lived service picking up a changed log
level, an operator correcting a setting without restarting a scheduler, a
notebook re-reading a file after an edit. Where it is not: inside a run.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aqrp.config.cache import CacheKey, ConfigCache
from aqrp.config.encryption import ConfigCipher, NullCipher
from aqrp.config.environment import EnvironmentInfo, detect_environment
from aqrp.config.loader import ConfigLoader, LoadedConfig
from aqrp.config.registry import ConfigSectionRegistry
from aqrp.config.validator import ConfigValidator, ValidationReport
from aqrp.core.errors import ConfigurationError, LifecycleError
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from pathlib import Path

    from aqrp.config.models import PlatformConfig
    from aqrp.config.profiles import Profile

__all__ = ["ChangeListener", "ConfigManager", "ReloadResult"]

#: What a change subscriber is called with after a reload that changed
#: something: the configuration that was in force, and the one now in force.
type ChangeListener = Callable[[LoadedConfig | None, LoadedConfig], None]


@dataclass(frozen=True, slots=True)
class ReloadResult:
    """What a reload attempt did.

    Attributes:
        changed: Whether the effective configuration actually differs. A reload
            that finds no change is common - a file touched but not edited - and
            reporting it as a change would wake every subscriber for nothing.
        previous_fingerprint: Fingerprint before the reload.
        current_fingerprint: Fingerprint after it.
        served_from_cache: Whether the inputs were unchanged and the cached
            configuration was reused.
        listener_failures: Subscribers that raised, mapped to the error text.
    """

    changed: bool
    previous_fingerprint: str
    current_fingerprint: str
    served_from_cache: bool = False
    listener_failures: dict[str, str] | None = None

    @property
    def had_listener_failures(self) -> bool:
        """Return whether any subscriber raised during notification."""
        return bool(self.listener_failures)


class ConfigManager:
    """Owns the current configuration and the machinery around it.

    Thread-safe. A scheduled deployment reloads from one thread while worker
    threads read the current configuration, and a torn read would give a worker
    a tree that never existed.

    Example:
        >>> from pathlib import Path
        >>> from aqrp.config.models import PathsConfig, PlatformConfig
        >>> config = PlatformConfig(paths=PathsConfig(root=Path.cwd()))
        >>> manager = ConfigManager.from_config(config)
        >>> manager.config.profile.value
        'development'
        >>> manager.validate().ok
        True
        >>> manager.describe()["cipher"]
        {'name': 'null', 'encrypts': False}
    """

    def __init__(
        self,
        loader: ConfigLoader,
        *,
        cache: ConfigCache | None = None,
        registry: ConfigSectionRegistry | None = None,
        cipher: ConfigCipher | None = None,
        environment: EnvironmentInfo | None = None,
    ) -> None:
        """Initialise the manager.

        Args:
            loader: Resolves configuration from its sources.
            cache: Caches resolved configurations. One is created when omitted.
            registry: Holds module and plugin section models.
            cipher: Installed encryption hook. Defaults to
                :class:`~aqrp.config.encryption.NullCipher`, which protects
                nothing and says so.
            environment: What is known about the surroundings, used by the
                semantic validator. Detected when omitted.
        """
        self._loader = loader
        self._cache = cache if cache is not None else ConfigCache()
        self._registry = registry if registry is not None else ConfigSectionRegistry()
        self._cipher = cipher if cipher is not None else NullCipher()
        self._environment = environment if environment is not None else detect_environment()
        self._loaded: LoadedConfig | None = None
        self._listeners: dict[str, ChangeListener] = {}
        self._lock = threading.RLock()

    # -- construction ---------------------------------------------------------

    @classmethod
    def create(
        cls,
        *,
        profile: str | Profile | None = None,
        overrides: Mapping[str, Any] | None = None,
        root: Path | str | None = None,
        environ: Mapping[str, str] | None = None,
        cache_enabled: bool = True,
    ) -> ConfigManager:
        """Build a manager with the default source chain.

        Args:
            profile: Profile to apply; defaults to the environment's.
            overrides: Highest-precedence values, keyed by dotted path.
            root: Project root; defaults to auto-detection.
            environ: Environment mapping to read.
            cache_enabled: Whether to cache resolved configurations.

        Returns:
            The manager, with nothing loaded yet.
        """
        loader = ConfigLoader(root=root, profile=profile, overrides=overrides, environ=environ)
        return cls(loader, cache=ConfigCache(enabled=cache_enabled))

    @classmethod
    def from_config(cls, config: PlatformConfig) -> ConfigManager:
        """Build a manager around an already-constructed configuration.

        For tests and embedded use, where stating the two settings under test is
        clearer than writing a YAML fixture.

        Args:
            config: The configuration to serve.

        Returns:
            A manager holding it, whose :meth:`reload` re-resolves from the
            configuration's own root.
        """
        manager = cls(ConfigLoader(root=config.paths.root, profile=config.profile, environ={}))
        manager.adopt(
            LoadedConfig(
                config=config,
                profile=config.profile,
                layers=("in-memory configuration",),
                fingerprint=hash_value(config.fingerprint_source()),
            )
        )
        return manager

    def adopt(self, loaded: LoadedConfig) -> None:
        """Install an already-resolved configuration as the current one.

        Args:
            loaded: The configuration to serve.

        Raises:
            LifecycleError: If one is already loaded. Replacing the current
                configuration is what :meth:`reload` is for; doing it silently
                would let two callers disagree about which one is in force.
        """
        with self._lock:
            if self._loaded is not None:
                message = "configuration is already loaded; use reload() to replace it"
                raise LifecycleError(message, context={"fingerprint": self._loaded.fingerprint})
            self._loaded = loaded

    # -- access ---------------------------------------------------------------

    @property
    def config(self) -> PlatformConfig:
        """Return the current configuration, loading it on first access.

        Returns:
            The validated configuration tree.

        Raises:
            ConfigurationError: If resolution or validation fails.
        """
        return self.current().config

    @property
    def registry(self) -> ConfigSectionRegistry:
        """Return the module and plugin section registry."""
        return self._registry

    @property
    def cache(self) -> ConfigCache:
        """Return the configuration cache."""
        return self._cache

    @property
    def cipher(self) -> ConfigCipher:
        """Return the installed encryption hook."""
        return self._cipher

    @property
    def environment(self) -> EnvironmentInfo:
        """Return what is known about the surroundings."""
        return self._environment

    @property
    def is_loaded(self) -> bool:
        """Return whether configuration has been resolved yet."""
        with self._lock:
            return self._loaded is not None

    def current(self) -> LoadedConfig:
        """Return the current configuration with its provenance.

        Returns:
            The loaded configuration. Resolved on first call.

        Raises:
            ConfigurationError: If resolution or validation fails.
        """
        with self._lock:
            if self._loaded is None:
                self._loaded = self._resolve()[0]
            return self._loaded

    def install_cipher(self, cipher: ConfigCipher) -> None:
        """Install an encryption hook.

        Args:
            cipher: The implementation to use.

        Raises:
            LifecycleError: If configuration has already been loaded. A cipher
                installed afterwards would leave values that were read before it
                decrypted with the previous one, so the two halves of a
                configuration could disagree.
        """
        with self._lock:
            if self._loaded is not None:
                message = "a cipher must be installed before configuration is loaded"
                raise LifecycleError(message, context={"cipher": cipher.name})
            self._cipher = cipher

    # -- reload ---------------------------------------------------------------

    def reload(self, *, force: bool = False) -> ReloadResult:
        """Re-resolve configuration and swap it in if it changed.

        Args:
            force: Bypass the cache and re-read every source, even when no input
                file has changed. Used after an out-of-band edit the cache
                cannot observe, such as a changed environment variable.

        Returns:
            What the reload did.

        Raises:
            ConfigurationError: If the new configuration fails to resolve or
                validate. The running configuration is left untouched: a failed
                reload must not degrade a working process.
        """
        with self._lock:
            previous = self._loaded
            if force:
                self._cache.clear()

            # Resolved fully before the swap. A failure here propagates with the
            # old configuration still in place.
            loaded, served_from_cache = self._resolve()

            changed = previous is None or previous.fingerprint != loaded.fingerprint
            self._loaded = loaded
            listeners = dict(self._listeners)

        failures: dict[str, str] = {}
        if changed:
            for name, listener in listeners.items():
                try:
                    listener(previous, loaded)
                except Exception as exc:  # noqa: BLE001 - every listener gets its turn
                    failures[name] = str(exc)

        return ReloadResult(
            changed=changed,
            previous_fingerprint=previous.fingerprint if previous else "",
            current_fingerprint=loaded.fingerprint,
            served_from_cache=served_from_cache,
            listener_failures=failures or None,
        )

    def subscribe(self, name: str, listener: ChangeListener) -> None:
        """Register a callback invoked when configuration changes.

        Args:
            name: Subscriber name, used to unsubscribe and to report a failure.
            listener: Called as ``(previous, current)`` after a reload that
                actually changed something.

        Raises:
            ConfigurationError: If the name is already taken. Two subscribers
                under one name would make it impossible to detach either.
        """
        with self._lock:
            if name in self._listeners:
                message = "a change listener is already registered under this name"
                raise ConfigurationError(message, context={"listener": name})
            self._listeners[name] = listener

    def unsubscribe(self, name: str) -> bool:
        """Remove a change subscriber.

        Args:
            name: The subscriber's name.

        Returns:
            ``True`` when one was removed. Removing an absent subscriber is not
            an error, so shutdown paths need no bookkeeping.
        """
        with self._lock:
            return self._listeners.pop(name, None) is not None

    def subscriber_names(self) -> list[str]:
        """Return the registered subscriber names, sorted."""
        with self._lock:
            return sorted(self._listeners)

    # -- validation -----------------------------------------------------------

    def validate(self, *, strict: bool = False) -> ValidationReport:
        """Run the semantic checks against the current configuration.

        Args:
            strict: Treat warnings as errors. Used by the production start-up
                path, where "probably not what was meant" is not good enough.

        Returns:
            The graded report.

        Raises:
            ConfigurationError: If the report holds errors, or holds warnings
                while ``strict`` is set.
        """
        report = ConfigValidator(environment=self._environment).validate(self.config)
        report.raise_if_invalid()
        if strict and report.warnings:
            message = "configuration has warnings and strict validation was requested"
            raise ConfigurationError(
                message,
                context={
                    "profile": report.profile,
                    "warnings": [str(issue) for issue in report.warnings],
                },
            )
        return report

    def validate_sections(self) -> dict[str, Any]:
        """Validate every registered module and plugin section.

        Returns:
            The validated sections, keyed by name.

        Raises:
            SectionError: If a section fails validation, or configuration
                declares a section nothing registered.
        """
        return dict(self._registry.validate_all(self.config))

    def describe(self) -> dict[str, Any]:
        """Describe the manager's state, for ``aqrp doctor`` and diagnostics.

        Returns:
            A JSON-ready mapping covering provenance, cache performance,
            registered sections, subscribers and the installed cipher.
        """
        with self._lock:
            loaded = self._loaded
            subscribers = sorted(self._listeners)
        statistics = self._cache.statistics()
        return {
            "loaded": loaded is not None,
            "provenance": loaded.provenance() if loaded else {},
            "cache": {
                "enabled": self._cache.enabled,
                "hits": statistics.hits,
                "misses": statistics.misses,
                "hit_rate": round(statistics.hit_rate, 4),
                "size": statistics.size,
            },
            "sections": self._registry.describe(),
            "subscribers": subscribers,
            "cipher": {"name": self._cipher.name, "encrypts": self._cipher.encrypts},
            "environment": self._environment.describe(),
        }

    # -- internals ------------------------------------------------------------

    def _resolve(self) -> tuple[LoadedConfig, bool]:
        """Resolve configuration, consulting the cache.

        Returns:
            The loaded configuration and whether it came from the cache.

        Raises:
            ConfigurationError: If resolution or validation fails.
        """
        key = CacheKey.build(
            profile=self._loader.profile.value,
            config_dir=self._loader.config_dir,
            overrides=self._loader.overrides,
            files=self._loader.source_files(),
        )
        cached = self._cache.get(key)
        if cached is not None:
            return cached, True

        loaded = self._loader.load()
        self._cache.put(key, loaded)
        return loaded, False

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        with self._lock:
            fingerprint = self._loaded.fingerprint if self._loaded else "<unloaded>"
        return (
            f"ConfigManager(profile={self._loader.profile.value!r}, "
            f"fingerprint={fingerprint!r}, subscribers={len(self._listeners)})"
        )
