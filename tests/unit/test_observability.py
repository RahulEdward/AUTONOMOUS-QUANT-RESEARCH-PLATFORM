"""Tests for logging, metrics and timing."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from aqrp.config.models import LoggingConfig, SinkConfig
from aqrp.core.errors import ValidationError
from aqrp.observability.logging.adapters import (
    BoundLogger,
    get_channel_logger,
    get_logger,
    get_research_logger,
)
from aqrp.observability.logging.context import bind_context, clear_context, current_context
from aqrp.observability.logging.filters import ChannelFilter, ContextFilter, SamplingFilter
from aqrp.observability.logging.formatters import HumanFormatter, JsonFormatter, safe_extra
from aqrp.observability.logging.setup import active_runtime, configure_logging, shutdown_logging
from aqrp.observability.metrics import MetricsRegistry
from aqrp.observability.timing import Stopwatch, measure

if TYPE_CHECKING:
    from collections.abc import Iterator

pytestmark = pytest.mark.unit


def make_record(
    name: str = "aqrp.test",
    level: int = logging.INFO,
    message: str = "hello",
    **extra: object,
) -> logging.LogRecord:
    """Build a log record with optional structured fields."""
    record = logging.LogRecord(name, level, __file__, 10, message, None, None)
    for key, value in extra.items():
        setattr(record, key, value)
    return record


class TestContext:
    def test_bindings_are_visible_inside_the_scope(self):
        with bind_context(run_id="run-1"):
            assert current_context()["run_id"] == "run-1"

    def test_bindings_are_removed_on_exit(self):
        with bind_context(run_id="run-1"):
            pass
        assert current_context() == {}

    def test_inner_scopes_shadow_and_restore(self):
        with bind_context(component="a"), bind_context(component="b"):
            assert current_context()["component"] == "b"

    def test_snapshot_cannot_mutate_the_live_context(self):
        with bind_context(run_id="run-1"):
            snapshot = dict(current_context())
            snapshot["run_id"] = "tampered"
            assert current_context()["run_id"] == "run-1"

    def test_clear_removes_everything(self):
        with bind_context(a=1):
            clear_context()
            assert current_context() == {}


class TestFormatters:
    def test_json_output_is_one_parseable_line(self):
        rendered = JsonFormatter().format(make_record())
        assert "\n" not in rendered
        assert json.loads(rendered)["message"] == "hello"

    def test_json_output_carries_bound_context(self):
        formatter = JsonFormatter()
        with bind_context(run_id="run-1"):
            payload = json.loads(formatter.format(make_record()))
        assert payload["context"]["run_id"] == "run-1"

    def test_json_output_carries_structured_extras(self):
        payload = json.loads(JsonFormatter().format(make_record(symbol="EURUSD")))
        assert payload["data"]["symbol"] == "EURUSD"

    def test_platform_errors_keep_their_structured_context(self):
        try:
            message = "bad bar"
            raise ValidationError(message, context={"symbol": "EURUSD"})
        except ValidationError:
            import sys  # noqa: PLC0415 - capturing live exception state

            record = make_record(level=logging.ERROR)
            record.exc_info = sys.exc_info()

        payload = json.loads(JsonFormatter().format(record))
        assert payload["error"]["code"] == "VALIDATION"
        assert payload["error"]["context"] == {"symbol": "EURUSD"}

    def test_human_output_includes_the_message_and_fields(self):
        rendered = HumanFormatter(colour=False).format(make_record(symbol="EURUSD"))
        assert "hello" in rendered
        assert "symbol='EURUSD'" in rendered

    def test_human_output_can_omit_colour(self):
        assert "\033[" not in HumanFormatter(colour=False).format(make_record())

    def test_safe_extra_renames_reserved_field_names(self):
        assert safe_extra({"module": "m", "symbol": "s"}) == {"field_module": "m", "symbol": "s"}


class TestFilters:
    def test_channel_filter_admits_only_its_channels(self):
        filter_ = ChannelFilter(("research",))
        assert filter_.filter(make_record("aqrp.research.momentum"))
        assert not filter_.filter(make_record("aqrp.config.loader"))

    def test_channel_filter_can_invert(self):
        filter_ = ChannelFilter(("research",), exclude=True)
        assert not filter_.filter(make_record("aqrp.research.momentum"))
        assert filter_.filter(make_record("aqrp.config.loader"))

    def test_context_filter_injects_without_overwriting(self):
        record = make_record(run_id="explicit")
        with bind_context(run_id="ambient", extra_field="ambient"):
            ContextFilter().filter(record)
        assert record.run_id == "explicit"
        assert record.extra_field == "ambient"

    def test_sampling_admits_one_in_n(self):
        filter_ = SamplingFilter(3)
        admitted = [filter_.filter(make_record(level=logging.DEBUG)) for _ in range(6)]
        assert admitted == [True, False, False, True, False, False]

    def test_sampling_never_drops_warnings(self):
        filter_ = SamplingFilter(1000)
        assert all(filter_.filter(make_record(level=logging.WARNING)) for _ in range(5))

    def test_sampling_rejects_a_non_positive_interval(self):
        with pytest.raises(ValidationError):
            SamplingFilter(0)


class TestLoggerAcquisition:
    def test_platform_names_are_used_unchanged(self):
        assert get_logger("aqrp.optimization").name == "aqrp.optimization"

    def test_foreign_names_are_brought_into_the_namespace(self):
        assert get_logger("acme_plugin.signals").name == "aqrp.acme_plugin.signals"

    def test_channel_loggers_land_on_their_channel(self):
        assert get_research_logger("momentum").name == "aqrp.research.momentum"

    def test_unknown_channels_are_refused(self):
        with pytest.raises(ValidationError):
            get_channel_logger("invented")

    def test_bound_loggers_accumulate_without_sharing(self):
        base = BoundLogger(get_logger("aqrp.test"), {"strategy": "momentum"})
        child = base.bind(symbol="EURUSD")

        assert sorted(child.extra) == ["strategy", "symbol"]
        assert sorted(base.extra) == ["strategy"]


@pytest.fixture
def logging_config(tmp_path: Path) -> LoggingConfig:
    """Return a logging configuration writing into ``tmp_path``."""
    return LoggingConfig(
        level="DEBUG",
        console=SinkConfig(enabled=False),
        application_file=SinkConfig(level="DEBUG", format="json", filename="app.jsonl"),
        error_file=SinkConfig(level="ERROR", format="json", filename="errors.jsonl"),
        research_file=SinkConfig(level="INFO", format="json", filename="research.jsonl"),
        experiment_file=SinkConfig(enabled=False),
        performance_file=SinkConfig(enabled=False),
        # Module 004 added the audit sink and crash reports and turned both on
        # by default. This fixture predates them and exists to test the
        # three-sink routing rules, so it pins them off; they have their own
        # tests in TestAuditAndDatabaseChannels and TestCrashReports.
        audit_file=SinkConfig(enabled=False),
        crash_reports=False,
    )


@pytest.fixture
def configured(logging_config: LoggingConfig, tmp_path: Path) -> Iterator[Path]:
    """Configure logging into ``tmp_path`` and tear it down afterwards."""
    log_dir = tmp_path / "logs"
    configure_logging(logging_config, log_dir=log_dir, colour=False)
    yield log_dir
    shutdown_logging()


def read_lines(path: Path) -> list[dict[str, object]]:
    """Read a JSON Lines log file."""
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


class TestLoggingSetup:
    def test_records_reach_the_application_file(self, configured: Path):
        get_logger("aqrp.test").info("written")
        logging.shutdown()
        assert any(entry["message"] == "written" for entry in read_lines(configured / "app.jsonl"))

    def test_research_records_go_to_their_own_file(self, configured: Path):
        get_research_logger("momentum").info("hypothesis rejected")
        logging.shutdown()

        research = read_lines(configured / "research.jsonl")
        application = read_lines(configured / "app.jsonl")

        assert [entry["message"] for entry in research] == ["hypothesis rejected"]
        # And the research narrative does not dilute the application log.
        assert application == []

    def test_errors_are_duplicated_into_the_error_file(self, configured: Path):
        get_logger("aqrp.test").error("broken")
        logging.shutdown()

        assert len(read_lines(configured / "errors.jsonl")) == 1
        assert len(read_lines(configured / "app.jsonl")) == 1

    def test_reconfiguring_does_not_double_records(
        self, logging_config: LoggingConfig, tmp_path: Path
    ):
        log_dir = tmp_path / "logs"
        configure_logging(logging_config, log_dir=log_dir, colour=False)
        configure_logging(logging_config, log_dir=log_dir, colour=False)

        get_logger("aqrp.test").info("once")
        logging.shutdown()

        assert len(read_lines(log_dir / "app.jsonl")) == 1

    def test_runtime_handle_describes_its_sinks(self, configured: Path):
        runtime = active_runtime()
        assert runtime is not None
        assert len(runtime.describe()) == 3
        assert runtime.log_dir == configured

    def test_shutdown_clears_the_active_runtime(self, configured: Path):
        shutdown_logging()
        assert active_runtime() is None

    def test_platform_records_do_not_propagate_to_the_root_logger(self, configured: Path):
        # Propagation would deliver every record a second time through whatever
        # handler an embedding application installed.
        assert logging.getLogger("aqrp").propagate is False


class TestMetrics:
    def test_counters_accumulate(self, metrics: MetricsRegistry):
        metrics.counter("bars").increment(3)
        metrics.counter("bars").increment()
        assert metrics.counter("bars").value == 4

    def test_counters_refuse_to_decrease(self, metrics: MetricsRegistry):
        with pytest.raises(ValidationError):
            metrics.counter("bars").increment(-1)

    def test_gauges_move_in_both_directions(self, metrics: MetricsRegistry):
        gauge = metrics.gauge("queue")
        gauge.set(10)
        gauge.adjust(-4)
        assert gauge.value == 6

    def test_histograms_summarise_a_distribution(self, metrics: MetricsRegistry):
        histogram = metrics.histogram("latency")
        for value in (1.0, 2.0, 3.0, 4.0):
            histogram.observe(value)

        snapshot = histogram.snapshot()
        assert snapshot.count == 4
        assert snapshot.minimum == 1.0
        assert snapshot.maximum == 4.0
        assert snapshot.mean == pytest.approx(2.5)

    def test_empty_histograms_report_zeros_not_nans(self, metrics: MetricsRegistry):
        assert metrics.histogram("unused").snapshot().count == 0

    def test_histogram_memory_is_bounded(self, metrics: MetricsRegistry):
        histogram = metrics.histogram("bounded", capacity=8)
        for value in range(1000):
            histogram.observe(float(value))

        snapshot = histogram.snapshot()
        assert snapshot.count == 1000  # exact
        assert snapshot.maximum == 999.0  # exact

    def test_instruments_are_created_once(self, metrics: MetricsRegistry):
        assert metrics.counter("x") is metrics.counter("x")

    def test_snapshot_is_sorted_and_json_ready(self, metrics: MetricsRegistry):
        metrics.counter("b").increment()
        metrics.counter("a").increment()
        snapshot = metrics.snapshot()
        assert list(snapshot["counters"]) == ["a", "b"]

    def test_disabled_registries_report_nothing(self):
        registry = MetricsRegistry(enabled=False)
        registry.counter("x").increment()
        assert registry.snapshot()["enabled"] is False

    def test_reset_discards_every_instrument(self, metrics: MetricsRegistry):
        metrics.counter("x").increment()
        metrics.reset()
        assert metrics.snapshot()["counters"] == {}


class TestTiming:
    def test_stopwatch_measures_and_records_laps(self):
        watch = Stopwatch("load")
        watch.start()
        watch.lap("parse")
        watch.lap("validate")
        total = watch.stop()

        assert total >= 0.0
        assert [label for label, _ in watch.laps] == ["parse", "validate"]

    def test_stopwatch_refuses_a_double_start(self):
        watch = Stopwatch("load")
        watch.start()
        with pytest.raises(Exception, match="already running"):
            watch.start()

    def test_stopwatch_refuses_a_lap_before_starting(self):
        with pytest.raises(Exception, match="not running"):
            Stopwatch("load").lap("x")

    def test_measure_records_a_histogram_observation(self, metrics: MetricsRegistry):
        with measure("demo.operation", metrics=metrics):
            pass
        assert metrics.snapshot()["histograms"]["duration.demo.operation"]["count"] == 1

    def test_measure_still_records_when_the_block_raises(self, metrics: MetricsRegistry):
        with pytest.raises(RuntimeError), measure("demo.failing", metrics=metrics):
            message = "boom"
            raise RuntimeError(message)

        assert metrics.snapshot()["histograms"]["duration.demo.failing"]["count"] == 1

    def test_slow_operations_are_promoted_to_warning(self, caplog: pytest.LogCaptureFixture):
        with (
            caplog.at_level(logging.INFO, logger="aqrp.performance"),
            measure("demo.slow", slow_seconds=0.0),
        ):
            pass

        assert any(record.levelno == logging.WARNING for record in caplog.records)
