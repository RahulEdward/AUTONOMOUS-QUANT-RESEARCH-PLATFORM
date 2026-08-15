"""The typed configuration tree.

Configuration is a *model*, not a dictionary. Every setting the platform reads
is declared here with a type, a default, a validation rule and a docstring, so
that:

* a typo in a YAML file fails at start-up with the offending key named, rather
  than at hour three of a sweep as an ``AttributeError``;
* the effective configuration can be serialised, fingerprinted and stored in an
  experiment record - which is what makes a result reproducible;
* the settings surface is discoverable (``aqrp config schema``) instead of
  being whatever the code happens to read.

Two model-wide policies, applied to every section:

``extra="forbid"``
    An unknown key is an error. The alternative - silently ignoring it - means
    a misspelled ``max_workres`` runs the whole study single-threaded and never
    tells anyone.

``frozen=True``
    Configuration is immutable once loaded. Mutable configuration makes a run
    depend on execution order, which is the single most effective way to
    destroy reproducibility.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

from aqrp.config.profiles import Profile
from aqrp.config.versioning import CONFIG_SCHEMA_VERSION
from aqrp.core.constants import (
    CONFIG_DIR_NAME,
    DEFAULT_PROFILE,
    PROJECT_SLUG,
    VAR_DIR_NAME,
)

__all__ = [
    "ApiConfig",
    "AppConfig",
    "DataConfig",
    "DatabaseConfig",
    "FeaturesConfig",
    "InstrumentsConfig",
    "LoggingConfig",
    "PathsConfig",
    "PlatformConfig",
    "PluginConfig",
    "QualityConfig",
    "ResamplingConfig",
    "ResearchConfig",
    "RotationConfig",
    "SessionsConfig",
    "SinkConfig",
    "TelemetryConfig",
]

LogLevel = Literal["TRACE", "DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
"""Accepted logging levels: the standard five plus the platform's ``TRACE``
(numeric 5), registered by :mod:`aqrp.observability.logging.levels`.

``TRACE`` was added in Module 004 alongside the level itself. Widening a
``Literal`` only accepts values that were previously rejected, so every
configuration file that validated before still validates - see
:func:`aqrp.observability.logging.levels.level_from_name`, which is the single
place a name becomes a number."""


class _Section(BaseModel):
    """Base class carrying the platform-wide model policy."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        validate_default=True,
        str_strip_whitespace=True,
    )


class AppConfig(_Section):
    """Identity of this platform instance."""

    name: str = Field(
        default=PROJECT_SLUG,
        min_length=1,
        max_length=64,
        description="Instance name; appears in log records, reports and metric labels.",
    )
    instance: str = Field(
        default="local",
        min_length=1,
        max_length=64,
        description=(
            "Distinguishes concurrent instances sharing one output tree, for example "
            "two workers of a distributed sweep. Included in every log record."
        ),
    )
    description: str = Field(
        default="",
        max_length=512,
        description="Free-text note describing what this instance is for.",
    )


class PathsConfig(_Section):
    """Where the platform reads from and writes to.

    Only three locations are configured: the project root, the committed
    configuration directory, and the runtime output root. Everything else is
    derived from those, so an operator relocates the whole output tree by
    setting one value, and no subsystem can invent its own location.
    """

    root: Path = Field(
        default=Path(),
        description="Project root. Resolved absolutely by the loader before validation.",
    )
    config_dir: Path = Field(
        default=Path(CONFIG_DIR_NAME),
        description="Directory holding committed configuration. Relative paths resolve to root.",
    )
    var_dir: Path = Field(
        default=Path(VAR_DIR_NAME),
        description=(
            "Root of all runtime output: logs, reports, charts, experiments, caches. "
            "Never committed; safe to delete entirely."
        ),
    )
    datasets_dir: Path = Field(
        default=Path("datasets"),
        description=(
            "Market data root. Kept outside var/ because datasets are expensive to "
            "reacquire and must survive a clean of the output tree."
        ),
    )

    @property
    def logs_dir(self) -> Path:
        """Return the log directory (``var/logs``)."""
        return self.var_dir / "logs"

    @property
    def reports_dir(self) -> Path:
        """Return the generated-report directory (``var/reports``)."""
        return self.var_dir / "reports"

    @property
    def charts_dir(self) -> Path:
        """Return the rendered-chart directory (``var/charts``)."""
        return self.var_dir / "charts"

    @property
    def experiments_dir(self) -> Path:
        """Return the experiment-record directory (``var/experiments``)."""
        return self.var_dir / "experiments"

    @property
    def cache_dir(self) -> Path:
        """Return the derived-data cache directory (``var/cache``)."""
        return self.var_dir / "cache"

    @property
    def database_dir(self) -> Path:
        """Return the embedded-database directory (``var/database``)."""
        return self.var_dir / "database"

    @property
    def runtime_directories(self) -> tuple[Path, ...]:
        """Return every directory the platform creates on start-up.

        Returns:
            The runtime directories in creation order. Enumerating them in one
            place is what lets ``aqrp doctor`` verify writability before a
            twelve-hour sweep discovers it at the first checkpoint.
        """
        return (
            self.var_dir,
            self.logs_dir,
            self.reports_dir,
            self.charts_dir,
            self.experiments_dir,
            self.cache_dir,
            self.database_dir,
        )


class RotationConfig(_Section):
    """File-rotation policy for a log sink."""

    max_bytes: int = Field(
        default=64 * 1024 * 1024,
        ge=1024,
        description=(
            "Size at which a log file rolls. 64 MiB balances two failure modes: "
            "files small enough to open in an editor, and few enough that a long "
            "sweep does not exhaust the backup count and lose its own start-up."
        ),
    )
    backup_count: int = Field(
        default=10,
        ge=0,
        le=100,
        description="Number of rolled files retained before the oldest is deleted.",
    )
    encoding: str = Field(default="utf-8", description="Encoding for log files.")
    when: Literal["size", "daily"] = Field(
        default="size",
        description=(
            "'size' rolls at max_bytes; 'daily' rolls at midnight UTC. Daily suits a "
            "deployment whose logs are shipped and queried by date; size suits a "
            "workstation, where a sweep can produce a week of volume in an hour."
        ),
    )
    compress: bool = Field(
        default=False,
        description=(
            "Gzip each rolled file in the background. JSON Lines compresses by roughly "
            "ten to one, so this is close to free retention - at the cost of one "
            "decompression before grep. Off by default so the obvious tool still works."
        ),
    )
    retention_days: int = Field(
        default=0,
        ge=0,
        le=3650,
        description=(
            "Delete rolled files older than this many days. 0 disables age-based "
            "cleanup and leaves backup_count as the only bound - correct for size "
            "rotation, insufficient for daily rotation on a long-running host."
        ),
    )


class SinkConfig(_Section):
    """One logging destination."""

    enabled: bool = Field(default=True, description="Whether this sink receives records.")
    level: LogLevel = Field(
        default="INFO",
        description="Minimum level for this sink; independent of the root level.",
    )
    format: Literal["human", "json"] = Field(
        default="human",
        description=(
            "'human' is aligned and coloured for a terminal; 'json' emits one object "
            "per record for machine ingestion. File sinks default to json because "
            "their reader is a query, not a person."
        ),
    )
    filename: str = Field(
        default="",
        description=(
            "File name relative to the log directory. Empty means the sink writes to "
            "the console instead of a file."
        ),
    )


class LoggingConfig(_Section):
    """Logging architecture.

    Five named channels exist so that output with different readers, retention
    and formats is separated at the source rather than by grepping later:
    application, research, experiment, performance and error.
    """

    level: LogLevel = Field(
        default="INFO",
        description="Root level. A sink never receives records below this.",
    )
    capture_warnings: bool = Field(
        default=True,
        description="Route `warnings.warn` through logging so nothing bypasses the sinks.",
    )
    propagate_third_party: bool = Field(
        default=False,
        description=(
            "Whether libraries outside the aqrp namespace log through platform sinks. "
            "Off by default: a chatty vendor SDK must not dilute the research log."
        ),
    )
    utc: bool = Field(
        default=True,
        description="Stamp records in UTC. Local timestamps make multi-host logs unmergeable.",
    )
    console: SinkConfig = Field(
        default_factory=lambda: SinkConfig(level="INFO", format="human"),
        description="Operator-facing terminal output.",
    )
    application_file: SinkConfig = Field(
        default_factory=lambda: SinkConfig(level="DEBUG", format="json", filename="aqrp.jsonl"),
        description="Complete application log, one JSON object per line.",
    )
    error_file: SinkConfig = Field(
        default_factory=lambda: SinkConfig(level="ERROR", format="json", filename="errors.jsonl"),
        description="Errors only, so an incident review starts from a short file.",
    )
    research_file: SinkConfig = Field(
        default_factory=lambda: SinkConfig(level="INFO", format="json", filename="research.jsonl"),
        description="Research narrative: hypotheses, decisions, rejections.",
    )
    experiment_file: SinkConfig = Field(
        default_factory=lambda: SinkConfig(
            level="INFO", format="json", filename="experiments.jsonl"
        ),
        description="Experiment lifecycle records, joined to results by run identifier.",
    )
    performance_file: SinkConfig = Field(
        default_factory=lambda: SinkConfig(
            level="INFO", format="json", filename="performance.jsonl"
        ),
        description="Timing and throughput samples, kept apart so they can be aggregated.",
    )
    audit_file: SinkConfig = Field(
        default_factory=lambda: SinkConfig(level="INFO", format="json", filename="audit.jsonl"),
        description=(
            "Consequential actions: configuration applied, plugin loaded, artefact "
            "published. Separate because an audit trail is answerable to a different "
            "question than a debug log, and must survive a change to logging levels."
        ),
    )
    database_file: SinkConfig = Field(
        default_factory=lambda: SinkConfig(
            enabled=False, level="INFO", format="json", filename="database.jsonl"
        ),
        description=(
            "Statements, transactions and migrations. Disabled by default: at TRACE "
            "this channel out-volumes the whole platform, and it is only read while "
            "diagnosing a database problem."
        ),
    )
    rotation: RotationConfig = Field(
        default_factory=RotationConfig,
        description="Rotation policy shared by every file sink.",
    )
    asynchronous: bool = Field(
        default=False,
        description=(
            "Hand file writes to a background thread so a caller never blocks on disk "
            "I/O. Worth it for a throughput-sensitive run; off by default because a "
            "queued record can be lost on a hard kill, and a lost record during "
            "development is more expensive than a microsecond of latency."
        ),
    )
    queue_size: int = Field(
        default=8192,
        ge=64,
        le=1_048_576,
        description=(
            "Bounded queue for asynchronous logging. When it fills, records are dropped "
            "and counted rather than blocking the producer: a research run must not "
            "stall because a disk is slow, and the drop count makes the loss visible."
        ),
    )
    capture_resources: bool = Field(
        default=False,
        description=(
            "Attach CPU, memory and thread state to records emitted through the "
            "logging middleware. Off by default - it is diagnostic instrumentation, "
            "not something every INFO line should carry."
        ),
    )
    crash_reports: bool = Field(
        default=True,
        description=(
            "Install exception hooks that write a JSON crash report - context, "
            "traceback, resource state - for uncaught exceptions on any thread. On by "
            "default: the cost is zero until something crashes."
        ),
    )
    crash_report_dir: str = Field(
        default="crashes",
        description="Directory for crash reports, relative to the log directory.",
    )
    logger_levels: dict[str, LogLevel] = Field(
        default_factory=dict,
        description=(
            "Per-logger level overrides, keyed by logger name. Lets a deployment "
            "quieten one noisy component, or raise one to TRACE while reproducing a "
            "bug, without changing the level for everything else."
        ),
    )

    @property
    def uses_daily_rotation(self) -> bool:
        """Return whether file sinks roll on a daily boundary.

        Returns:
            ``True`` when rotation is time-based rather than size-based.
        """
        return self.rotation.when == "daily"


class ResearchConfig(_Section):
    """Defaults governing research execution."""

    seed: int = Field(
        default=20_260_803,
        ge=0,
        lt=2**32,
        description=(
            "Root seed for the run. Every component derives its own generator from "
            "this value, and it is recorded in each experiment record."
        ),
    )
    max_workers: int = Field(
        default=0,
        ge=0,
        le=1024,
        description=(
            "Worker processes for parallel work. 0 means 'decide from the machine' "
            "at start-up; an explicit value is required in production so that "
            "results do not depend on which host ran them."
        ),
    )
    cache_enabled: bool = Field(
        default=True,
        description="Reuse derived data (features, indicator series) across runs.",
    )
    default_timeframe: str = Field(
        default="1h",
        min_length=1,
        description="Timeframe assumed when a study does not state one.",
    )
    strict_validation: bool = Field(
        default=True,
        description=(
            "Escalate data-quality warnings to errors. On by default: a study that "
            "silently proceeds over a gap in its data produces a number nobody can trust."
        ),
    )


class DataConfig(_Section):
    """How market data is loaded.

    Every field here is a *default*; a caller can override any of them per load.
    They exist so a deployment can state its house policy once - how strict to
    be about a source it could not fully identify, how much memory to give the
    cache - rather than at four hundred call sites.
    """

    rows_per_chunk: int = Field(
        default=65_536,
        ge=1_024,
        le=1_048_576,
        description=(
            "Bars per columnar block. One block of six float64 columns is about "
            "3 MB at the default, which keeps NumPy operations cache-friendly and "
            "leaves a dozen in flight across parallel workers comfortable."
        ),
    )
    max_rejection_rate: float = Field(
        default=0.01,
        ge=0.0,
        le=1.0,
        description=(
            "Fraction of rows that may fail to parse before a load fails. A file "
            "where one row in a hundred is unreadable was misread, not merely "
            "imperfect, and returning the other 99% looks like success."
        ),
    )
    require_confident_spec: bool = Field(
        default=True,
        description=(
            "Refuse a source whose delimiter, decimal mark or date order could not "
            "be determined. Turning this off is reasonable only once an operator "
            "has looked at the file."
        ),
    )
    parallel_workers: int = Field(
        default=1,
        ge=1,
        le=64,
        description=(
            "Threads used when loading several sources. Parallelism is across "
            "sources, never within one: a delimited file cannot be split without "
            "knowing where its rows begin."
        ),
    )
    cache_capacity_mib: int = Field(
        default=512,
        ge=0,
        le=65_536,
        description=(
            "Memory ceiling for the load cache; 0 disables caching. Bounded by "
            "bytes rather than by entry count, because entries differ in size by "
            "four orders of magnitude."
        ),
    )
    checkpoint_every_rows: int = Field(
        default=0,
        ge=0,
        description=(
            "Rows between resume checkpoints; 0 disables them. Worth enabling for "
            "conversions measured in hours, where 'start again' is not a recovery "
            "strategy."
        ),
    )
    source_timezone: str = Field(
        default="",
        description=(
            "Timezone the sources' naive timestamps are in, as UTC or a fixed "
            "offset such as UTC+2. Empty assumes UTC and records the assumption. "
            "Named regional zones are resolved by aqrp.sessions; declare one there "
            "and convert, rather than assuming an offset here."
        ),
    )


class QualityConfig(_Section):
    """Thresholds the data-quality engine judges against.

    Every threshold is a *judgement* rather than a fact, which is why they are
    configuration: a four-sigma return is extraordinary in an equity index and
    ordinary in a crypto pair. A finding produced by one of these carries a
    confidence below 1.0 to say so.
    """

    spike_sigma: float = Field(
        default=8.0,
        gt=0.0,
        le=100.0,
        description=(
            "Return magnitude, in standard deviations of this series' own "
            "returns, at which a move is reported as a spike."
        ),
    )
    range_sigma: float = Field(
        default=8.0, gt=0.0, le=100.0, description="Bar range at which a bar is an outlier."
    )
    volume_sigma: float = Field(
        default=10.0, gt=0.0, le=100.0, description="Volume at which a bar is an outlier."
    )
    spread_sigma: float = Field(
        default=6.0, gt=0.0, le=100.0, description="Spread width at which a spread is abnormal."
    )
    bad_tick_reversion: float = Field(
        default=0.8,
        ge=0.0,
        le=1.0,
        description=(
            "Fraction of a spike that must reverse on the next bar for it to be a "
            "bad print rather than a real move. No genuine move gives back four "
            "fifths of itself immediately."
        ),
    )
    constant_price_run: int = Field(
        default=10,
        ge=2,
        description="Consecutive identical closes before a run is reported as suspicious.",
    )
    zero_volume_run: int = Field(
        default=20,
        ge=2,
        description="Consecutive zero-volume bars before a feed is reported as stale.",
    )
    min_bars_for_statistics: int = Field(
        default=100,
        ge=10,
        description=(
            "Bars below which no statistical rule runs. A deviation from thirty "
            "bars is not a distribution, and thresholding against one produces "
            "confident nonsense."
        ),
    )
    minimum_score: float = Field(
        default=0.0,
        ge=0.0,
        le=100.0,
        description=(
            "Quality score a dataset must reach to be used. 0 accepts anything "
            "the engine did not call unusable; a production deployment raises it."
        ),
    )
    clean_on_load: bool = Field(
        default=False,
        description=(
            "Apply the mechanical repairs - deduplicate, sort, drop impossible "
            "bars - as part of loading. Off by default so that what a source "
            "actually contained is observable before anything corrects it."
        ),
    )
    interpolate_bad_ticks: bool = Field(
        default=False,
        description=(
            "Replace bad ticks with an interpolation of their neighbours. This "
            "INVENTS prices that were never traded; every instance is flagged in "
            "the audit log, and a backtest over them measures the interpolation "
            "as much as the strategy."
        ),
    )


class SessionsConfig(_Section):
    """Which market sessions the platform labels bars with, and in which clocks.

    Every field is a *default*; a caller can build a session engine with any
    catalogue it likes. They exist so a deployment states its house convention
    once - which venue's calendar, which broker clock the source data is stamped
    in - rather than at every call site.
    """

    default_catalogue: Literal["forex", "crypto", "exchange"] = Field(
        default="forex",
        description=(
            "Which session catalogue applies when a caller names none. "
            "'exchange' requires default_exchange to be set."
        ),
    )
    default_exchange: str = Field(
        default="",
        description=(
            "Venue code whose trading hours and calendar apply, for the "
            "exchange catalogue. Empty is valid only for the forex and crypto "
            "catalogues, which have no venue."
        ),
    )
    local_timezone: str = Field(
        default="UTC",
        min_length=1,
        description="The researcher's wall clock. Display only; never a boundary.",
    )
    broker_timezone: str = Field(
        default="UTC",
        min_length=1,
        description=(
            "The clock the source data is stamped in. A fixed offset such as "
            "UTC+2 is accepted as well as an IANA region, because most "
            "MetaTrader servers are effectively the former."
        ),
    )
    window_cache_days: int = Field(
        default=1_024,
        ge=1,
        le=65_536,
        description=(
            "Days of generated session windows the engine retains. Bounded so a "
            "twenty-year backtest cannot grow the cache without limit."
        ),
    )
    extra_holidays: dict[str, list[str]] = Field(
        default_factory=dict,
        description=(
            "One-off closures no rule generates, as venue code to ISO dates. "
            "The supported way to record a national day of mourning or an "
            "exchange outage; the built-in calendars ship recurring statutory "
            "holidays only."
        ),
    )

    @model_validator(mode="after")
    def _require_exchange_for_venue_catalogue(self) -> SessionsConfig:
        """Ensure an exchange catalogue names a venue.

        Returns:
            The validated section.

        Raises:
            ValueError: If the exchange catalogue was selected without a venue.
                There is no such thing as "the equity session" - Tokyo's and New
                York's share no hour of the day - so the platform refuses rather
                than picking one.
        """
        if self.default_catalogue == "exchange" and not self.default_exchange:
            message = (
                "sessions.default_exchange is required when "
                "sessions.default_catalogue is 'exchange'"
            )
            raise ValueError(message)
        return self


class ResamplingConfig(_Section):
    """Defaults for timeframe conversion.

    The two that matter are ``timezone`` and ``label``. A daily bar reckoned in
    UTC and one reckoned in New York disagree about which day a 22:00 print
    belongs to, every day of the year; a series labelled at its close and read as
    though labelled at its open is shifted by one bar, which looks like an
    extraordinarily good signal. Both are settings rather than assumptions for
    exactly that reason.
    """

    timezone: str = Field(
        default="UTC",
        min_length=1,
        description=(
            "Zone daily, weekly and monthly boundaries are reckoned in. Ignored "
            "for intraday targets, whose boundaries are epoch arithmetic."
        ),
    )
    week_start: int = Field(
        default=0,
        ge=0,
        le=6,
        description=(
            "Weekday a week begins on, Monday 0. A foreign-exchange week starts "
            "on Sunday, which is 6."
        ),
    )
    label: Literal["open", "close"] = Field(
        default="open",
        description=(
            "Which end of its bucket an output bar is stamped with. 'open' is "
            "what MetaTrader and most retail feeds use, and is the default "
            "because a bar stamped at its open has a timestamp known before its "
            "prices are - which is what makes look-ahead detectable."
        ),
    )
    partial: Literal["keep", "drop", "drop_last"] = Field(
        default="keep",
        description=(
            "What to do with a bar built from fewer source bars than it should "
            "contain. 'keep' marks it partial and emits it: a half day produces "
            "a short bar that is entirely real."
        ),
    )
    min_completeness: float = Field(
        default=0.0,
        ge=0.0,
        le=1.0,
        description=(
            "Fraction of its expected source bars an output bar must contain to "
            "count as complete. 0 treats any bar with a source bar as complete."
        ),
    )
    validate_output: bool = Field(
        default=False,
        description=(
            "Check every conversion's output against the series that produced "
            "it. Costs roughly what the conversion does, so it is off by "
            "default: worth paying once against a new vendor's data, not worth "
            "paying on every conversion of a series already checked."
        ),
    )
    parallel_workers: int = Field(
        default=1,
        ge=1,
        le=64,
        description=(
            "Threads used when converting several series. Parallelism is across "
            "series, never within one: splitting a single series means deciding "
            "where its buckets fall, which is the work."
        ),
    )


class InstrumentsConfig(_Section):
    """Defaults for contract rolls and corporate-action adjustment.

    Every field is a *default*; a caller can prepare a series under any policy
    it likes. They exist so a deployment states its house convention once -
    which roll trigger, which adjustment arithmetic, whether dividends are
    corrected - rather than at every call site, and so that the convention is
    part of the recorded configuration rather than of whoever wrote the script.

    The two that change every number in a series are ``roll_trigger`` and
    ``adjustment_method``. A volume roll and a five-day roll disagree by days,
    the days carry returns, and a back-adjusted series and a ratio-adjusted one
    disagree materially over a multi-year window.
    """

    roll_trigger: Literal[
        "automatic",
        "volume",
        "open_interest",
        "volume_and_open_interest",
        "calendar_days",
        "trading_days",
        "first_notice",
    ] = Field(
        default="automatic",
        description=(
            "What moves a continuous futures series to the next contract. "
            "'automatic' uses open interest where the data supports it, volume "
            "where it does not, and the trading-day distance where neither "
            "column carries information."
        ),
    )
    roll_offset_days: int = Field(
        default=5,
        ge=0,
        le=90,
        description=(
            "Days before the roll deadline at which a date trigger fires. The "
            "deadline is first notice for a physically settled contract and the "
            "last trading day for a cash-settled one."
        ),
    )
    roll_confirmation_days: int = Field(
        default=1,
        ge=1,
        le=30,
        description=(
            "Consecutive bars a liquidity trigger must hold before it fires. "
            "One reproduces the literal rule; three is what stops a single "
            "block trade from moving a whole series."
        ),
    )
    roll_buffer_days: int = Field(
        default=1,
        ge=0,
        le=30,
        description=(
            "Trading days before the roll deadline past which no roll may "
            "happen, whatever the trigger says. The margin between a research "
            "series and a delivery notice."
        ),
    )
    adjustment_method: Literal[
        "none",
        "backward_ratio",
        "backward_difference",
        "forward_ratio",
        "forward_difference",
    ] = Field(
        default="backward_difference",
        description=(
            "How the price discontinuity at each roll is corrected. Difference "
            "preserves absolute point moves and can take a long history below "
            "zero; ratio preserves percentage returns and cannot."
        ),
    )
    adjust_dividends: bool = Field(
        default=True,
        description=(
            "Correct ordinary cash dividends, producing a total-return equity "
            "series. Off gives a price-return series, which is what a chart "
            "shows and what an index level usually means."
        ),
    )
    adjust_special_dividends: bool = Field(
        default=True,
        description=(
            "Correct special dividends. Separate from the ordinary kind because "
            "a special is often a material share of the price and some "
            "conventions treat it as a capital event rather than income."
        ),
    )
    adjust_volume: bool = Field(
        default=True,
        description=(
            "Scale historical volumes by the share-count change, so a turnover "
            "series is comparable across a split."
        ),
    )
    validate_adjusted: bool = Field(
        default=True,
        description=(
            "Check every adjusted series against the prices that produced it. "
            "On by default: an adjustment that is wrong produces a plausible "
            "chart, and the round-trip check is the only thing that catches it."
        ),
    )


class FeaturesConfig(_Section):
    """Defaults for the feature pipeline.

    Nothing here changes a feature's *value*; everything here changes what a
    build costs or which rows survive it. The one exception is ``dtype``, and it
    narrows only - every computation happens at ``float64`` whatever it says.
    """

    workers: int = Field(
        default=1,
        ge=1,
        le=64,
        description=(
            "Threads used to compute independent features. Parallelism is "
            "across features, never within one: a single column is one NumPy "
            "reduction, and splitting it means deciding where its windows fall."
        ),
    )
    cache_bytes: int = Field(
        default=268_435_456,
        ge=0,
        description=(
            "Ceiling on the feature cache, in bytes. Zero disables it. Bounded "
            "in bytes rather than in entries because a hundred columns of a "
            "thousand bars and a hundred of ten million are the same count and "
            "four orders of magnitude apart in memory."
        ),
    )
    trim_warmup: bool = Field(
        default=False,
        description=(
            "Drop the leading rows no feature can fill. Off by default so that "
            "a frame is aligned with the bars it was computed from; a study "
            "trims once, at the point it fits a model."
        ),
    )
    drop_labels: bool = Field(
        default=False,
        description=(
            "Remove forward-looking columns from a built frame. Off by default "
            "because a training set needs them; they are flagged either way and "
            "are excluded from the model-input matrix regardless."
        ),
    )
    validate_features: bool = Field(
        default=True,
        description=(
            "Check every built frame for leakage, understated warm-up, "
            "constants, infinities and duplicates. On by default: a feature "
            "matrix's failures all look like correct feature matrices."
        ),
    )
    dtype: Literal["float64", "float32"] = Field(
        default="float64",
        description=(
            "Width of the output columns. Narrowing happens last, after every "
            "computation has been done at float64 - a variance computed in "
            "float32 on a price series loses digits that cannot be recovered."
        ),
    )
    stream_rows: int = Field(
        default=65_536,
        ge=1,
        le=10_000_000,
        description=(
            "Rows per chunk in the streaming mode. Each chunk carries the "
            "pipeline's warm-up as an overlap, so streamed columns are "
            "identical to whole-series ones rather than approximately equal."
        ),
    )


class DatabaseConfig(_Section):
    """Persistence backend for experiment records and the knowledge base."""

    backend: Literal["sqlite", "postgresql", "memory"] = Field(
        default="sqlite",
        description=(
            "'sqlite' is the default single-host store; 'postgresql' backs shared "
            "deployments; 'memory' is for tests and never survives the process."
        ),
    )
    dsn: SecretStr | None = Field(
        default=None,
        description=(
            "Connection string for non-embedded backends. Held as a secret so it is "
            "redacted in logs, diagnostics and serialised configuration."
        ),
    )
    filename: str = Field(
        default="aqrp.sqlite3",
        description="Database file name inside the database directory, for sqlite.",
    )
    pool_size: int = Field(default=5, ge=1, le=100, description="Maximum pooled connections.")
    echo_sql: bool = Field(
        default=False, description="Log every statement. Development diagnostics only."
    )

    @model_validator(mode="after")
    def _require_dsn_for_server_backends(self) -> DatabaseConfig:
        """Ensure a server backend has somewhere to connect to.

        Returns:
            The validated section.

        Raises:
            ValueError: If a server backend was selected without a DSN. Caught
                at start-up rather than at the first write, which in a research
                run can be hours later.
        """
        if self.backend == "postgresql" and self.dsn is None:
            message = "database.dsn is required when database.backend is 'postgresql'"
            raise ValueError(message)
        return self


class ApiConfig(_Section):
    """REST API and dashboard backend (delivered by Module 020)."""

    enabled: bool = Field(
        default=False,
        description="Whether the composition root starts an HTTP server.",
    )
    host: str = Field(
        default="127.0.0.1",
        description=(
            "Bind address. Loopback by default: a research API exposes experiment "
            "data and must be bound to a public interface deliberately, never by default."
        ),
    )
    port: int = Field(default=8080, ge=1, le=65_535, description="TCP port.")
    workers: int = Field(default=1, ge=1, le=64, description="Server worker processes.")
    cors_origins: tuple[str, ...] = Field(
        default=(),
        description="Exact origins permitted by CORS. Wildcards are rejected.",
    )
    request_timeout_seconds: float = Field(
        default=30.0, gt=0, le=600, description="Per-request wall-clock budget."
    )

    @field_validator("cors_origins")
    @classmethod
    def _reject_wildcard_origins(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        """Reject wildcard CORS origins.

        Args:
            value: The configured origins.

        Returns:
            The validated origins.

        Raises:
            ValueError: If any entry is ``*``. A wildcard on an API that serves
                unpublished research is a data-exfiltration path, and it is
                never what the author meant beyond a five-minute demo.
        """
        if any(origin.strip() == "*" for origin in value):
            message = "api.cors_origins must list exact origins; '*' is not permitted"
            raise ValueError(message)
        return value


class PluginConfig(_Section):
    """Plugin discovery and loading policy."""

    enabled: bool = Field(default=True, description="Master switch for the plugin system.")
    load_entry_points: bool = Field(
        default=True,
        description=(
            "Discover plugins advertised by installed distributions under the "
            "'aqrp.plugins' entry-point group."
        ),
    )
    modules: tuple[str, ...] = Field(
        default=(),
        description=(
            "Modules loaded explicitly, in order. Used for in-repo plugins and for "
            "pinning load order when it matters."
        ),
    )
    denied: tuple[str, ...] = Field(
        default=(),
        description=(
            "Plugin names that are never loaded even when discovered. The escape "
            "hatch for disabling a broken third-party plugin without uninstalling it."
        ),
    )
    fail_fast: bool = Field(
        default=True,
        description=(
            "Abort start-up when a plugin fails to load. On by default: a run whose "
            "plugin set differs from the recorded one is not the run it claims to be."
        ),
    )


class TelemetryConfig(_Section):
    """In-process metrics and performance instrumentation."""

    metrics_enabled: bool = Field(
        default=True, description="Collect in-process counters, gauges and histograms."
    )
    performance_logging: bool = Field(
        default=True, description="Emit timing samples to the performance channel."
    )
    slow_operation_seconds: float = Field(
        default=5.0,
        gt=0,
        description="Operations exceeding this are logged at WARNING with their timing.",
    )


class PlatformConfig(_Section):
    """The complete, validated configuration of a platform instance.

    Built exclusively by :class:`~aqrp.config.loader.ConfigLoader`. Constructing
    one directly is legitimate in tests, where stating the few fields under test
    is clearer than writing a YAML fixture.
    """

    schema_version: int = Field(
        default=CONFIG_SCHEMA_VERSION,
        ge=1,
        description=(
            "Version of the configuration schema this tree was written for. "
            "A file declaring an older version is migrated on load; one "
            "declaring a newer version is refused rather than mis-read."
        ),
    )
    profile: Profile = Field(
        default=Profile(DEFAULT_PROFILE),
        description="The environment this instance is running as.",
    )
    modules: dict[str, dict[str, Any]] = Field(
        default_factory=dict,
        description=(
            "Per-module and per-plugin configuration, keyed by section name. "
            "Held untyped here and validated against the model each module "
            "registers with aqrp.config.registry, so adding a module never "
            "requires editing PlatformConfig."
        ),
    )
    app: AppConfig = Field(default_factory=AppConfig)
    paths: PathsConfig = Field(default_factory=PathsConfig)
    logging: LoggingConfig = Field(default_factory=LoggingConfig)
    research: ResearchConfig = Field(default_factory=ResearchConfig)
    database: DatabaseConfig = Field(default_factory=DatabaseConfig)
    data: DataConfig = Field(default_factory=DataConfig)
    quality: QualityConfig = Field(default_factory=QualityConfig)
    sessions: SessionsConfig = Field(default_factory=SessionsConfig)
    resampling: ResamplingConfig = Field(default_factory=ResamplingConfig)
    instruments: InstrumentsConfig = Field(default_factory=InstrumentsConfig)
    features: FeaturesConfig = Field(default_factory=FeaturesConfig)
    api: ApiConfig = Field(default_factory=ApiConfig)
    plugins: PluginConfig = Field(default_factory=PluginConfig)
    telemetry: TelemetryConfig = Field(default_factory=TelemetryConfig)

    @model_validator(mode="after")
    def _enforce_production_guarantees(self) -> PlatformConfig:
        """Apply the stricter rules that production carries.

        Returns:
            The validated configuration.

        Raises:
            ValueError: If a setting that is merely inconvenient in development
                would be dangerous in production. These are checked here rather
                than in the profile overlay so that they hold however the value
                arrived - YAML, environment variable or CLI override.
        """
        if not self.profile.is_production:
            return self

        problems: list[str] = []
        if self.database.echo_sql:
            problems.append("database.echo_sql must be false in production")
        if self.research.max_workers == 0:
            problems.append(
                "research.max_workers must be set explicitly in production so that "
                "results do not depend on the host's core count"
            )
        if self.api.enabled and self.api.host == "0.0.0.0":  # noqa: S104 - detection, not a bind
            problems.append(
                "api.host 0.0.0.0 exposes the research API on every interface; "
                "bind to a specific address"
            )
        if problems:
            message = "; ".join(problems)
            raise ValueError(message)
        return self

    def redacted_dump(self) -> dict[str, Any]:
        """Return the configuration with secrets replaced by a marker.

        This is the only representation permitted in logs, diagnostics output,
        experiment records and bug reports.

        Returns:
            A JSON-ready mapping in which every :class:`~pydantic.SecretStr`
            field is rendered masked rather than as its value.
        """
        return self.model_dump(mode="json")

    def fingerprint_source(self) -> dict[str, Any]:
        """Return the mapping fingerprinted into experiment records.

        Path values are excluded: two runs of the same study on two machines
        differ in their absolute paths but are the same experiment, and
        including paths would make every fingerprint host-specific.

        Returns:
            A JSON-ready mapping of the reproducibility-relevant configuration.
        """
        payload = self.model_dump(mode="json")
        payload.pop("paths", None)
        return payload

    def section(self, name: str) -> dict[str, Any]:
        """Return one module's raw configuration subtree.

        Args:
            name: Section name under ``modules``.

        Returns:
            The raw subtree, or an empty mapping when the section is absent -
            so a module with usable defaults needs no configuration at all.
            Validate it with
            :meth:`~aqrp.config.registry.ConfigSectionRegistry.validate` rather
            than reading raw values; this accessor exists for the registry and
            for diagnostics.
        """
        return dict(self.modules.get(name.strip().lower(), {}))

    def has_section(self, name: str) -> bool:
        """Return whether configuration carries a subtree for a module.

        Args:
            name: Section name under ``modules``.

        Returns:
            ``True`` when the section is present.
        """
        return name.strip().lower() in self.modules
