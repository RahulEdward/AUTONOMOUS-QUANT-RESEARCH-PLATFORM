"""Label a series by session and convert it between timeframes.

The point of this example is the two places market time is not what arithmetic
says it is: a session's UTC instant moves twice a year, and a day is not 86,400
seconds. Both are shown against dates where the difference is visible.

Run it from the repository root, with or without an install::

    python examples/03_sessions_and_resampling.py
"""

from __future__ import annotations

import sys
from datetime import UTC, date, datetime, time
from pathlib import Path

import numpy as np

# Makes the example runnable from a bare checkout, before `pip install -e .`.
_SRC = Path(__file__).resolve().parent.parent / "src"
if _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from aqrp.domain.chunks import BarChunk
from aqrp.resampling import (
    PartialPolicy,
    Resampler,
    ResampleRule,
    resample,
    validate_resample,
)
from aqrp.sessions import (
    SessionEngine,
    dst_transitions,
    get_calendar,
    measure_sessions,
    session_features,
    session_labels,
    utc_window,
)

#: A Monday. Chosen so every session below has an occurrence.
MONDAY = datetime(2026, 8, 3, tzinfo=UTC)

#: July, for the Independence Day observance the calendar rules move.
JULY = 7

#: Hours in a local day the clock moved through. The two days a year that are
#: not 24 hours long are the point of the example.
SHORT_DAY_HOURS = 23
LONG_DAY_HOURS = 25


def build_series(start: str, end: str, minutes: int) -> BarChunk:
    """Return a synthetic series with a gentle random walk.

    Args:
        start: First bar, as an ISO instant.
        end: Last bar, exclusive.
        minutes: Minutes between bars.

    Returns:
        The series.
    """
    stamps = np.arange(
        np.datetime64(start, "ns"), np.datetime64(end, "ns"), np.timedelta64(minutes, "m")
    )
    generator = np.random.default_rng(17)
    close = 1.10 + np.cumsum(generator.normal(0.0, 0.0002, len(stamps)))
    swing = np.abs(generator.normal(0.0, 0.0004, len(stamps))) + 0.00005
    return BarChunk.from_arrays(
        stamps,
        close,
        close + swing,
        close - swing,
        close,
        generator.integers(20, 300, len(stamps)).astype(float),
    )


def show_sessions() -> None:
    """Ask the engine what is happening at one instant."""
    print("Sessions at 2026-08-03 14:00 UTC")
    engine = SessionEngine.for_forex()
    state = engine.state(MONDAY.replace(hour=14))

    print(f"  label      {state.label}")
    print(f"  open       {state.is_open}")
    print(f"  active     {', '.join(state.names)}")
    for window in state.active:
        remaining = window.minutes_until_close(MONDAY.replace(hour=14))
        print(
            f"    {window.name:<26} {window.progress(MONDAY.replace(hour=14)):>6.0%} through, "
            f"{remaining:>5.0f} min left"
        )
    print()


def show_daylight_saving() -> None:
    """Show a session holding its local time while its UTC instant moves."""
    print("The London open, all year")
    engine = SessionEngine.for_forex()
    for day in (date(2026, 1, 5), date(2026, 3, 16), date(2026, 3, 30), date(2026, 8, 3)):
        window = engine.windows_on("london", day)[0]
        print(f"  {day}  opens {window.opens_at:%H:%M} UTC  (08:00 Europe/London)")

    spring = dst_transitions("America/New_York", 2026)[0]
    europe = dst_transitions("Europe/London", 2026)[0]
    print(f"\n  The US clock moves on {spring.at.date()}, Europe's on {europe.at.date()}.")
    print("  Between them the London-New York gap is four hours, not five:")
    for day in (date(2026, 3, 16), date(2026, 8, 3)):
        london = engine.windows_on("london", day)[0]
        new_york = engine.windows_on("new_york", day)[0]
        gap = (new_york.opens_at - london.opens_at).total_seconds() / 3600
        print(f"    {day}  gap {gap:.0f}h")
    print()


def show_calendar() -> None:
    """Show holidays and half days generated from rules, not a table."""
    print("NYSE 2026, generated from rules")
    calendar = get_calendar("XNYS")
    for day in sorted(calendar.holidays_in(2026))[:4]:
        print(f"  {day}  {day:%a}  closed")
    for day, closes in sorted(calendar.half_days_in(2026).items()):
        print(f"  {day}  {day:%a}  closes early at {closes}")

    # 4 July 2026 is a Saturday, so the closure is observed on Friday the 3rd -
    # and the 3 July early close is suppressed, because the venue is shut.
    print(
        f"\n  4 July 2026 is a {date(2026, 7, 4):%A}; the closure moves to "
        f"{sorted(day for day in calendar.holidays_in(2026) if day.month == JULY)[0]}"
    )
    for note in calendar.notes:
        print(f"  note: {note}")
    print()


def show_labelling() -> None:
    """Label a whole series at once, and measure what each session did."""
    print("Labelling a week of 30-minute bars")
    engine = SessionEngine.for_forex()
    chunk = build_series("2026-08-03T00:00", "2026-08-08T00:00", 30)

    labels = session_labels(chunk.timestamps, engine)
    print(f"  {len(chunk):,} bars, {labels.coverage:.1%} inside a primary session")
    for name, count in sorted(labels.counts().items(), key=lambda item: -item[1])[:4]:
        print(f"    {name:<26} {count:>5,} bars")

    table = measure_sessions(chunk, engine)
    busiest = table.busiest()
    if busiest is not None:
        print(f"  busiest by range: {busiest.name} ({busiest.range_share:.1%} of the week)")

    features = session_features(chunk, engine, ["london", "new_york"])
    print(f"  features: {', '.join(sorted(features))}\n")


def show_custom_session() -> None:
    """Add a user-defined session and see it treated like any other."""
    print("A user-defined session")
    engine = SessionEngine.for_forex().with_sessions(
        utc_window("my_window", time(9, 0), time(11, 0))
    )
    inside = engine.state(MONDAY.replace(hour=10))
    outside = engine.state(MONDAY.replace(hour=12))
    print(f"  10:00 UTC inside my_window: {inside.has('my_window')}")
    print(f"  12:00 UTC inside my_window: {outside.has('my_window')}\n")


def show_resampling() -> None:
    """Convert a series, and read what each output bar was built from."""
    print("Resampling 30-minute bars")
    chunk = build_series("2026-08-03T00:00", "2026-08-08T00:00", 30)

    for target in ("2h", "4h", "1d"):
        result = resample(chunk, target, "30m")
        print(
            f"  -> {target:<4} {len(result):>3} bars, "
            f"volume {result.chunk.volume.sum():,.0f} "
            f"(source {chunk.volume.sum():,.0f})"
        )

    hourly = resample(chunk, "1h", "30m")
    print(
        f"\n  mean completeness {hourly.metadata.mean_completeness:.1%}, "
        f"{hourly.metadata.partial_count} partial, "
        f"{hourly.metadata.gap_count} following a gap"
    )
    print(f"  {hourly.report.summary()}\n")


def show_calendar_boundaries() -> None:
    """Show a local day that is 23 hours long, and why that is correct."""
    print("A New York day across the spring forward")
    chunk = build_series("2026-03-06T00:00", "2026-03-11T00:00", 60)
    result = resample(chunk, "1d", "1h", timezone="America/New_York")
    for stamp, bars in zip(result.chunk.timestamps, result.metadata.source_bars, strict=True):
        moved = bars in {SHORT_DAY_HOURS, LONG_DAY_HOURS}
        marker = "  <- the clock moved" if moved else ""
        print(f"  opens {stamp} UTC  {bars:>3} hourly bars{marker}")
    print("  The first and last buckets are short because the series starts and ends")
    print("  mid-day; the 23-hour one is the transition. Dividing the epoch by 86,400")
    print("  would have put an hour in the wrong day for the next six months.\n")


def show_session_anchored() -> None:
    """Build the daily bar a desk actually uses, not the UTC-midnight one."""
    print("A daily bar anchored on the London session")
    engine = SessionEngine.for_forex()
    chunk = build_series("2026-08-03T00:00", "2026-08-08T00:00", 30)

    resampler = Resampler(
        ResampleRule.of("1d", "30m", session="london", partial=PartialPolicy.KEEP), engine
    )
    result = resampler.resample(chunk)
    print(f"  {len(result)} bars, one per London session")
    print(f"  each from {result.metadata.source_bars[0]} half-hours (a nine-hour session)")
    print(f"  {result.report.dropped_source:,} source bars fell outside every session")

    verdict = validate_resample(chunk, result, resampler.plan(chunk.timestamps))
    print(f"  {verdict.summary()}\n")


def show_auxiliary_columns() -> None:
    """Carry spread and tick volume through a conversion, each by its own rule."""
    print("Spread averages; tick volume sums")
    chunk = build_series("2026-08-03T00:00", "2026-08-03T02:00", 30)
    columns = {
        "spread": np.array([2.0, 4.0, 1.0, 3.0]),
        "tick_volume": np.array([10.0, 20.0, 30.0, 40.0]),
    }
    result = Resampler(ResampleRule.of("1h", "30m")).resample(chunk, columns)
    print(f"  spread      {columns['spread'].tolist()} -> {result.columns['spread'].tolist()}")
    print(
        f"  tick_volume {columns['tick_volume'].tolist()} -> "
        f"{result.columns['tick_volume'].tolist()}"
    )
    print("  Summing a spread would produce a number that grows with the bar size.\n")


def main() -> None:
    """Run every section."""
    show_sessions()
    show_daylight_saving()
    show_calendar()
    show_labelling()
    show_custom_session()
    show_resampling()
    show_calendar_boundaries()
    show_session_anchored()
    show_auxiliary_columns()
    print("Everything above is verified by tests/unit/test_sessions.py and")
    print("tests/unit/test_resampling.py; see docs/SESSIONS.md and docs/RESAMPLING.md.")


if __name__ == "__main__":
    main()
