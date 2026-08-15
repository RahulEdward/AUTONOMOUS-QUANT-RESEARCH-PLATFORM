"""Platform-wide constants.

A constant belongs here when it is (a) referenced by more than one layer and
(b) not something an operator should be able to change at runtime. Anything an
operator may reasonably want to change is configuration, not a constant, and
belongs in :mod:`aqrp.config`.

Grouping is by concern, and every group states why the value is fixed.
"""

from __future__ import annotations

from typing import Final

__all__ = [
    "CONFIG_DIR_NAME",
    "DEFAULT_PROFILE",
    "ENV_CONFIG_DIR",
    "ENV_NESTED_DELIMITER",
    "ENV_PREFIX",
    "ENV_PROFILE",
    "ENV_ROOT_DIR",
    "FLOAT_TOLERANCE",
    "LOGGER_NAMESPACE",
    "LOG_CHANNEL_AUDIT",
    "LOG_CHANNEL_DATABASE",
    "LOG_CHANNEL_ERROR",
    "LOG_CHANNEL_EXPERIMENT",
    "LOG_CHANNEL_PERFORMANCE",
    "LOG_CHANNEL_RESEARCH",
    "MARKER_FILES",
    "PLUGIN_ENTRY_POINT_GROUP",
    "PRICE_DECIMAL_PLACES",
    "PROJECT_SLUG",
    "SECONDS_PER_DAY",
    "SECONDS_PER_HOUR",
    "SECONDS_PER_MINUTE",
    "SECONDS_PER_WEEK",
    "TRADING_DAYS_PER_YEAR",
    "UTC",
    "VAR_DIR_NAME",
]

# --- Identity -----------------------------------------------------------------
#: Short machine name used for env-var prefixes, log namespaces and paths.
PROJECT_SLUG: Final[str] = "aqrp"

#: Root of the logging hierarchy. Every platform logger is a descendant, which
#: lets an operator raise or silence the entire platform with one directive
#: without touching third-party library loggers.
LOGGER_NAMESPACE: Final[str] = PROJECT_SLUG

#: Setuptools entry-point group queried by the plugin loader.
PLUGIN_ENTRY_POINT_GROUP: Final[str] = "aqrp.plugins"

# --- Environment variables ----------------------------------------------------
#: Prefix for every environment variable read by the platform.
ENV_PREFIX: Final[str] = "AQRP_"

#: Separator mapping a flat environment variable onto the nested config tree:
#: ``AQRP_LOGGING__LEVEL=DEBUG`` sets ``config.logging.level``. A double
#: underscore is used because single underscores occur inside field names.
ENV_NESTED_DELIMITER: Final[str] = "__"

#: Selects the configuration profile (``development``/``testing``/``production``).
ENV_PROFILE: Final[str] = f"{ENV_PREFIX}PROFILE"

#: Overrides project-root auto-detection; required when running from a wheel
#: where no repository markers exist on disk.
ENV_ROOT_DIR: Final[str] = f"{ENV_PREFIX}ROOT_DIR"

#: Overrides the configuration directory location.
ENV_CONFIG_DIR: Final[str] = f"{ENV_PREFIX}CONFIG_DIR"

# --- Filesystem ---------------------------------------------------------------
#: Directory holding committed configuration (base + profiles).
CONFIG_DIR_NAME: Final[str] = "config"

#: Directory holding everything a run produces. Never committed; always
#: reconstructible. Keeping all mutable output under one root makes container
#: volumes, retention policies and clean-up a single rule instead of many.
VAR_DIR_NAME: Final[str] = "var"

#: Files whose presence identifies the repository root during auto-detection,
#: in priority order.
MARKER_FILES: Final[tuple[str, ...]] = ("pyproject.toml", "architecture.yaml", ".git")

#: Profile assumed when nothing selects one. Development is the safe default:
#: it is the profile whose accidental use cannot touch production resources.
DEFAULT_PROFILE: Final[str] = "development"

# --- Logging channels ---------------------------------------------------------
# Channels are logger-name suffixes under LOGGER_NAMESPACE that are routed to
# dedicated sinks. They exist because research output, performance samples and
# operational errors have different readers, retention and formats.
LOG_CHANNEL_RESEARCH: Final[str] = "research"
LOG_CHANNEL_EXPERIMENT: Final[str] = "experiment"
LOG_CHANNEL_PERFORMANCE: Final[str] = "performance"
LOG_CHANNEL_ERROR: Final[str] = "error"
LOG_CHANNEL_AUDIT: Final[str] = "audit"
#: Statements, transactions, migrations and pool events. Separated because a
#: database log is read while diagnosing a database problem and is pure noise
#: at every other time - and because at TRACE it out-volumes everything else in
#: the platform combined.
LOG_CHANNEL_DATABASE: Final[str] = "database"

# --- Time ---------------------------------------------------------------------
#: The platform's only timezone. Every timestamp that enters the system is
#: converted to UTC at the boundary; naive datetimes are rejected, not guessed.
UTC: Final[str] = "UTC"

SECONDS_PER_MINUTE: Final[int] = 60
SECONDS_PER_HOUR: Final[int] = 3_600
SECONDS_PER_DAY: Final[int] = 86_400
SECONDS_PER_WEEK: Final[int] = 604_800

#: Conventional number of trading days per year, used to annualise statistics.
#: Fixed rather than configurable so that metrics remain comparable across every
#: experiment ever recorded; a study needing another convention states it in its
#: own report.
TRADING_DAYS_PER_YEAR: Final[int] = 252

# --- Numeric ------------------------------------------------------------------
#: Absolute tolerance for float comparisons in domain invariants. Chosen well
#: above double-precision epsilon so accumulated rounding in price arithmetic
#: does not trip invariants, and well below one tick of any traded instrument.
FLOAT_TOLERANCE: Final[float] = 1e-9

#: Decimal places retained when quantising prices before storage or reporting.
PRICE_DECIMAL_PLACES: Final[int] = 10
