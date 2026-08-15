"""Performance baselines for the foundation.

These are excluded from the default run (``-m "not performance"``) and are run
by ``make bench`` and by the scheduled CI job.

Two kinds of check live here, and the distinction matters:

* **Benchmarks** record a number so that a regression can be seen against the
  stored baseline. They never assert on wall-clock time, because a shared CI
  runner's timing is not a signal.
* **Budget assertions** assert on *algorithmic* cost - how many bars can be
  validated, how a container resolution scales - which is stable enough across
  machines to be worth failing on.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from aqrp.config.models import PlatformConfig
from aqrp.core.container import Container, Lifetime
from aqrp.core.determinism import derive_seed
from aqrp.domain.enums import AssetClass
from aqrp.domain.instrument import Instrument
from aqrp.domain.market_data import Bar, BarSeries
from aqrp.domain.timeframe import Timeframe
from aqrp.observability.logging.formatters import JsonFormatter
from aqrp.utils.hashing import hash_value

pytestmark = pytest.mark.performance

START = datetime(2026, 8, 3, tzinfo=UTC)
SERIES_LENGTH = 10_000


@pytest.fixture(scope="module")
def instrument() -> Instrument:
    """Return an instrument for the benchmark series."""
    return Instrument("EURUSD", AssetClass.FX, tick_size=0.00001, contract_size=100_000)


@pytest.fixture(scope="module")
def bars() -> list[Bar]:
    """Build a realistic-length bar series once for the module."""
    return [
        Bar(
            timestamp=START + timedelta(minutes=index),
            open=1.0850,
            high=1.0875,
            low=1.0840,
            close=1.0860,
            volume=1000.0,
        )
        for index in range(SERIES_LENGTH)
    ]


class TestDomainThroughput:
    def test_bar_construction(self, benchmark):
        benchmark(
            Bar,
            timestamp=START,
            open=1.0850,
            high=1.0875,
            low=1.0840,
            close=1.0860,
            volume=1000.0,
        )

    def test_series_validation(self, benchmark, instrument: Instrument, bars: list[Bar]):
        timeframe = Timeframe.parse("1m")
        benchmark(BarSeries, instrument, timeframe, bars)

    def test_series_validation_stays_linear(self, instrument: Instrument, bars: list[Bar]):
        # Ordering validation must be O(n). A quadratic check would make
        # ingestion of a multi-year minute series impossible, and the failure
        # would only appear at production data sizes.
        import time  # noqa: PLC0415 - measurement is the point of this test

        timeframe = Timeframe.parse("1m")

        def elapsed(count: int) -> float:
            subset = bars[:count]
            started = time.perf_counter()
            BarSeries(instrument, timeframe, subset)
            return time.perf_counter() - started

        small = elapsed(SERIES_LENGTH // 10)
        large = elapsed(SERIES_LENGTH)

        # Allow generous headroom for measurement noise; a quadratic
        # implementation would be ~100x, not ~10x.
        assert large < max(small * 40, 0.5)

    def test_price_quantisation(self, benchmark, instrument: Instrument):
        benchmark(instrument.round_to_tick, 1.234567)

    def test_timeframe_parsing(self, benchmark):
        benchmark(Timeframe.parse, "M15")


class TestKernelThroughput:
    def test_container_resolution(self, benchmark):
        container = Container()
        container.register_instance(str, "service")
        benchmark(container.resolve, str)

    def test_transient_construction(self, benchmark):
        container = Container()
        container.register_factory(list, lambda _: [], lifetime=Lifetime.TRANSIENT)
        benchmark(container.resolve, list)

    def test_seed_derivation(self, benchmark):
        benchmark(derive_seed, 20260803, "walk_forward", "fold-3")


class TestObservabilityOverhead:
    def test_json_formatting(self, benchmark):
        import logging  # noqa: PLC0415 - building a record is the workload

        formatter = JsonFormatter()
        record = logging.LogRecord("aqrp.test", logging.INFO, __file__, 1, "message", None, None)
        record.symbol = "EURUSD"
        benchmark(formatter.format, record)


class TestConfigurationCost:
    def test_fingerprinting_the_configuration(self, benchmark):
        config = PlatformConfig()
        payload = config.fingerprint_source()
        benchmark(hash_value, payload)

    def test_model_construction(self, benchmark):
        benchmark(PlatformConfig)
