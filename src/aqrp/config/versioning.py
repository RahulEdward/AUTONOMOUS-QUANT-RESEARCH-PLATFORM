"""Configuration schema versioning.

Configuration files outlive the code that reads them. A deployment pins a
platform version, a file is written against it, and eighteen months later a
newer platform reads that file. Three things can happen:

* the schema is unchanged, and the file loads;
* the schema has moved on, and the file must be *migrated*;
* the file was written by something newer than the reader, which must be
  **refused** - a newer file may use a key this code would silently discard, and
  a silently discarded setting is the worst failure mode configuration has.

This module makes the second and third cases explicit. Every migration is a
named function from one version to the next, applied in sequence, so a file two
versions old is upgraded by composition rather than by a special case.

Adding a migration
------------------
1. Increment :data:`CONFIG_SCHEMA_VERSION`.
2. Write a function taking and returning the raw mapping.
3. Register it in :data:`MIGRATIONS` under the version it upgrades *from*.
4. Add a test that loads a fixture written at the old version.

A version bump with no registered migration fails loudly on the first old file
read, rather than quietly dropping whatever moved.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from aqrp.core.errors import ConfigurationError

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

__all__ = [
    "CONFIG_SCHEMA_VERSION",
    "MIGRATIONS",
    "MIN_SUPPORTED_VERSION",
    "migrate",
    "read_version",
]

#: The schema version this code writes and understands. Module 003 is the first
#: to declare one, so configuration written by Module 001 - which had no
#: ``schema_version`` key - is treated as version 1 and needs no migration.
CONFIG_SCHEMA_VERSION = 1

#: The oldest version this code can still migrate from. Raised only when a
#: migration becomes genuinely impossible, which is a breaking change and needs
#: a changelog entry.
MIN_SUPPORTED_VERSION = 1

#: Migrations, keyed by the version they upgrade *from*. Empty at version 1:
#: there is nothing older to migrate. The machinery exists now so that the first
#: schema change is a two-line addition rather than a design exercise under
#: pressure.
MIGRATIONS: dict[int, Callable[[dict[str, Any]], dict[str, Any]]] = {}


def read_version(payload: Mapping[str, Any]) -> int:
    """Return the schema version a raw configuration mapping declares.

    Args:
        payload: The merged configuration mapping, before validation.

    Returns:
        The declared version, or :data:`CONFIG_SCHEMA_VERSION` when the mapping
        declares none. Absence means the file predates versioning, which is
        version 1 by definition.

    Raises:
        ConfigurationError: If the declared version is not a positive integer.
    """
    raw = payload.get("schema_version", CONFIG_SCHEMA_VERSION)
    try:
        version = int(raw)
    except (TypeError, ValueError) as exc:
        message = "configuration schema_version is not an integer"
        raise ConfigurationError(message, context={"schema_version": raw}, cause=exc) from exc
    if version < 1:
        message = "configuration schema_version must be positive"
        raise ConfigurationError(message, context={"schema_version": version})
    return version


def migrate(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Bring a raw configuration mapping up to the current schema version.

    Args:
        payload: The merged configuration mapping, before validation.

    Returns:
        The mapping at :data:`CONFIG_SCHEMA_VERSION`, with its
        ``schema_version`` key updated. The input is not modified.

    Raises:
        ConfigurationError: If the mapping was written by a newer version than
            this code understands, is older than
            :data:`MIN_SUPPORTED_VERSION`, or needs a migration that is not
            registered. All three are refusals rather than best-effort reads,
            because a partially understood configuration produces a platform
            that runs and is not the one the operator configured.
    """
    version = read_version(payload)
    current = dict(payload)

    if version > CONFIG_SCHEMA_VERSION:
        message = "configuration was written by a newer schema version"
        raise ConfigurationError(
            message,
            context={
                "declared": version,
                "supported": CONFIG_SCHEMA_VERSION,
                "hint": "upgrade the platform, or pin the configuration to this version",
            },
        )
    if version < MIN_SUPPORTED_VERSION:
        message = "configuration is older than this platform can migrate"
        raise ConfigurationError(
            message, context={"declared": version, "minimum": MIN_SUPPORTED_VERSION}
        )

    while version < CONFIG_SCHEMA_VERSION:
        step = MIGRATIONS.get(version)
        if step is None:
            message = "no migration is registered for this schema version"
            raise ConfigurationError(
                message,
                context={
                    "from_version": version,
                    "to_version": CONFIG_SCHEMA_VERSION,
                    "registered": sorted(MIGRATIONS),
                },
            )
        current = step(current)
        version += 1

    current["schema_version"] = CONFIG_SCHEMA_VERSION
    return current
