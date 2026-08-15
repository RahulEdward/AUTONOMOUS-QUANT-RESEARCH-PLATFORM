"""Independent references for the indicator catalogue.

The completion criterion for Module 012 is that every convention matches a
reference, and a reference is only a reference if it was written *without* the
implementation. So there are two, and neither shares a line of code with
``aqrp.indicators``:

**Explicit loops, written from the published formula.** Everything in
:class:`Naive` is ``O(n·w)`` Python, transcribed from the definition rather than
from the platform. Where the platform reads a Module 011 kernel, the loop
computes the sum itself; where the platform expresses a seeding convention, the
loop writes the recurrence out. If the two agree to 1e-9 over a random series
then either both are right or both are wrong in exactly the same way, and they
were written from different things.

**An analytic fixture.** ``tests/fixtures/indicator_reference.json`` holds a
forty-bar series whose every indicator value is closed-form - the close is the
integers 1 to 40, the high one above and the low one below - together with the
value each convention takes at the last bar and the derivation in one sentence.
A simple average of five consecutive integers is the middle one; a Wilder
average of a constant true range is that constant; a MACD line on a unit ramp is
constant at 7. Those are statements about the *conventions*, checkable by a
reader with a pencil, and they are what makes this a reference rather than a
recording of what the platform happened to produce.

The two catch different things. The loops catch an error in the general case;
the fixture catches an error that a second implementation would make too - a
misread formula, a wrong constant, an off-by-one in a seeding rule.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from aqrp.domain.chunks import BarChunk
from aqrp.features import FeatureContext
from aqrp.features.kernels import ewm_mean
from aqrp.indicators import INDICATORS

pytestmark = pytest.mark.unit

#: How closely a vectorised computation must match a hand-written loop. Well
#: inside float64's own error over these window lengths, and loose enough that
#: the two summation orders are allowed to differ in the last bits.
TOLERANCE = 1e-9

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "indicator_reference.json"


def load_fixture() -> dict[str, Any]:
    """Read the analytic reference fixture."""
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def fixture_context() -> FeatureContext:
    """Build a context over the fixture's forty-bar closed-form series."""
    series = load_fixture()["series"]
    return FeatureContext(
        chunk=BarChunk.from_arrays(
            np.array(series["timestamps"], dtype="datetime64[ns]"),
            series["open"],
            series["high"],
            series["low"],
            series["close"],
            series["volume"],
        )
    )


def random_context(count: int = 400, seed: int = 11) -> FeatureContext:
    """Build a context over a pseudo-random hourly series."""
    stamps = np.arange(
        np.datetime64("2026-02-02T00:00", "ns"),
        np.datetime64("2026-02-02T00:00", "ns") + np.timedelta64(count, "h"),
        np.timedelta64(1, "h"),
    )
    generator = np.random.default_rng(seed)
    close = 100.0 + np.cumsum(generator.normal(0.0, 0.35, count))
    spread = np.abs(generator.normal(0.0, 0.25, count)) + 0.05
    return FeatureContext(
        chunk=BarChunk.from_arrays(
            stamps,
            close,
            close + spread,
            close - spread,
            close,
            generator.integers(50, 5_000, count).astype(float),
        )
    )


def computed(context: FeatureContext, indicator: str, output: str = "", **parameters: Any):
    """Compute one indicator output through the platform."""
    bound = INDICATORS.bind(indicator, **parameters)
    suffix = (
        bound.definition.outputs[0].suffix
        if not output
        else (bound.definition.output(output).suffix)
    )
    return bound.compute(context)[suffix]


def agree(computed_values, reference_values, label: str) -> None:
    """Assert two series agree wherever the reference is defined."""
    reference = np.asarray(reference_values, dtype=float)
    defined = np.isfinite(reference)
    assert defined.any(), f"{label}: the reference produced nothing to compare against"
    assert np.allclose(
        np.asarray(computed_values, dtype=float)[defined], reference[defined], atol=TOLERANCE
    ), label


class Naive:
    """Reference implementations, written as loops from the published formulas.

    Nothing here imports ``aqrp``. Every window is summed explicitly, every
    recurrence is written out, and the cost is quadratic - all three deliberate,
    because the point is to be a second opinion rather than a second
    implementation of the first one's shortcuts.
    """

    @staticmethod
    def sma(values, period):
        out = [math.nan] * len(values)
        for index in range(period - 1, len(values)):
            window = values[index - period + 1 : index + 1]
            out[index] = sum(window) / period
        return out

    @staticmethod
    def recursive(values, period, alpha):
        """A simple-mean-seeded recurrence: the shape every published average has."""
        out = [math.nan] * len(values)
        first = next(
            (
                index
                for index in range(period - 1, len(values))
                if all(math.isfinite(value) for value in values[index - period + 1 : index + 1])
            ),
            None,
        )
        if first is None:
            return out
        out[first] = sum(values[first - period + 1 : first + 1]) / period
        for index in range(first + 1, len(values)):
            out[index] = alpha * values[index] + (1.0 - alpha) * out[index - 1]
        return out

    @classmethod
    def ema(cls, values, period):
        return cls.recursive(values, period, 2.0 / (period + 1.0))

    @classmethod
    def wilder(cls, values, period):
        return cls.recursive(values, period, 1.0 / period)

    @staticmethod
    def wma(values, period):
        out = [math.nan] * len(values)
        divisor = period * (period + 1) / 2
        for index in range(period - 1, len(values)):
            total = 0.0
            for offset in range(period):
                total += (offset + 1) * values[index - period + 1 + offset]
            out[index] = total / divisor
        return out

    @staticmethod
    def true_range(high, low, close):
        out = [math.nan]
        for index in range(1, len(close)):
            previous = close[index - 1]
            out.append(
                max(
                    high[index] - low[index],
                    abs(high[index] - previous),
                    abs(low[index] - previous),
                )
            )
        return out

    @classmethod
    def rsi(cls, close, period):
        gains = [math.nan]
        losses = [math.nan]
        for index in range(1, len(close)):
            change = close[index] - close[index - 1]
            gains.append(max(change, 0.0))
            losses.append(max(-change, 0.0))
        up = cls.wilder(gains, period)
        down = cls.wilder(losses, period)
        out = []
        for rise, fall in zip(up, down, strict=True):
            total = rise + fall
            out.append(100.0 * rise / total if total > 1e-12 else math.nan)
        return out

    @classmethod
    def macd(cls, close, fast, slow, signal):
        quick = cls.ema(close, fast)
        steady = cls.ema(close, slow)
        line = [a - b for a, b in zip(quick, steady, strict=True)]
        return (line, cls.ema(line, signal))

    @staticmethod
    def bollinger(close, period, multiplier):
        middle = Naive.sma(close, period)
        upper = [math.nan] * len(close)
        lower = [math.nan] * len(close)
        for index in range(period - 1, len(close)):
            window = close[index - period + 1 : index + 1]
            mean = middle[index]
            variance = sum((value - mean) ** 2 for value in window) / period
            spread = multiplier * math.sqrt(variance)
            upper[index] = mean + spread
            lower[index] = mean - spread
        return (middle, upper, lower)

    @staticmethod
    def stochastic_k(high, low, close, period):
        out = [math.nan] * len(close)
        for index in range(period - 1, len(close)):
            highest = max(high[index - period + 1 : index + 1])
            lowest = min(low[index - period + 1 : index + 1])
            span = highest - lowest
            out[index] = 100.0 * (close[index] - lowest) / span if span > 1e-12 else math.nan
        return out

    @staticmethod
    def williams_r(high, low, close, period):
        out = [math.nan] * len(close)
        for index in range(period - 1, len(close)):
            highest = max(high[index - period + 1 : index + 1])
            lowest = min(low[index - period + 1 : index + 1])
            span = highest - lowest
            out[index] = -100.0 * (highest - close[index]) / span if span > 1e-12 else math.nan
        return out

    @staticmethod
    def cci(typical, period):
        out = [math.nan] * len(typical)
        for index in range(period - 1, len(typical)):
            window = typical[index - period + 1 : index + 1]
            mean = sum(window) / period
            deviation = sum(abs(value - mean) for value in window) / period
            out[index] = (
                (typical[index] - mean) / (0.015 * deviation) if deviation > 1e-12 else math.nan
            )
        return out

    @classmethod
    def adx(cls, high, low, close, period):
        plus_dm = [math.nan]
        minus_dm = [math.nan]
        for index in range(1, len(close)):
            up = high[index] - high[index - 1]
            down = low[index - 1] - low[index]
            plus_dm.append(up if up > down and up > 0 else 0.0)
            minus_dm.append(down if down > up and down > 0 else 0.0)
        ranges = cls.wilder(cls.true_range(high, low, close), period)
        plus = cls.wilder(plus_dm, period)
        minus = cls.wilder(minus_dm, period)
        plus_di, minus_di, index_values = [], [], []
        for rise, fall, span in zip(plus, minus, ranges, strict=True):
            up = 100.0 * rise / span if span and span > 1e-12 else math.nan
            down = 100.0 * fall / span if span and span > 1e-12 else math.nan
            plus_di.append(up)
            minus_di.append(down)
            total = up + down
            index_values.append(100.0 * abs(up - down) / total if total > 1e-12 else math.nan)
        return (cls.wilder(index_values, period), plus_di, minus_di)

    @staticmethod
    def aroon(high, low, period):
        window = period + 1
        up = [math.nan] * len(high)
        down = [math.nan] * len(high)
        for index in range(window - 1, len(high)):
            highs = high[index - window + 1 : index + 1]
            lows = low[index - window + 1 : index + 1]
            since_high = (
                window
                - 1
                - max(position for position, value in enumerate(highs) if value == max(highs))
            )
            since_low = (
                window
                - 1
                - max(position for position, value in enumerate(lows) if value == min(lows))
            )
            up[index] = 100.0 * (period - since_high) / period
            down[index] = 100.0 * (period - since_low) / period
        return (up, down)

    @staticmethod
    def obv(close, volume):
        out = [volume[0]]
        for index in range(1, len(close)):
            change = close[index] - close[index - 1]
            step = volume[index] if change > 0 else (-volume[index] if change < 0 else 0.0)
            out.append(out[-1] + step)
        return out

    @staticmethod
    def accumulation_distribution(high, low, close, volume):
        out = []
        running = 0.0
        for index in range(len(close)):
            span = high[index] - low[index]
            if span > 1e-12:
                multiplier = ((close[index] - low[index]) - (high[index] - close[index])) / span
                running += multiplier * volume[index]
            out.append(running)
        return out

    @staticmethod
    def money_flow_index(typical, volume, period):
        out = [math.nan] * len(typical)
        for index in range(period, len(typical)):
            inflow = 0.0
            outflow = 0.0
            for offset in range(index - period + 1, index + 1):
                change = typical[offset] - typical[offset - 1]
                if change > 0:
                    inflow += typical[offset] * volume[offset]
                elif change < 0:
                    outflow += typical[offset] * volume[offset]
            total = inflow + outflow
            out[index] = 100.0 * inflow / total if total > 1e-12 else math.nan
        return out

    @staticmethod
    def ultimate(high, low, close, fast, middle, slow):
        buying = [math.nan]
        ranges = [math.nan]
        for index in range(1, len(close)):
            previous = close[index - 1]
            buying.append(close[index] - min(low[index], previous))
            ranges.append(max(high[index], previous) - min(low[index], previous))
        out = [math.nan] * len(close)
        for index in range(slow, len(close)):
            averages = []
            for length in (fast, middle, slow):
                pressure = sum(buying[index - length + 1 : index + 1])
                span = sum(ranges[index - length + 1 : index + 1])
                averages.append(pressure / span if span > 1e-12 else math.nan)
            out[index] = 100.0 * (4 * averages[0] + 2 * averages[1] + averages[2]) / 7.0
        return out

    @staticmethod
    def linear_regression_slope(values, period):
        out = [math.nan] * len(values)
        index_mean = (period - 1) / 2.0
        denominator = sum((position - index_mean) ** 2 for position in range(period))
        for index in range(period - 1, len(values)):
            window = values[index - period + 1 : index + 1]
            mean = sum(window) / period
            numerator = sum(
                (position - index_mean) * (value - mean) for position, value in enumerate(window)
            )
            out[index] = numerator / denominator
        return out

    @staticmethod
    def historical_volatility(close, period, periods_per_year):
        changes = [math.nan, *(math.log(close[i] / close[i - 1]) for i in range(1, len(close)))]
        out = [math.nan] * len(close)
        for index in range(period, len(close)):
            window = changes[index - period + 1 : index + 1]
            mean = sum(window) / period
            variance = sum((value - mean) ** 2 for value in window) / (period - 1)
            out[index] = math.sqrt(variance) * math.sqrt(periods_per_year)
        return out


class TestAnalyticFixture:
    """A series whose every indicator value can be worked out with a pencil."""

    def test_the_fixture_covers_every_shipped_indicator(self):
        # A reference that quietly stopped covering an indicator would leave the
        # completion criterion satisfied by an empty check.
        covered = {entry["indicator"] for entry in load_fixture()["expectations"]}
        assert covered == set(INDICATORS.list())

    @pytest.mark.parametrize(
        "expectation",
        load_fixture()["expectations"],
        ids=lambda entry: f"{entry['indicator']}.{entry['output']}",
    )
    def test_the_platform_matches_the_derived_value(self, expectation):
        context = fixture_context()
        values = computed(
            context,
            expectation["indicator"],
            expectation["output"],
            **expectation["parameters"],
        )
        produced = float(values[expectation["index"]])
        if expectation["value"] is None:
            # A null expectation is a derivation that the value is *undefined* -
            # a flat range has no position within it - and it is as much a
            # statement about the convention as a number is.
            assert math.isnan(produced), expectation["derivation"]
            return
        assert produced == pytest.approx(expectation["value"], abs=TOLERANCE), expectation[
            "derivation"
        ]

    def test_every_expectation_states_how_it_was_derived(self):
        # An expectation without a derivation is a number somebody pasted in.
        for entry in load_fixture()["expectations"]:
            assert len(entry["derivation"].split()) >= 5


class TestNaiveReferences:
    """Every convention against an explicit loop over a random series."""

    def test_the_moving_averages_match(self):
        context = random_context()
        close = context.chunk.close.tolist()
        agree(computed(context, "sma", period=20), Naive.sma(close, 20), "sma")
        agree(computed(context, "ema", period=20), Naive.ema(close, 20), "ema")
        agree(computed(context, "wma", period=20), Naive.wma(close, 20), "wma")

    def test_the_lag_reduced_averages_match(self):
        context = random_context()
        close = context.chunk.close.tolist()
        first = Naive.ema(close, 12)
        second = Naive.ema(first, 12)
        third = Naive.ema(second, 12)
        agree(
            computed(context, "dema", period=12),
            [2 * a - b for a, b in zip(first, second, strict=True)],
            "dema",
        )
        agree(
            computed(context, "tema", period=12),
            [3 * a - 3 * b + c for a, b, c in zip(first, second, third, strict=True)],
            "tema",
        )

    def test_the_hull_average_matches(self):
        context = random_context()
        close = context.chunk.close.tolist()
        half = Naive.wma(close, 10)
        whole = Naive.wma(close, 20)
        raw = [2 * a - b for a, b in zip(half, whole, strict=True)]
        agree(computed(context, "hma", period=20), Naive.wma(raw, 4), "hma")

    def test_macd_matches(self):
        context = random_context()
        line, signal = Naive.macd(context.chunk.close.tolist(), 12, 26, 9)
        agree(computed(context, "macd", "macd"), line, "macd line")
        agree(computed(context, "macd", "signal"), signal, "macd signal")
        agree(
            computed(context, "macd", "histogram"),
            [a - b for a, b in zip(line, signal, strict=True)],
            "macd histogram",
        )

    def test_the_relative_strength_index_matches(self):
        context = random_context()
        agree(
            computed(context, "rsi", period=14),
            Naive.rsi(context.chunk.close.tolist(), 14),
            "rsi",
        )

    def test_the_true_range_and_its_average_match(self):
        context = random_context()
        chunk = context.chunk
        ranges = Naive.true_range(chunk.high.tolist(), chunk.low.tolist(), chunk.close.tolist())
        agree(computed(context, "true_range"), ranges, "true range")
        agree(computed(context, "atr", period=14), Naive.wilder(ranges, 14), "atr")

    def test_the_directional_index_matches(self):
        context = random_context()
        chunk = context.chunk
        index, plus, minus = Naive.adx(
            chunk.high.tolist(), chunk.low.tolist(), chunk.close.tolist(), 14
        )
        agree(computed(context, "adx", "adx"), index, "adx")
        agree(computed(context, "adx", "plus_di"), plus, "plus_di")
        agree(computed(context, "adx", "minus_di"), minus, "minus_di")

    def test_aroon_matches(self):
        context = random_context()
        up, down = Naive.aroon(context.chunk.high.tolist(), context.chunk.low.tolist(), 14)
        agree(computed(context, "aroon", "up"), up, "aroon up")
        agree(computed(context, "aroon", "down"), down, "aroon down")

    def test_the_bollinger_bands_match(self):
        context = random_context()
        middle, upper, lower = Naive.bollinger(context.chunk.close.tolist(), 20, 2.0)
        agree(computed(context, "bollinger_bands", "middle"), middle, "bollinger middle")
        agree(computed(context, "bollinger_bands", "upper"), upper, "bollinger upper")
        agree(computed(context, "bollinger_bands", "lower"), lower, "bollinger lower")

    def test_the_stochastic_and_williams_match(self):
        context = random_context()
        chunk = context.chunk
        raw = Naive.stochastic_k(chunk.high.tolist(), chunk.low.tolist(), chunk.close.tolist(), 14)
        agree(
            computed(context, "stochastic", "percent_k", period=14, smooth_k=3),
            Naive.sma(raw, 3),
            "stochastic %K",
        )
        agree(
            computed(context, "williams_r", period=14),
            Naive.williams_r(chunk.high.tolist(), chunk.low.tolist(), chunk.close.tolist(), 14),
            "williams %R",
        )

    def test_the_commodity_channel_index_matches(self):
        context = random_context()
        typical = context.typical_price().tolist()
        agree(computed(context, "cci", period=20), Naive.cci(typical, 20), "cci")

    def test_the_ultimate_oscillator_matches(self):
        context = random_context()
        chunk = context.chunk
        agree(
            computed(context, "ultimate_oscillator"),
            Naive.ultimate(
                chunk.high.tolist(), chunk.low.tolist(), chunk.close.tolist(), 7, 14, 28
            ),
            "ultimate oscillator",
        )

    def test_the_volume_indicators_match(self):
        context = random_context()
        chunk = context.chunk
        agree(
            computed(context, "obv"),
            Naive.obv(chunk.close.tolist(), chunk.volume.tolist()),
            "obv",
        )
        agree(
            computed(context, "accumulation_distribution"),
            Naive.accumulation_distribution(
                chunk.high.tolist(), chunk.low.tolist(), chunk.close.tolist(), chunk.volume.tolist()
            ),
            "accumulation/distribution",
        )
        agree(
            computed(context, "money_flow_index", period=14),
            Naive.money_flow_index(context.typical_price().tolist(), chunk.volume.tolist(), 14),
            "money flow index",
        )

    def test_the_regression_and_volatility_match(self):
        context = random_context()
        close = context.chunk.close.tolist()
        agree(
            computed(context, "linear_regression_slope", period=20),
            Naive.linear_regression_slope(close, 20),
            "linear regression slope",
        )
        agree(
            computed(context, "historical_volatility", period=20),
            Naive.historical_volatility(close, 20, 252.0),
            "historical volatility",
        )

    def test_the_keltner_and_donchian_channels_match(self):
        context = random_context()
        chunk = context.chunk
        ranges = Naive.true_range(chunk.high.tolist(), chunk.low.tolist(), chunk.close.tolist())
        average_range = Naive.wilder(ranges, 10)
        middle = Naive.ema(chunk.close.tolist(), 20)
        agree(
            computed(context, "keltner_channels", "upper"),
            [a + 2.0 * b for a, b in zip(middle, average_range, strict=True)],
            "keltner upper",
        )
        highs = chunk.high.tolist()
        lows = chunk.low.tolist()
        upper = [math.nan] * 19 + [max(highs[i - 19 : i + 1]) for i in range(19, len(highs))]
        lower = [math.nan] * 19 + [min(lows[i - 19 : i + 1]) for i in range(19, len(lows))]
        agree(computed(context, "donchian_channels", "upper"), upper, "donchian upper")
        agree(computed(context, "donchian_channels", "lower"), lower, "donchian lower")


class TestTheReferencesCanFail:
    """The control: a check that cannot fail is not a check."""

    def test_a_wrong_seeding_rule_is_detected(self):
        # The first-observation seeding Module 011's kernel uses on its own is a
        # legitimate feature and is NOT the published exponential average. If
        # this ever stopped disagreeing, the whole convention layer would be
        # doing nothing.
        context = random_context()
        close = context.chunk.close
        published = computed(context, "ema", period=20)
        unseeded = ewm_mean(close, 20.0)
        assert not np.allclose(published[19:], unseeded[19:], atol=TOLERANCE)

    def test_a_wrong_dispersion_estimator_is_detected(self):
        # A Bollinger band on the sample standard deviation is about 2.5% wider
        # at twenty periods, which is a quarter of a band width.
        context = random_context()
        population = computed(context, "bollinger_bands", "upper", period=20)
        sample = computed(context, "bollinger_bands", "upper", period=20, estimator="sample")
        assert not np.allclose(population[19:], sample[19:], atol=TOLERANCE)
