"""Layer 3 - the configuration engine.

Configuration is resolved once, at start-up, from a fixed precedence chain of
sources, validated against a typed model, and then frozen. Nothing in the
platform reads an environment variable or a YAML file directly; everything
receives a :class:`~aqrp.config.models.PlatformConfig` or a section of one.

That discipline buys three things:

* **Reproducibility.** The effective configuration is a value that can be
  fingerprinted and stored with the result it produced.
* **Diagnosability.** ``aqrp config show`` prints exactly what the platform
  believes, including which layer supplied each file.
* **Early failure.** A misconfiguration is a start-up error naming the field,
  not an ``AttributeError`` twenty minutes into a sweep.

Module 001 delivered the loader, the model, profiles and secret references.
Module 003 completed the engine:

===============================  =============================================
:mod:`~aqrp.config.manager`      Owns configuration over time: cache, reload,
                                 change subscribers, validation.
:mod:`~aqrp.config.cache`        Caches resolutions, keyed on the state of
                                 every consulted file rather than on a clock.
:mod:`~aqrp.config.validator`    Semantic checks pydantic cannot express, as a
                                 graded report rather than a first failure.
:mod:`~aqrp.config.registry`     Typed sections registered by modules and
                                 plugins, so ``PlatformConfig`` never grows one
                                 per module.
:mod:`~aqrp.config.versioning`   Schema version, migrations, and refusal to
                                 read a file written by a newer platform.
:mod:`~aqrp.config.environment`  Advisory detection of CI, containers and
                                 notebooks.
:mod:`~aqrp.config.providers`    The secret-management interface.
:mod:`~aqrp.config.encryption`   The encryption seam. Ships no cryptography by
                                 design - see the module docstring.
===============================  =============================================

This layer imports neither :mod:`aqrp.domain` nor :mod:`aqrp.observability`.
Configuration must load before any domain code, so that a domain import failure
can be reported *through* configured logging rather than crashing ahead of it -
and it must not log, because the logging topology is built from the very
configuration this layer produces.
"""

from __future__ import annotations

from aqrp.config.cache import CacheKey, CacheStatistics, ConfigCache
from aqrp.config.encryption import ENCRYPTED_PREFIX, ConfigCipher, NullCipher, decrypt_value
from aqrp.config.environment import EnvironmentInfo, detect_environment
from aqrp.config.loader import ConfigLoader, LoadedConfig, load_config
from aqrp.config.manager import ConfigManager, ReloadResult
from aqrp.config.models import (
    ApiConfig,
    AppConfig,
    DatabaseConfig,
    FeaturesConfig,
    InstrumentsConfig,
    LoggingConfig,
    PathsConfig,
    PlatformConfig,
    PluginConfig,
    ResamplingConfig,
    ResearchConfig,
    SessionsConfig,
    SinkConfig,
    TelemetryConfig,
)
from aqrp.config.profiles import Profile, resolve_profile
from aqrp.config.providers import (
    CompositeProvider,
    EnvironmentProvider,
    FileSecretProvider,
    SecretProvider,
)
from aqrp.config.registry import ConfigSectionRegistry, SectionError
from aqrp.config.secrets import resolve_secret
from aqrp.config.sources import (
    ConfigSource,
    DotEnvSource,
    EnvironmentSource,
    JsonFileSource,
    MappingSource,
    YamlFileSource,
)
from aqrp.config.validator import ConfigValidator, Severity, ValidationIssue, ValidationReport
from aqrp.config.versioning import CONFIG_SCHEMA_VERSION, migrate, read_version

__all__ = [
    "CONFIG_SCHEMA_VERSION",
    "ENCRYPTED_PREFIX",
    "ApiConfig",
    "AppConfig",
    "CacheKey",
    "CacheStatistics",
    "CompositeProvider",
    "ConfigCache",
    "ConfigCipher",
    "ConfigLoader",
    "ConfigManager",
    "ConfigSectionRegistry",
    "ConfigSource",
    "ConfigValidator",
    "DatabaseConfig",
    "DotEnvSource",
    "EnvironmentInfo",
    "EnvironmentProvider",
    "EnvironmentSource",
    "FeaturesConfig",
    "FileSecretProvider",
    "InstrumentsConfig",
    "JsonFileSource",
    "LoadedConfig",
    "LoggingConfig",
    "MappingSource",
    "NullCipher",
    "PathsConfig",
    "PlatformConfig",
    "PluginConfig",
    "Profile",
    "ReloadResult",
    "ResamplingConfig",
    "ResearchConfig",
    "SecretProvider",
    "SectionError",
    "SessionsConfig",
    "Severity",
    "SinkConfig",
    "TelemetryConfig",
    "ValidationIssue",
    "ValidationReport",
    "YamlFileSource",
    "decrypt_value",
    "detect_environment",
    "load_config",
    "migrate",
    "read_version",
    "resolve_profile",
    "resolve_secret",
]
