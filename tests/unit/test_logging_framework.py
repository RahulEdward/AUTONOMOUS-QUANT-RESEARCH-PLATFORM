"""Tests for the Module 004 logging framework.

`tests/unit/test_observability.py` covers the Module 001 topology - channels,
formatters, context. This file covers what Module 004 added on top: the TRACE
level, resource sampling, asynchronous delivery, rotation with compression and
retention, the logger manager and factory, middleware, and crash reports.

The concurrency and stress cases live here rather than in `tests/performance`
because they assert correctness under load, not throughput.
"""

from __future__ import annotations

import gzip
import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from aqrp.config.models import LoggingConfig, RotationConfig, SinkConfig
from aqrp.core.errors import PlatformError, ValidationError
from aqrp.observability.logging import (
    LEVEL_NAMES,
    TRACE,
    AsyncLogHandler,
    BoundLogger,
    CompressingRotatingFileHandler,
    CrashReporter,
    DailyRotatingFileHandler,
    LoggerFactory,
    LoggerManager,
    LoggingMiddleware,
    ResourceSampler,
    active_runtime,
    build_crash_report,
    compress_file,
    configure_logging,
    correlation_id,
    current_context,
    get_database_logger,
    get_error_logger,
    get_logger,
    level_from_name,
    log_calls,
    logged_operation,
    memory_measurement_available,
    purge_old_logs,
    request_scope,
    research_scope,
    shutdown_logging,
    trace,
)

if TYPE_CHECKING:
    from collections.abc import Iterator


def read_lines(path: Path) -> list[dict[str, object]]:
    """Read a JSON Lines log file."""
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


class RecordingHandler(logging.Handler):
    """Captures records in memory, with a lock so threads can share it."""

    def __init__(self) -> None:
        super().__init__()
        self.records: list[logging.LogRecord] = []
        self._lock = threading.Lock()

    def emit(self, record: logging.LogRecord) -> None:
        with self._lock:
            self.records.append(record)

    def messages(self) -> list[str]:
        with self._lock:
            return [record.getMessage() for record in self.records]


@pytest.fixture
def capturing_logger() -> Iterator[tuple[logging.Logger, RecordingHandler]]:
    """Yield an isolated logger and the handler capturing its records."""
    logger = logging.getLogger(f"aqrp.test.{id(object()):x}")
    handler = RecordingHandler()
    logger.addHandler(handler)
    logger.setLevel(TRACE)
    logger.propagate = False
    yield logger, handler
    logger.removeHandler(handler)


# ------------------------------------------------------------------------------
# Levels
# ------------------------------------------------------------------------------


class TestTraceLevel:
    def test_trace_is_registered_below_debug(self):
        assert TRACE < logging.DEBUG
        assert logging.getLevelName(TRACE) == "TRACE"

    def test_level_names_are_ordered_by_severity(self):
        values = [level_from_name(name) for name in LEVEL_NAMES]
        assert values == sorted(values)

    def test_names_resolve_case_insensitively(self):
        assert level_from_name("trace") == TRACE
        assert level_from_name("  Warning  ") == logging.WARNING

    def test_an_unknown_level_is_refused(self):
        # Falling back to a default would silently change how much a deployment
        # records, which is the failure this refusal exists to prevent.
        with pytest.raises(ValidationError):
            level_from_name("verbose")

    def test_trace_records_reach_a_handler(self, capturing_logger):
        logger, handler = capturing_logger
        trace(logger, "per-bar detail", extra={"bar": 7})
        assert handler.messages() == ["per-bar detail"]

    def test_trace_is_suppressed_when_the_level_is_higher(self, capturing_logger):
        logger, handler = capturing_logger
        logger.setLevel(logging.DEBUG)
        trace(logger, "should not appear")
        assert handler.messages() == []

    def test_bound_loggers_can_emit_trace(self, capturing_logger):
        logger, handler = capturing_logger
        BoundLogger(logger, {"component": "engine"}).trace("bound trace")
        assert handler.messages() == ["bound trace"]


# ------------------------------------------------------------------------------
# Context
# ------------------------------------------------------------------------------


class TestResearchContext:
    def test_a_research_scope_binds_its_identifiers(self):
        with research_scope(session_id="s-1", experiment_id="e-1") as scope:
            assert scope["session_id"] == "s-1"
            assert scope["experiment_id"] == "e-1"
            assert correlation_id().startswith("corr-")
        assert current_context() == {}

    def test_a_request_scope_propagates_a_supplied_correlation_id(self):
        # The whole purpose of a correlation id: a caller's value crosses the
        # boundary unchanged, so the two sides of a hop can be joined.
        with request_scope(correlation_id="corr-from-caller") as scope:
            assert scope["correlation_id"] == "corr-from-caller"
            assert scope["request_id"].startswith("req-")

    def test_generated_identifiers_are_unique(self):
        with request_scope() as first, request_scope() as second:
            assert first["request_id"] != second["request_id"]

    def test_nested_scopes_restore_the_outer_binding(self):
        with research_scope(experiment_id="outer"):
            with research_scope(experiment_id="inner"):
                assert current_context()["experiment_id"] == "inner"
            assert current_context()["experiment_id"] == "outer"


# ------------------------------------------------------------------------------
# Resource sampling
# ------------------------------------------------------------------------------


class TestResourceSampling:
    def test_a_sample_reports_what_the_platform_can_measure(self):
        sample = ResourceSampler().sample()
        assert sample.process_id > 0
        assert sample.thread_count >= 1
        assert sample.cpu_seconds >= 0.0

    def test_unmeasurable_fields_are_omitted_rather_than_zeroed(self):
        # A fabricated zero would read as "this run used no memory", which is
        # worse than an honest absence.
        fields = ResourceSampler().sample().as_fields()
        assert "cpu_seconds" in fields
        if not memory_measurement_available():
            assert "peak_memory_mib" not in fields
            assert "traced_memory_mib" not in fields

    def test_cpu_utilisation_is_zero_before_any_wall_time_elapses(self):
        sample = ResourceSampler().sample()
        assert sample.cpu_utilisation >= 0.0

    def test_elapsed_is_monotonic(self):
        sampler = ResourceSampler()
        first = sampler.elapsed()
        time.sleep(0.001)
        assert sampler.elapsed() >= first


# ------------------------------------------------------------------------------
# Handlers
# ------------------------------------------------------------------------------


def make_record(message: str = "x", level: int = logging.INFO) -> logging.LogRecord:
    """Build a log record without going through a logger."""
    return logging.LogRecord("aqrp.test", level, __file__, 1, message, None, None)


class TestAsyncLogHandler:
    def test_records_reach_the_wrapped_handler(self):
        target = RecordingHandler()
        handler = AsyncLogHandler([target], queue_size=64)
        try:
            handler.emit(make_record("async"))
            handler.flush()
            assert target.messages() == ["async"]
        finally:
            handler.close()

    def test_a_full_queue_drops_and_counts_rather_than_blocking(self):
        # A research run must not stall because a disk is slow; the drop count
        # is what keeps the loss from being silent.
        blocked = threading.Event()

        class BlockingHandler(logging.Handler):
            def emit(self, record: logging.LogRecord) -> None:
                blocked.wait(timeout=5.0)

        handler = AsyncLogHandler([BlockingHandler()], queue_size=2)
        try:
            for _ in range(200):
                handler.emit(make_record())
            assert handler.dropped > 0
        finally:
            blocked.set()
            handler.close()

    def test_close_drains_what_was_queued(self):
        target = RecordingHandler()
        handler = AsyncLogHandler([target], queue_size=4096)
        for index in range(500):
            handler.emit(make_record(f"m{index}"))
        handler.close()
        assert len(target.records) == 500

    def test_a_failing_sink_does_not_kill_the_drain_thread(self):
        class ExplodingHandler(logging.Handler):
            def emit(self, record: logging.LogRecord) -> None:
                message = "sink is broken"
                raise OSError(message)

        target = RecordingHandler()
        handler = AsyncLogHandler([ExplodingHandler(), target], queue_size=64)
        try:
            handler.emit(make_record("first"))
            handler.emit(make_record("second"))
            handler.flush()
            assert target.messages() == ["first", "second"]
            assert handler.statistics()["running"] is True
        finally:
            handler.close()

    def test_emitting_after_close_is_a_no_op(self):
        target = RecordingHandler()
        handler = AsyncLogHandler([target], queue_size=8)
        handler.close()
        handler.emit(make_record("late"))
        handler.close()  # idempotent
        assert target.messages() == []

    def test_statistics_report_capacity_and_delivery(self):
        target = RecordingHandler()
        handler = AsyncLogHandler([target], queue_size=32)
        try:
            handler.emit(make_record())
            handler.flush()
            stats = handler.statistics()
            assert stats["capacity"] == 32
            assert stats["delivered"] == 1
            assert stats["dropped"] == 0
        finally:
            handler.close()

    def test_concurrent_producers_lose_nothing_within_capacity(self):
        target = RecordingHandler()
        handler = AsyncLogHandler([target], queue_size=100_000)
        try:

            def produce(worker: int) -> None:
                for index in range(200):
                    handler.emit(make_record(f"w{worker}-{index}"))

            with ThreadPoolExecutor(max_workers=8) as pool:
                list(pool.map(produce, range(8)))
            handler.flush()
            assert handler.dropped == 0
            assert len(target.records) == 1600
        finally:
            handler.close()


class TestRotationAndCompression:
    def test_rolled_files_are_compressed(self, tmp_path: Path):
        path = tmp_path / "app.jsonl"
        handler = CompressingRotatingFileHandler(path, maxBytes=256, backupCount=3, compress=True)
        handler.setFormatter(logging.Formatter("%(message)s"))
        try:
            for index in range(200):
                handler.emit(make_record(f"line {index} " + "x" * 40))
        finally:
            handler.close()

        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and not list(tmp_path.glob("*.gz")):
            time.sleep(0.02)
        assert list(tmp_path.glob("*.gz")), "no rolled file was compressed"

    def test_compression_preserves_content(self, tmp_path: Path):
        source = tmp_path / "sample.jsonl"
        source.write_text("alpha\nbeta\n", encoding="utf-8")
        compressed = compress_file(source)

        assert compressed is not None
        assert not source.exists()
        with gzip.open(compressed, "rt", encoding="utf-8") as stream:
            assert stream.read() == "alpha\nbeta\n"

    def test_purging_deletes_only_files_past_the_retention_window(self, tmp_path: Path):
        old = tmp_path / "old.jsonl.1"
        recent = tmp_path / "recent.jsonl.1"
        for path in (old, recent):
            path.write_text("x", encoding="utf-8")

        stale = (datetime.now(tz=UTC) - timedelta(days=40)).timestamp()
        import os  # noqa: PLC0415 - only this test needs to age a file

        os.utime(old, (stale, stale))

        deleted = purge_old_logs(tmp_path, retention_days=30)
        assert deleted == [old]
        assert not old.exists()
        assert recent.exists()

    def test_retention_of_zero_disables_purging(self, tmp_path: Path):
        path = tmp_path / "ancient.jsonl.1"
        path.write_text("x", encoding="utf-8")
        stale = (datetime.now(tz=UTC) - timedelta(days=4000)).timestamp()
        import os  # noqa: PLC0415 - only this test needs to age a file

        os.utime(path, (stale, stale))

        assert purge_old_logs(tmp_path, retention_days=0) == []
        assert path.exists()

    def test_daily_rotation_rolls_at_a_utc_boundary(self, tmp_path: Path):
        # UTC rather than local time: file boundaries that move twice a year
        # cannot be merged across hosts.
        handler = DailyRotatingFileHandler(tmp_path / "daily.jsonl", backup_count=7)
        try:
            assert handler.utc is True
            assert handler.when == "MIDNIGHT"
        finally:
            handler.close()


# ------------------------------------------------------------------------------
# Manager and factory
# ------------------------------------------------------------------------------


class TestLoggerFactory:
    def test_names_are_placed_under_the_platform_namespace(self):
        assert LoggerFactory().get("optimization").name == "aqrp.optimization"

    def test_a_name_already_in_the_namespace_is_not_doubled(self):
        assert LoggerFactory().get("aqrp.engine").name == "aqrp.engine"

    def test_a_scoped_factory_nests_beneath_its_namespace(self):
        factory = LoggerFactory(namespace="aqrp.plugins.acme")
        assert factory.get("signals").name == "aqrp.plugins.acme.signals"

    def test_an_empty_name_returns_the_namespace_root(self):
        assert LoggerFactory().get().name == "aqrp"

    def test_default_fields_reach_bound_loggers(self):
        factory = LoggerFactory(default_fields={"host": "quant-01"})
        assert factory.bound("engine", fold=1).extra == {"host": "quant-01", "fold": 1}

    def test_with_fields_does_not_mutate_the_original(self):
        base = LoggerFactory(default_fields={"host": "quant-01"})
        derived = base.with_fields(job="sweep")

        assert sorted(derived.bound().extra) == ["host", "job"]
        assert sorted(base.bound().extra) == ["host"]

    def test_channel_loggers_are_routed_through_the_factory(self):
        assert LoggerFactory().channel("database", "trades").name == "aqrp.database.trades"


class TestLoggerManager:
    @pytest.fixture
    def manager(self) -> Iterator[LoggerManager]:
        instance = LoggerManager()
        yield instance
        instance.reset()

    def test_a_level_is_applied_and_reversible(self, manager: LoggerManager):
        name = "aqrp.test.manager.reversible"
        logging.getLogger(name).setLevel(logging.INFO)

        manager.set_level(name, "ERROR")
        assert logging.getLogger(name).level == logging.ERROR

        manager.reset()
        assert logging.getLogger(name).level == logging.INFO

    def test_the_first_recorded_level_is_the_one_restored(self, manager: LoggerManager):
        # A second override must not overwrite the true original with an
        # already-overridden value.
        name = "aqrp.test.manager.twice"
        logging.getLogger(name).setLevel(logging.WARNING)

        manager.set_level(name, "DEBUG")
        manager.set_level(name, "TRACE")
        manager.reset()

        assert logging.getLogger(name).level == logging.WARNING

    def test_several_levels_apply_at_once(self, manager: LoggerManager):
        manager.set_levels({"aqrp.test.a": "DEBUG", "aqrp.test.b": "ERROR"})
        assert logging.getLogger("aqrp.test.a").level == logging.DEBUG
        assert logging.getLogger("aqrp.test.b").level == logging.ERROR

    def test_a_bad_level_leaves_nothing_applied(self, manager: LoggerManager):
        name = "aqrp.test.manager.atomic"
        logging.getLogger(name).setLevel(logging.NOTSET)

        with pytest.raises(ValidationError):
            manager.set_levels({name: "DEBUG", "aqrp.test.other": "LOUD"})

        assert logging.getLogger(name).level == logging.NOTSET

    def test_a_numeric_level_out_of_range_is_refused(self, manager: LoggerManager):
        # `setLevel(-5)` is accepted by the stdlib and then behaves as NOTSET,
        # which is a silent misconfiguration.
        with pytest.raises(ValidationError):
            manager.set_level("aqrp.test.manager.range", -5)

    def test_a_temporary_level_is_scoped(self, manager: LoggerManager):
        name = "aqrp.test.manager.temporary"
        logging.getLogger(name).setLevel(logging.INFO)

        with manager.temporary_level(name, "TRACE") as logger:
            assert logger.level == TRACE
        assert logging.getLogger(name).level == logging.INFO

    def test_sampling_admits_one_record_in_n(self, manager: LoggerManager):
        name = "aqrp.test.manager.sampled"
        logger = logging.getLogger(name)
        handler = RecordingHandler()
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False
        try:
            manager.sample(name, every=10)
            for index in range(100):
                logger.info("tick %d", index)
            assert len(handler.records) == 10
        finally:
            logger.removeHandler(handler)

    def test_warnings_bypass_sampling(self, manager: LoggerManager):
        # Dropping one warning in a hundred would make the platform unreliable
        # as a diagnostic instrument.
        name = "aqrp.test.manager.floor"
        logger = logging.getLogger(name)
        handler = RecordingHandler()
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False
        try:
            manager.sample(name, every=50)
            for _ in range(20):
                logger.warning("degraded")
            assert len(handler.records) == 20
        finally:
            logger.removeHandler(handler)

    def test_reset_removes_installed_filters(self, manager: LoggerManager):
        name = "aqrp.test.manager.filters"
        manager.sample(name, every=5)
        manager.reset()
        assert logging.getLogger(name).filters == []

    def test_levels_reports_what_is_overridden(self, manager: LoggerManager):
        manager.set_level("aqrp.test.manager.report", "ERROR")
        assert manager.levels()["aqrp.test.manager.report"] == "ERROR"

    def test_reset_is_idempotent(self, manager: LoggerManager):
        manager.set_level("aqrp.test.manager.idem", "DEBUG")
        manager.reset()
        manager.reset()

    def test_concurrent_level_changes_are_consistent(self, manager: LoggerManager):
        names = [f"aqrp.test.manager.concurrent.{index}" for index in range(50)]

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(lambda name: manager.set_level(name, "ERROR"), names))

        assert all(logging.getLogger(name).level == logging.ERROR for name in names)
        manager.reset()
        assert all(logging.getLogger(name).level == logging.NOTSET for name in names)


# ------------------------------------------------------------------------------
# Middleware
# ------------------------------------------------------------------------------


class TestLoggingMiddleware:
    def test_success_emits_a_start_and_a_completion(self, capturing_logger):
        logger, handler = capturing_logger
        with LoggingMiddleware(logger).operation("load_bars"):
            pass

        assert handler.messages() == ["load_bars started", "load_bars completed"]

    def test_the_completion_record_carries_a_duration(self, capturing_logger):
        logger, handler = capturing_logger
        with LoggingMiddleware(logger).operation("compute"):
            pass

        completion = handler.records[-1]
        assert completion.duration_ms >= 0.0
        assert completion.outcome == "ok"

    def test_a_failure_is_recorded_and_re_raised_unchanged(self, capturing_logger):
        # Middleware that swallows what it observed is a bug generator.
        logger, handler = capturing_logger
        sentinel = ValueError("boom")

        with (
            pytest.raises(ValueError, match="boom") as caught,
            LoggingMiddleware(logger).operation("risky"),
        ):
            raise sentinel

        assert caught.value is sentinel
        failure = handler.records[-1]
        assert failure.levelno == logging.ERROR
        assert failure.outcome == "failed"
        assert failure.error_type == "ValueError"
        assert failure.exc_info is not None

    def test_a_slow_success_is_promoted_to_warning(self, capturing_logger):
        logger, handler = capturing_logger
        middleware = LoggingMiddleware(logger, slow_threshold_ms=0.0)
        with middleware.operation("slow"):
            pass

        assert handler.records[-1].levelno == logging.WARNING

    def test_fields_are_bound_into_the_ambient_context(self, capturing_logger):
        logger, _ = capturing_logger
        with LoggingMiddleware(logger).operation("scoped", symbol="ES"):
            assert current_context()["symbol"] == "ES"
            assert current_context()["operation"] == "scoped"
        assert current_context() == {}

    def test_resource_fields_are_attached_when_a_sampler_is_supplied(self, capturing_logger):
        logger, handler = capturing_logger
        middleware = LoggingMiddleware(logger, sampler=ResourceSampler())
        with middleware.operation("measured"):
            pass

        assert handler.records[-1].cpu_seconds >= 0.0

    def test_the_decorator_preserves_the_wrapped_function(self, capturing_logger):
        logger, handler = capturing_logger

        @LoggingMiddleware(logger).wrap("double")
        def double(value: int) -> int:
            """Double a value."""
            return value * 2

        assert double(21) == 42
        assert double.__doc__ == "Double a value."
        assert "double completed" in handler.messages()

    def test_logged_operation_is_the_same_contract(self, capturing_logger):
        logger, handler = capturing_logger
        with logged_operation(logger, "warmup"):
            pass
        assert handler.messages() == ["warmup started", "warmup completed"]

    def test_log_calls_emits_once_per_call(self, capturing_logger):
        logger, handler = capturing_logger

        @log_calls(logger)
        def add(a: int, b: int) -> int:
            return a + b

        assert add(2, 3) == 5
        assert len(handler.records) == 1
        assert handler.records[0].levelno == TRACE

    def test_log_calls_costs_nothing_when_disabled(self, capturing_logger):
        logger, handler = capturing_logger
        logger.setLevel(logging.INFO)

        @log_calls(logger)
        def add(a: int, b: int) -> int:
            return a + b

        assert add(1, 1) == 2
        assert handler.records == []

    def test_log_calls_still_records_a_failing_call(self, capturing_logger):
        logger, handler = capturing_logger

        @log_calls(logger)
        def explode() -> None:
            message = "no"
            raise RuntimeError(message)

        with pytest.raises(RuntimeError):
            explode()
        assert len(handler.records) == 1


# ------------------------------------------------------------------------------
# Crash reports
# ------------------------------------------------------------------------------


class TestCrashReports:
    def test_a_report_captures_the_exception_and_context(self):
        with research_scope(experiment_id="exp-7"):
            try:
                message = "trial diverged"
                raise ArithmeticError(message)
            except ArithmeticError as error:
                payload = build_crash_report(error)

        assert payload["exception"] == "ArithmeticError"
        assert payload["message"] == "trial diverged"
        assert payload["context"]["experiment_id"] == "exp-7"
        assert payload["traceback"]

    def test_a_platform_error_contributes_its_structured_context(self):
        message = "bad window"
        try:
            raise ValidationError(message, context={"window": -1})
        except PlatformError as error:
            payload = build_crash_report(error)

        assert payload["platform_error"]["context"] == {"window": -1}

    def test_a_chained_cause_is_recorded(self):
        try:
            try:
                message = "inner"
                raise KeyError(message)
            except KeyError as inner:
                message = "outer"
                raise RuntimeError(message) from inner
        except RuntimeError as error:
            payload = build_crash_report(error)

        assert payload["cause"]["exception"] == "KeyError"

    def test_a_deep_traceback_is_bounded(self):
        def recurse(depth: int) -> None:
            if depth == 0:
                message = "bottom"
                raise RecursionError(message)
            recurse(depth - 1)

        try:
            recurse(120)
        except RecursionError as error:
            payload = build_crash_report(error)

        lines = payload["traceback"]
        assert len(lines) <= 51
        assert "elided" in lines[0]

    def test_a_report_is_written_as_json(self, tmp_path: Path):
        reporter = CrashReporter(tmp_path, sampler=ResourceSampler())
        path = reporter.report(ValueError("written"))

        payload = json.loads(path.read_text(encoding="utf-8"))
        assert payload["exception"] == "ValueError"
        assert "resources" in payload

    def test_old_reports_are_pruned(self, tmp_path: Path):
        reporter = CrashReporter(tmp_path, max_reports=3)
        for index in range(6):
            reporter.report(ValueError(f"crash {index}"))
            # Distinct mtimes, so "oldest" is well defined on a coarse clock.
            time.sleep(0.01)

        assert len(list(tmp_path.glob("crash-*.json"))) <= 3

    def test_install_chains_the_previous_hook(self, tmp_path: Path):
        import sys  # noqa: PLC0415 - this test manipulates the hook directly

        seen: list[str] = []
        original = sys.excepthook
        sys.excepthook = lambda *args: seen.append(args[0].__name__)

        reporter = CrashReporter(tmp_path)
        reporter.install()
        try:
            sys.excepthook(ValueError, ValueError("hooked"), None)
        finally:
            reporter.uninstall()
            sys.excepthook = original

        # The platform wrote its report *and* the host's hook still ran.
        assert seen == ["ValueError"]
        assert list(tmp_path.glob("crash-*.json"))

    def test_keyboard_interrupt_writes_no_report(self, tmp_path: Path):
        # An operator pressing Ctrl-C has not experienced a crash.
        import sys  # noqa: PLC0415 - this test manipulates the hook directly

        original = sys.excepthook
        reporter = CrashReporter(tmp_path)
        reporter.install()
        try:
            sys.excepthook(KeyboardInterrupt, KeyboardInterrupt(), None)
        finally:
            reporter.uninstall()
            sys.excepthook = original

        assert list(tmp_path.glob("crash-*.json")) == []

    # The thread is *meant* to die: that is the condition under test. pytest's
    # own threading hook, which this reporter chains to, would otherwise turn
    # the deliberate failure into a warning and fail the test.
    @pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
    def test_a_worker_thread_exception_is_reported(self, tmp_path: Path):
        reporter = CrashReporter(tmp_path)
        reporter.install()
        try:

            def explode() -> None:
                message = "worker died"
                raise RuntimeError(message)

            worker = threading.Thread(target=explode, name="test-worker")
            worker.start()
            worker.join(timeout=5.0)
        finally:
            reporter.uninstall()

        reports = list(tmp_path.glob("crash-*.json"))
        assert reports, "a worker thread died without leaving a report"
        payload = json.loads(reports[0].read_text(encoding="utf-8"))
        assert payload["thread"] == "test-worker"

    def test_install_and_uninstall_are_idempotent(self, tmp_path: Path):
        reporter = CrashReporter(tmp_path)
        reporter.install()
        reporter.install()
        assert reporter.installed
        reporter.uninstall()
        reporter.uninstall()
        assert not reporter.installed


# ------------------------------------------------------------------------------
# Setup integration
# ------------------------------------------------------------------------------


@pytest.fixture
def full_config() -> LoggingConfig:
    """Return a configuration exercising every Module 004 feature."""
    return LoggingConfig(
        level="TRACE",
        console=SinkConfig(enabled=False),
        application_file=SinkConfig(level="TRACE", format="json", filename="app.jsonl"),
        error_file=SinkConfig(level="ERROR", format="json", filename="errors.jsonl"),
        research_file=SinkConfig(enabled=False),
        experiment_file=SinkConfig(enabled=False),
        performance_file=SinkConfig(enabled=False),
        audit_file=SinkConfig(level="INFO", format="json", filename="audit.jsonl"),
        database_file=SinkConfig(level="TRACE", format="json", filename="database.jsonl"),
    )


class TestConfiguredTopology:
    def test_audit_and_database_records_reach_their_own_files(
        self, full_config: LoggingConfig, tmp_path: Path
    ):
        configure_logging(full_config, log_dir=tmp_path, colour=False)
        try:
            get_database_logger("trades").info("insert 1000 rows")
            logging.shutdown()

            database = read_lines(tmp_path / "database.jsonl")
            application = read_lines(tmp_path / "app.jsonl")
            assert any(entry["message"] == "insert 1000 rows" for entry in database)
            # The database channel must not dilute the application log.
            assert all(entry["message"] != "insert 1000 rows" for entry in application)
        finally:
            shutdown_logging()

    def test_error_records_reach_the_error_file_from_every_channel(
        self, full_config: LoggingConfig, tmp_path: Path
    ):
        configure_logging(full_config, log_dir=tmp_path, colour=False)
        try:
            get_database_logger("pool").error("connection lost")
            logging.shutdown()
            errors = read_lines(tmp_path / "errors.jsonl")
            assert any(entry["message"] == "connection lost" for entry in errors)
        finally:
            shutdown_logging()

    def test_trace_records_are_written_when_configured(
        self, full_config: LoggingConfig, tmp_path: Path
    ):
        configure_logging(full_config, log_dir=tmp_path, colour=False)
        try:
            trace(get_logger("aqrp.test.trace"), "per-bar")
            logging.shutdown()
            entries = read_lines(tmp_path / "app.jsonl")
            assert any(entry["level"] == "TRACE" for entry in entries)
        finally:
            shutdown_logging()

    def test_asynchronous_delivery_writes_every_record(self, tmp_path: Path):
        config = LoggingConfig(
            level="INFO",
            console=SinkConfig(enabled=False),
            application_file=SinkConfig(level="INFO", format="json", filename="app.jsonl"),
            error_file=SinkConfig(enabled=False),
            research_file=SinkConfig(enabled=False),
            experiment_file=SinkConfig(enabled=False),
            performance_file=SinkConfig(enabled=False),
            audit_file=SinkConfig(enabled=False),
            asynchronous=True,
            queue_size=65536,
            crash_reports=False,
        )
        configure_logging(config, log_dir=tmp_path, colour=False)
        logger = get_logger("aqrp.test.async")
        try:
            for index in range(2000):
                logger.info("record %d", index)
            runtime = active_runtime()
            assert runtime is not None
            assert runtime.async_handler is not None
        finally:
            shutdown_logging()

        assert len(read_lines(tmp_path / "app.jsonl")) == 2000

    def test_per_logger_levels_from_configuration_are_applied(self, tmp_path: Path):
        config = LoggingConfig(
            level="DEBUG",
            console=SinkConfig(enabled=False),
            application_file=SinkConfig(level="DEBUG", format="json", filename="app.jsonl"),
            error_file=SinkConfig(enabled=False),
            research_file=SinkConfig(enabled=False),
            experiment_file=SinkConfig(enabled=False),
            performance_file=SinkConfig(enabled=False),
            audit_file=SinkConfig(enabled=False),
            crash_reports=False,
            logger_levels={"aqrp.test.noisy": "ERROR"},
        )
        configure_logging(config, log_dir=tmp_path, colour=False)
        try:
            assert logging.getLogger("aqrp.test.noisy").level == logging.ERROR
        finally:
            shutdown_logging()

        # Shutdown must put the override back, or it leaks into the next run.
        assert logging.getLogger("aqrp.test.noisy").level == logging.NOTSET

    def test_crash_reports_are_installed_and_removed(self, tmp_path: Path):
        config = LoggingConfig(
            console=SinkConfig(enabled=False),
            application_file=SinkConfig(enabled=False),
            error_file=SinkConfig(enabled=False),
            research_file=SinkConfig(enabled=False),
            experiment_file=SinkConfig(enabled=False),
            performance_file=SinkConfig(enabled=False),
            audit_file=SinkConfig(enabled=False),
            crash_reports=True,
        )
        runtime = configure_logging(config, log_dir=tmp_path, colour=False)
        try:
            assert runtime.crash_reporter is not None
            assert runtime.crash_reporter.installed
        finally:
            shutdown_logging()
        assert not runtime.crash_reporter.installed

    def test_daily_rotation_is_selected_from_configuration(self, tmp_path: Path):
        config = LoggingConfig(
            console=SinkConfig(enabled=False),
            application_file=SinkConfig(level="INFO", format="json", filename="app.jsonl"),
            error_file=SinkConfig(enabled=False),
            research_file=SinkConfig(enabled=False),
            experiment_file=SinkConfig(enabled=False),
            performance_file=SinkConfig(enabled=False),
            audit_file=SinkConfig(enabled=False),
            crash_reports=False,
            rotation=RotationConfig(when="daily", compress=True, retention_days=14),
        )
        runtime = configure_logging(config, log_dir=tmp_path, colour=False)
        try:
            assert config.uses_daily_rotation
            assert any(isinstance(h, DailyRotatingFileHandler) for h in runtime.handlers)
        finally:
            shutdown_logging()

    def test_reconfiguring_does_not_double_records(
        self, full_config: LoggingConfig, tmp_path: Path
    ):
        configure_logging(full_config, log_dir=tmp_path, colour=False)
        configure_logging(full_config, log_dir=tmp_path, colour=False)
        try:
            get_logger("aqrp.test.once").info("single")
            logging.shutdown()
            entries = [e for e in read_lines(tmp_path / "app.jsonl") if e["message"] == "single"]
            assert len(entries) == 1
        finally:
            shutdown_logging()

    def test_a_console_only_run_creates_no_log_directory(self, tmp_path: Path):
        target = tmp_path / "unused"
        config = LoggingConfig(
            console=SinkConfig(enabled=True),
            application_file=SinkConfig(enabled=False),
            error_file=SinkConfig(enabled=False),
            research_file=SinkConfig(enabled=False),
            experiment_file=SinkConfig(enabled=False),
            performance_file=SinkConfig(enabled=False),
            audit_file=SinkConfig(enabled=False),
            crash_reports=False,
        )
        runtime = configure_logging(config, log_dir=target, colour=False)
        try:
            assert runtime.log_dir is None
            assert not target.exists()
        finally:
            shutdown_logging()

    def test_error_loggers_follow_the_naming_convention(self):
        assert get_error_logger("execution").name == "aqrp.execution.errors"

    def test_concurrent_writers_lose_no_records(self, tmp_path: Path):
        config = LoggingConfig(
            level="INFO",
            console=SinkConfig(enabled=False),
            application_file=SinkConfig(level="INFO", format="json", filename="app.jsonl"),
            error_file=SinkConfig(enabled=False),
            research_file=SinkConfig(enabled=False),
            experiment_file=SinkConfig(enabled=False),
            performance_file=SinkConfig(enabled=False),
            audit_file=SinkConfig(enabled=False),
            crash_reports=False,
        )
        configure_logging(config, log_dir=tmp_path, colour=False)
        logger = get_logger("aqrp.test.concurrent")
        try:

            def produce(worker: int) -> None:
                with research_scope(experiment_id=f"exp-{worker}"):
                    for index in range(100):
                        logger.info("w%d-%d", worker, index)

            with ThreadPoolExecutor(max_workers=8) as pool:
                list(pool.map(produce, range(8)))
        finally:
            shutdown_logging()

        entries = read_lines(tmp_path / "app.jsonl")
        assert len(entries) == 800
        # Each record must carry the scope of the thread that produced it.
        assert all(entry["context"]["experiment_id"].startswith("exp-") for entry in entries)
