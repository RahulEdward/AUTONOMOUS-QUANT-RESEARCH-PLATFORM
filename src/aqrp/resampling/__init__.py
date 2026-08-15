"""Resampling engine.

Converts a series from one timeframe to another - ticks to any bar, and any bar
to any coarser one - correctly, at speed, and with the provenance to prove it.

Resampling is the operation most quietly responsible for wrong research results,
because it always produces something plausible. A daily bar built by dividing
the epoch by 86,400 is an hour out of phase for half the year and looks exactly
like a daily bar. A four-hour bar built from two of the sixteen one-minute bars
it should contain is six numbers indistinguishable from a real one. A conversion
that silently drops the weekend gap and one that silently spans it produce
different returns, and neither says which it did.

So three things are true of everything here::

    from aqrp.resampling import ResampleRule, Resampler, resample

    result = resample(chunk, "4h", "15m")
    result.metadata.completeness  # what each bar was actually built from
    result.report.describe()  # what the conversion did, as a record
    result.chunk  # and only then, the bars

**Calendar boundaries come from a calendar.** Daily, weekly and monthly buckets
are computed from the local date in a stated timezone, never from arithmetic on
the epoch. A "day" is 23 or 25 hours twice a year and the difference is not
negotiable.

**Every bar carries how it was made.** Source bar count, expected count,
completeness and whether the bucket before it was empty - all columnar, all
produced in the same pass, so that carrying it costs almost nothing and nobody
is tempted to turn it off.

**A conversion that cannot be exact is refused.** Seven minutes does not nest
inside an hour; the engine says so and names the reason rather than producing
bars that straddle their own boundaries.

**The four execution modes agree.** Vectorised, chunked, streaming and parallel
produce the same bars. A conversion whose output depended on how much memory the
machine had would make a result unreproducible on a different machine, which is
the same as unreproducible.

Boundary
    Layer: **application**. Depends on the kernel, utilities, the domain,
    configuration, observability and :mod:`aqrp.sessions` - the last for
    timezone conversion and for session-anchored buckets. It consumes and
    produces :class:`~aqrp.domain.chunks.BarChunk` values and knows nothing
    about where they came from.

Submodules:
    aggregation: The reduction kernel and the auxiliary-column policies.
    boundaries: Which source bars belong to which output bar.
    engine: The four execution modes.
    metadata: Per-bar provenance and the conversion report.
    rules: Everything about a conversion, stated once and recorded.
    ticks: Turning trades and quotes into bars.
    timeframes: What can be converted into what, and why not.
    validation: Checking the output against the input that made it.
"""

from __future__ import annotations

from aqrp.resampling.aggregation import (
    STANDARD_AGGREGATIONS,
    AggregatedBars,
    Aggregation,
    aggregate,
    aggregate_columns,
    aggregation_for,
)
from aqrp.resampling.boundaries import (
    BoundaryPlan,
    calendar_plan,
    fixed_plan,
    session_plan,
)
from aqrp.resampling.engine import Resampler, StreamingResampler, resample
from aqrp.resampling.metadata import (
    BarMetadata,
    ResampleReport,
    ResampleResult,
    build_metadata,
)
from aqrp.resampling.rules import BarLabel, PartialPolicy, ResampleRule
from aqrp.resampling.ticks import TickPrice, resample_ticks, ticks_to_chunk
from aqrp.resampling.timeframes import (
    SUPPORTED_TIMEFRAMES,
    TICK,
    TimeframeClass,
    can_resample,
    classify,
    coarser_than,
    parse_timeframe,
    require_resample,
    supported_names,
)
from aqrp.resampling.validation import ResampleValidation, validate_resample

__all__ = [
    "STANDARD_AGGREGATIONS",
    "SUPPORTED_TIMEFRAMES",
    "TICK",
    "AggregatedBars",
    "Aggregation",
    "BarLabel",
    "BarMetadata",
    "BoundaryPlan",
    "PartialPolicy",
    "ResampleReport",
    "ResampleResult",
    "ResampleRule",
    "ResampleValidation",
    "Resampler",
    "StreamingResampler",
    "TickPrice",
    "TimeframeClass",
    "aggregate",
    "aggregate_columns",
    "aggregation_for",
    "build_metadata",
    "calendar_plan",
    "can_resample",
    "classify",
    "coarser_than",
    "fixed_plan",
    "parse_timeframe",
    "require_resample",
    "resample",
    "resample_ticks",
    "session_plan",
    "supported_names",
    "ticks_to_chunk",
    "validate_resample",
]
