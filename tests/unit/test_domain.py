"""Tests for the domain model."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from aqrp.core.errors import DataIntegrityError, ValidationError
from aqrp.domain.enums import AssetClass, PriceField, Side
from aqrp.domain.instrument import Instrument, normalise_symbol
from aqrp.domain.market_data import Bar, BarSeries
from aqrp.domain.timeframe import Timeframe, TimeframeUnit

pytestmark = pytest.mark.unit

START = datetime(2026, 8, 3, tzinfo=UTC)


@pytest.fixture
def eurusd() -> Instrument:
    """Return a representative FX instrument."""
    return Instrument(
        symbol="EUR/USD",
        asset_class=AssetClass.FX,
        tick_size=0.00001,
        contract_size=100_000,
        quote_currency="USD",
        base_currency="EUR",
        price_precision=5,
    )


def make_bar(offset_hours: int = 0, **overrides: float) -> Bar:
    """Build a valid bar, overriding individual fields."""
    fields: dict[str, float] = {
        "open": 1.0,
        "high": 1.1,
        "low": 0.9,
        "close": 1.05,
        "volume": 100.0,
    }
    fields.update(overrides)
    return Bar(timestamp=START + timedelta(hours=offset_hours), **fields)


class TestSide:
    def test_sign_encodes_direction_once(self):
        assert Side.BUY.sign == 1
        assert Side.SELL.sign == -1

    def test_opposite_closes_the_position(self):
        assert Side.BUY.opposite is Side.SELL

    def test_values_serialise_as_plain_strings(self):
        assert Side.BUY == "buy"


class TestTimeframe:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("M15", Timeframe(15, TimeframeUnit.MINUTE)),
            ("15m", Timeframe(15, TimeframeUnit.MINUTE)),
            ("15min", Timeframe(15, TimeframeUnit.MINUTE)),
            ("H4", Timeframe(4, TimeframeUnit.HOUR)),
            ("4 hours", Timeframe(4, TimeframeUnit.HOUR)),
            ("D1", Timeframe(1, TimeframeUnit.DAY)),
            ("MN1", Timeframe(1, TimeframeUnit.MONTH)),
        ],
    )
    def test_every_accepted_spelling_parses_to_one_value(self, text: str, expected: Timeframe):
        assert Timeframe.parse(text) == expected

    def test_unrecognised_spellings_are_rejected(self):
        with pytest.raises(ValidationError):
            Timeframe.parse("fortnightly")

    def test_zero_length_bars_are_rejected(self):
        with pytest.raises(ValidationError):
            Timeframe(0, TimeframeUnit.MINUTE)

    def test_ordering_is_by_duration(self):
        assert Timeframe.parse("15m") < Timeframe.parse("1h") < Timeframe.parse("D1")

    def test_canonical_form_is_used_as_a_cache_key(self):
        assert Timeframe.parse("H4").canonical == "4h"
        assert Timeframe.parse("4h").canonical == Timeframe.parse("H4").canonical

    def test_intraday_detection(self):
        assert Timeframe.parse("1h").is_intraday
        assert not Timeframe.parse("D1").is_intraday

    def test_nesting_detection(self):
        assert Timeframe.parse("15m").divides(Timeframe.parse("1h"))
        assert not Timeframe.parse("7m").divides(Timeframe.parse("1h"))

    def test_bars_per_reports_a_fractional_ratio(self):
        assert Timeframe.parse("15m").bars_per(Timeframe.parse("1h")) == 4.0

    def test_timeframes_are_hashable(self):
        assert len({Timeframe.parse("1h"), Timeframe.parse("H1")}) == 1


class TestInstrument:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [("eur/usd", "EURUSD"), ("EUR_USD", "EURUSD"), (" eurusd ", "EURUSD")],
    )
    def test_vendor_spellings_normalise_to_one_symbol(self, raw: str, expected: str):
        assert normalise_symbol(raw) == expected

    def test_unusable_symbols_are_rejected(self):
        with pytest.raises(ValidationError):
            normalise_symbol("../etc")

    def test_symbol_is_normalised_on_construction(self, eurusd: Instrument):
        assert eurusd.symbol == "EURUSD"

    def test_non_positive_tick_size_is_rejected(self):
        with pytest.raises(ValidationError):
            Instrument("EURUSD", AssetClass.FX, tick_size=0.0)

    def test_non_positive_contract_size_is_rejected(self):
        with pytest.raises(ValidationError):
            Instrument("EURUSD", AssetClass.FX, tick_size=0.1, contract_size=0.0)

    def test_prices_are_quantised_to_the_tick_grid(self, eurusd: Instrument):
        assert eurusd.round_to_tick(1.234567) == 1.23457

    def test_quantisation_rounds_half_up_not_to_even(self, eurusd: Instrument):
        # Banker's rounding would bias a long series of quantised prices toward
        # even ticks.
        instrument = Instrument("TEST", AssetClass.EQUITY, tick_size=0.01)
        assert instrument.round_to_tick(1.005) == 1.01
        assert instrument.round_to_tick(1.015) == 1.02

    def test_price_moves_convert_to_money_through_the_contract_size(self, eurusd: Instrument):
        assert eurusd.value_of_move(0.001) == pytest.approx(100.0)

    def test_price_rendering_uses_the_declared_precision(self, eurusd: Instrument):
        assert eurusd.format_price(1.2) == "1.20000"

    def test_instruments_are_hashable_despite_metadata(self, eurusd: Instrument):
        assert len({eurusd, eurusd}) == 1


class TestBar:
    def test_a_valid_bar_is_accepted(self):
        assert make_bar().close == 1.05

    def test_naive_timestamps_are_rejected(self):
        with pytest.raises(ValidationError):
            Bar(
                timestamp=datetime(2026, 8, 3),  # noqa: DTZ001 - deliberately naive
                open=1.0,
                high=1.1,
                low=0.9,
                close=1.0,
            )

    def test_inverted_range_is_rejected(self):
        with pytest.raises(DataIntegrityError):
            make_bar(high=0.5, low=1.5)

    def test_open_outside_the_range_is_rejected(self):
        with pytest.raises(DataIntegrityError):
            make_bar(open=2.0)

    def test_close_outside_the_range_is_rejected(self):
        with pytest.raises(DataIntegrityError):
            make_bar(close=2.0)

    def test_negative_volume_is_rejected(self):
        with pytest.raises(DataIntegrityError):
            make_bar(volume=-1.0)

    def test_derived_prices(self):
        bar = make_bar(open=1.0, high=1.2, low=0.8, close=1.1)
        assert bar.price(PriceField.TYPICAL) == pytest.approx((1.2 + 0.8 + 1.1) / 3)
        assert bar.price(PriceField.MEDIAN) == pytest.approx(1.0)
        assert bar.price(PriceField.WEIGHTED) == pytest.approx((1.2 + 0.8 + 2.2) / 4)

    def test_direction_and_geometry(self):
        bar = make_bar(open=1.0, close=1.05, high=1.1, low=0.9)
        assert bar.is_bullish
        assert bar.range == pytest.approx(0.2)
        assert bar.body == pytest.approx(0.05)

    def test_bars_are_immutable(self):
        bar = make_bar()
        with pytest.raises(AttributeError):
            bar.close = 2.0  # type: ignore[misc]


class TestBarSeries:
    def test_a_well_ordered_series_is_accepted(self, eurusd: Instrument):
        series = BarSeries(eurusd, Timeframe.parse("1h"), [make_bar(i) for i in range(3)])
        assert len(series) == 3
        assert series.start == START

    def test_duplicate_timestamps_are_rejected(self, eurusd: Instrument):
        # Duplicates silently double-count returns, so they are refused at the
        # boundary rather than diagnosed downstream.
        with pytest.raises(DataIntegrityError):
            BarSeries(eurusd, Timeframe.parse("1h"), [make_bar(0), make_bar(0)])

    def test_out_of_order_bars_are_rejected_with_their_index(self, eurusd: Instrument):
        with pytest.raises(DataIntegrityError) as caught:
            BarSeries(eurusd, Timeframe.parse("1h"), [make_bar(1), make_bar(0)])
        assert caught.value.context["index"] == 1

    def test_slicing_is_half_open_so_consecutive_slices_tile_exactly_once(self, eurusd: Instrument):
        series = BarSeries(eurusd, Timeframe.parse("1h"), [make_bar(i) for i in range(4)])
        boundary = START + timedelta(hours=2)

        train = series.slice_between(START, boundary)
        test = series.slice_between(boundary, START + timedelta(hours=4))

        assert len(train) == 2
        assert len(test) == 2
        assert set(train.prices()) | set(test.prices())

    def test_slice_bounds_must_be_ordered(self, eurusd: Instrument):
        series = BarSeries(eurusd, Timeframe.parse("1h"), [make_bar(0)])
        with pytest.raises(ValidationError):
            series.slice_between(START + timedelta(hours=1), START)

    def test_index_returns_a_bar_and_slice_returns_a_series(self, eurusd: Instrument):
        series = BarSeries(eurusd, Timeframe.parse("1h"), [make_bar(i) for i in range(3)])
        assert isinstance(series[0], Bar)
        assert isinstance(series[0:2], BarSeries)
        assert len(series[0:2]) == 2

    def test_empty_series_report_no_span(self, eurusd: Instrument):
        series = BarSeries(eurusd, Timeframe.parse("1h"), [])
        assert series.start is None
        assert "empty" in repr(series)

    def test_closes_are_extracted_in_order(self, eurusd: Instrument):
        bars = [make_bar(i, close=1.0 + i / 100) for i in range(3)]
        series = BarSeries(eurusd, Timeframe.parse("1h"), bars)
        assert series.closes() == pytest.approx((1.0, 1.01, 1.02))
