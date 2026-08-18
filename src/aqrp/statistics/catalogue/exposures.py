"""Exposure metrics, each declaring which tier of the source it came from.

Twelve measurements across two tiers, and the tier is in the declared inputs
rather than in prose: a metric reading the recorded exposure column declares
:attr:`~aqrp.statistics.enums.MetricInput.EXPOSURE` and is ``NOT_APPLICABLE``
without it, while a metric reconstructed from the trade ledger declares
:attr:`~aqrp.statistics.enums.MetricInput.TRADES`.

That distinction is the point of the family. A gross exposure column says how much
was held and cannot say which side it was; a trade ledger says which side and
cannot say what was held between entries. Neither gap is filled by guessing, and a
report shows which of the two produced each number.

**The reconstructed figures describe what closed.** A position still open when the
run ended is not in the trade ledger and is therefore in none of them. Stated in
each definition, because a strategy that ends holding half its book has a long time
share that understates what it actually held.

**Turnover is traded notional over mean equity.** Not annualised: annualising a
turnover needs the same convention annualising a return does, and the ratio is more
useful un-annualised beside a period a reader can see.

Complexity. Every metric here is ``O(1)`` over the exposure summary the context
built once in ``O(n + t log n)``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from aqrp.statistics.catalogue.support import define
from aqrp.statistics.enums import MetricCategory, MetricInput, MetricUnit
from aqrp.statistics.spec import Direction

if TYPE_CHECKING:
    from aqrp.statistics.registry import Metric

__all__ = ["metrics"]

_COLUMN = (MetricInput.EXPOSURE,)
_TRADES = (MetricInput.TRADES,)

_RECONSTRUCTED = (
    "reconstructed from the completed trade records by mapping entry and exit "
    "instants onto the observation timeline; positions still open when the run "
    "ended are not in the trade ledger and so are not counted"
)


def metrics() -> tuple[Metric, ...]:
    """Return every exposure metric.

    Returns:
        The metrics, in declaration order.
    """
    return (
        define(
            "exposure.time_in_market",
            "time in market",
            "the share of observations whose recorded gross exposure was non-zero",
            lambda context: context.exposure().time_in_market,
            category=MetricCategory.EXPOSURE,
            unit=MetricUnit.FRACTION,
            requires=_COLUMN,
            reason="the source recorded no exposure column",
        ),
        define(
            "exposure.average_gross",
            "average gross exposure",
            (
                "the mean absolute gross notional across every observation, flat ones "
                "included; the mean across invested observations is a different statistic"
            ),
            lambda context: context.exposure().average_gross,
            category=MetricCategory.EXPOSURE,
            unit=MetricUnit.CURRENCY,
            requires=_COLUMN,
            reason="the source recorded no exposure column",
        ),
        define(
            "exposure.maximum_gross",
            "maximum gross exposure",
            "the largest absolute gross notional reached at any observation",
            lambda context: context.exposure().maximum_gross,
            category=MetricCategory.EXPOSURE,
            unit=MetricUnit.CURRENCY,
            requires=_COLUMN,
            reason="the source recorded no exposure column",
        ),
        define(
            "exposure.average_leverage",
            "average leverage",
            (
                "the mean of gross notional over equity, across the observations where "
                "equity was positive"
            ),
            lambda context: context.exposure().average_leverage,
            category=MetricCategory.EXPOSURE,
            unit=MetricUnit.RATIO,
            requires=_COLUMN,
            reason="no observation had positive equity and a recorded exposure",
        ),
        define(
            "exposure.maximum_leverage",
            "maximum leverage",
            "the largest ratio of gross notional to equity at any observation",
            lambda context: context.exposure().maximum_leverage,
            category=MetricCategory.EXPOSURE,
            unit=MetricUnit.RATIO,
            requires=_COLUMN,
            direction=Direction.LOWER,
            reason="no observation had positive equity and a recorded exposure",
        ),
        define(
            "exposure.long_time_share",
            "long time share",
            f"the share of observations with at least one long position open, {_RECONSTRUCTED}",
            lambda context: context.exposure().long_time_share,
            category=MetricCategory.EXPOSURE,
            unit=MetricUnit.FRACTION,
            requires=_TRADES,
            reason="the source holds no trade records",
        ),
        define(
            "exposure.short_time_share",
            "short time share",
            f"the share of observations with at least one short position open, {_RECONSTRUCTED}",
            lambda context: context.exposure().short_time_share,
            category=MetricCategory.EXPOSURE,
            unit=MetricUnit.FRACTION,
            requires=_TRADES,
            reason="the source holds no trade records",
        ),
        define(
            "exposure.long_notional_share",
            "long notional share",
            "the share of traded entry notional that was long, summed across completed trades",
            lambda context: context.exposure().long_notional_share,
            category=MetricCategory.EXPOSURE,
            unit=MetricUnit.FRACTION,
            requires=_TRADES,
            reason="no completed trade carried a positive entry notional",
        ),
        define(
            "exposure.short_notional_share",
            "short notional share",
            "the share of traded entry notional that was short, summed across completed trades",
            lambda context: context.exposure().short_notional_share,
            category=MetricCategory.EXPOSURE,
            unit=MetricUnit.FRACTION,
            requires=_TRADES,
            reason="no completed trade carried a positive entry notional",
        ),
        define(
            "exposure.traded_notional",
            "traded notional",
            "entry notional summed across every completed trade, in the result's currency",
            lambda context: context.exposure().traded_notional,
            category=MetricCategory.EXPOSURE,
            unit=MetricUnit.CURRENCY,
            requires=_TRADES,
            reason="the source holds no trade records",
        ),
        define(
            "exposure.turnover",
            "turnover",
            (
                "traded entry notional divided by mean equity across the observations; "
                "un-annualised, so it can be read beside a visible period"
            ),
            lambda context: context.exposure().turnover,
            category=MetricCategory.EXPOSURE,
            unit=MetricUnit.RATIO,
            requires=_TRADES,
            reason="mean equity was zero, so the denominator is zero",
        ),
        define(
            "exposure.concentration",
            "position concentration",
            (
                "the largest single instrument's share of traded entry notional; 1.0 for a "
                "single-instrument result"
            ),
            lambda context: context.exposure().concentration,
            category=MetricCategory.EXPOSURE,
            unit=MetricUnit.FRACTION,
            requires=_TRADES,
            direction=Direction.LOWER,
            reason="no completed trade carried a positive entry notional",
        ),
        define(
            "exposure.herfindahl",
            "Herfindahl concentration",
            (
                "the sum of squared instrument shares of traded entry notional; 1.0 for one "
                "instrument and 1/k for k equally traded ones"
            ),
            lambda context: context.exposure().herfindahl,
            category=MetricCategory.EXPOSURE,
            unit=MetricUnit.RATIO,
            requires=_TRADES,
            direction=Direction.LOWER,
            reason="no completed trade carried a positive entry notional",
        ),
    )
