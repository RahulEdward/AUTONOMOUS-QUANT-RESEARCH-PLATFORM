"""Declaring a metric as data rather than as a class body.

The catalogue holds well over a hundred metrics, and almost every one of them is
the same shape: a stable identifier, a sentence of definition, a unit, a list of
declared inputs, and one expression that reads the context and returns a number or
``None``. Written as a hundred class bodies that would be four thousand lines in
which the interesting part - the expression - is one line in twelve, and a reader
comparing two definitions would be comparing two pages.

So a metric is declared with :func:`define`, which returns a
:class:`FunctionMetric` carrying its own specification. The contract is unchanged:
it is still a :class:`~aqrp.statistics.registry.Metric`, it still reads only the
context, it still holds no accumulating state, and its specification still
fingerprints into the result identity. What changes is that the declaration reads
as a table, which is what a metric catalogue is.

**The estimator returns ``float | None``.** ``None`` means the mathematics has no
answer, and :func:`define` turns it into an ``UNDEFINED`` value carrying the reason
the declaration gave. Every estimator in :mod:`aqrp.statistics.numerics` already
has that signature, which is why almost every declaration below is one call.

**The sample size is derived from the declared inputs.** A metric declaring
``RETURNS`` reports the return count; one declaring ``TRADES`` reports the trade
count. Uniform, so that no declaration has to remember it and no two disagree.

**Nothing here checks whether an input is present.** That is the analyser's, done
once against the declared ``requires`` before a metric is called, so that a metric
over a source with no trades is answered without running rather than by a hundred
metrics each writing the same guard.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from aqrp.statistics.enums import MetricInput, TradeSide, UndefinedPolicy
from aqrp.statistics.registry import Metric
from aqrp.statistics.spec import MetricSpec

if TYPE_CHECKING:
    from collections.abc import Callable

    from aqrp.statistics.context import MetricContext
    from aqrp.statistics.enums import MetricCategory, MetricUnit
    from aqrp.statistics.values import MetricValue

__all__ = ["FunctionMetric", "define", "ratio_or_policy"]


class FunctionMetric(Metric):
    """A metric whose identity is data and whose computation is one callable.

    Example:
        >>> from aqrp.statistics.enums import MetricCategory, MetricUnit
        >>> metric = define(
        ...     "return.net_pnl",
        ...     "net profit",
        ...     "final equity minus initial equity, in the result's currency",
        ...     lambda context: context.observations.net_pnl,
        ...     category=MetricCategory.RETURN,
        ...     unit=MetricUnit.CURRENCY,
        ...     requires=(MetricInput.EQUITY,),
        ... )
        >>> metric.spec().metric_id
        'return.net_pnl'
        >>> metric.spec().unit.value
        'currency'
    """

    def __init__(
        self,
        specification: MetricSpec,
        estimator: Callable[[MetricContext], float | None],
        reason: str,
    ) -> None:
        """Build a declared metric.

        Args:
            specification: Its identity, definition, unit and declared inputs.
            estimator: What it computes. Returns ``None`` when the mathematics has
                no answer.
            reason: What to report when the estimator returns ``None``.
        """
        self.metric_id = specification.metric_id
        self.name = specification.name
        self.category = specification.category
        self.definition = specification.definition
        self.unit = specification.unit
        self.requires = specification.requires
        self.annualised = specification.annualised
        self.needs_benchmark = specification.needs_benchmark
        self.needs_trades = specification.needs_trades
        self.direction = specification.direction
        self.version = specification.version
        self._estimator = estimator
        self._reason = reason

    def measure(self, context: MetricContext) -> MetricValue:
        """Return the metric's value over one result.

        Args:
            context: The observations, the conventions and the derived series.

        Returns:
            The value, or an ``UNDEFINED`` one carrying the declared reason when
            the estimator had no answer.
        """
        return self.optional(
            self._estimator(context),
            self._reason,
            sample_size=_sample_size(self.requires, context),
        )


def define(
    metric_id: str,
    name: str,
    definition: str,
    estimator: Callable[[MetricContext], float | None],
    *,
    category: MetricCategory,
    unit: MetricUnit,
    **options: Any,
) -> FunctionMetric:
    """Declare one metric.

    Args:
        metric_id: The stable, namespaced identifier.
        name: A short human name.
        definition: One sentence saying what is computed and under what convention.
            Written in full - the divisor, the threshold, the quantile rule - so
            that two numbers reported under one name are actually comparable.
        estimator: What it computes, returning ``None`` where there is no answer.
        category: The family it belongs to.
        unit: What the value is measured in.
        **options: ``requires``, ``annualised``, ``direction``, ``version`` and
            ``reason``, the last being what an ``UNDEFINED`` value says when the
            estimator returns ``None``.

    Returns:
        The metric.
    """
    reason = str(options.pop("reason", "the estimator had no answer for this sample"))
    return FunctionMetric(
        MetricSpec(
            metric_id=metric_id,
            name=name,
            category=category,
            definition=definition,
            unit=unit,
            **options,
        ),
        estimator,
        reason,
    )


def ratio_or_policy(
    context: MetricContext,
    numerator: float | None,
    denominator: float | None,
) -> float | None:
    """Return a quotient under the configuration's zero-denominator policy.

    Args:
        context: The run's conventions.
        numerator: The dividend, or ``None`` when it could not be computed.
        denominator: The divisor, or ``None``.

    Returns:
        The quotient; ``None`` when either side is missing or the divisor is zero
        and the policy is ``UNDEFINED``; and a signed infinity when the divisor is
        zero and the policy is explicitly ``INFINITE``.

        The default is ``None``, which becomes an ``UNDEFINED`` value with a
        reason. An infinite ratio sorts above every finite one in every table ever
        built from it, and the strategy that produced it merely never lost.

    Example:
        >>> import numpy as np
        >>> from aqrp.statistics.config import StatisticsConfig
        >>> from aqrp.statistics.context import MetricContext
        >>> from aqrp.statistics.observations import Observations
        >>> series = Observations.of(
        ...     timestamps=np.array(["2026-01-01"], dtype="datetime64[ns]"), equity=[1.0]
        ... )
        >>> context = MetricContext(observations=series, config=StatisticsConfig())
        >>> ratio_or_policy(context, 3.0, 0.0) is None
        True
    """
    if numerator is None or denominator is None:
        return None
    if denominator != 0.0:
        return numerator / denominator
    if context.config.zero_denominator is UndefinedPolicy.UNDEFINED:
        return None
    if numerator == 0.0:
        return None
    return float("inf") if numerator > 0 else float("-inf")


def _sample_size(requires: tuple[MetricInput, ...], context: MetricContext) -> int:
    """Return how many observations a metric's value rests on.

    Args:
        requires: The inputs the metric declared.
        context: The derived series.

    Returns:
        The trade count for a trade metric, the return count for a return metric,
        and the observation count otherwise. Reported on every value, because a
        Sharpe ratio over nine observations and one over nine hundred are not the
        same claim.
    """
    if MetricInput.TRADES in requires:
        return context.trades(TradeSide.ALL).count
    if MetricInput.RETURNS in requires:
        return len(context.returns())
    return context.count
