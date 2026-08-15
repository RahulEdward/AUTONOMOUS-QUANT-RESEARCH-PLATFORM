"""Work with the domain primitives and see the invariants refuse bad data.

The point of this example is the second half: every rejection below is a real
data defect that, unnoticed, produces a plausible and wrong backtest result.

Run it from the repository root, with or without an install::

    python examples/02_domain_primitives.py
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

# Makes the example runnable from a bare checkout, before `pip install -e .`.
_SRC = Path(__file__).resolve().parent.parent / "src"
if _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from aqrp.core.errors import DataIntegrityError, ValidationError
from aqrp.domain import AssetClass, Bar, BarSeries, Instrument, PriceField, Timeframe

START = datetime(2026, 8, 3, tzinfo=UTC)


def show_timeframes() -> None:
    """Parse the spellings a vendor feed might use into one comparable value."""
    print("Timeframes")
    for text in ("M15", "15m", "15min", "H4", "4 hours", "D1"):
        timeframe = Timeframe.parse(text)
        print(f"  {text:<10} -> {timeframe.canonical:<5} ({timeframe.seconds:>7,}s)")

    # One value, one cache key, however the vendor spelled it.
    assert Timeframe.parse("H4") == Timeframe.parse("4h")
    assert Timeframe.parse("15m") < Timeframe.parse("1h")
    assert Timeframe.parse("15m").divides(Timeframe.parse("1h"))
    print("  15m nests evenly inside 1h; 7m would not\n")


def show_instrument() -> Instrument:
    """Build an instrument and convert price space into money space."""
    eurusd = Instrument(
        symbol="eur/usd",  # normalised on construction
        asset_class=AssetClass.FX,
        tick_size=0.00001,
        contract_size=100_000,
        quote_currency="USD",
        base_currency="EUR",
        price_precision=5,
    )

    print("Instrument")
    print(f"  symbol       : {eurusd.symbol} ({eurusd.pair})")
    print("  raw price    : 1.234567")
    print(f"  on tick grid : {eurusd.format_price(eurusd.round_to_tick(1.234567))}")
    print(f"  10 pip move  : {eurusd.value_of_move(0.0010):,.2f} {eurusd.quote_currency}")
    print()
    return eurusd


def show_series(instrument: Instrument) -> None:
    """Build a validated series and slice it the way a walk-forward split does."""
    bars = [
        Bar(
            timestamp=START + timedelta(hours=index),
            open=1.0850 + index * 0.0005,
            high=1.0875 + index * 0.0005,
            low=1.0840 + index * 0.0005,
            close=1.0860 + index * 0.0005,
            volume=1000.0 + index,
        )
        for index in range(6)
    ]
    series = BarSeries(instrument, Timeframe.parse("1h"), bars)

    print("Series")
    print(f"  {series!r}")
    print(f"  closes  : {[round(price, 5) for price in series.closes()]}")
    print(f"  typical : {[round(p, 5) for p in series.prices(PriceField.TYPICAL)]}")

    # Half-open slicing is what lets consecutive windows tile the series exactly
    # once - the property a walk-forward split depends on to avoid leaking one
    # bar between train and test.
    boundary = START + timedelta(hours=3)
    train = series.slice_between(START, boundary)
    test = series.slice_between(boundary, START + timedelta(hours=6))
    print(f"  train   : {len(train)} bars, test: {len(test)} bars, total {len(series)}\n")


def show_rejections() -> None:
    """Every one of these is a real defect that would otherwise reach a result."""
    print("Invariants (each of these is refused)")

    cases: list[tuple[str, type[Exception], object]] = [
        (
            "bar open outside its high/low range",
            DataIntegrityError,
            lambda: Bar(timestamp=START, open=2.0, high=1.1, low=0.9, close=1.0),
        ),
        (
            "negative volume",
            DataIntegrityError,
            lambda: Bar(timestamp=START, open=1.0, high=1.1, low=0.9, close=1.0, volume=-1.0),
        ),
        (
            "naive timestamp",
            ValidationError,
            lambda: Bar(timestamp=datetime(2026, 8, 3), open=1.0, high=1.1, low=0.9, close=1.0),
        ),
        ("zero-length timeframe", ValidationError, lambda: Timeframe.parse("0m")),
        (
            "symbol that would escape the dataset tree",
            ValidationError,
            lambda: Instrument("../etc", AssetClass.FX, tick_size=0.1),
        ),
    ]

    for description, expected, build in cases:
        try:
            build()  # type: ignore[operator]
        except expected as exc:  # type: ignore[misc]
            print(f"  {description:<44} -> {type(exc).__name__}: {exc.message}")
        else:  # pragma: no cover - the platform would be broken
            print(f"  {description:<44} -> NOT REJECTED (this is a bug)")

    print("\n  A duplicated timestamp is refused too:")
    duplicate = Bar(timestamp=START, open=1.0, high=1.1, low=0.9, close=1.0)
    instrument = Instrument("EURUSD", AssetClass.FX, tick_size=0.00001)
    try:
        BarSeries(instrument, Timeframe.parse("1h"), [duplicate, duplicate])
    except DataIntegrityError as exc:
        print(f"    {exc.message} (at index {exc.context['index']})")


def main() -> None:
    """Run every section."""
    show_timeframes()
    instrument = show_instrument()
    show_series(instrument)
    show_rejections()


if __name__ == "__main__":
    main()
