"""What one metric produced, and how sure it is.

A performance figure is not a float. It is a float *or an explanation of why
there is no float*, together with the unit it is measured in, the sample it came
from, and - where the estimator supports it - how precise it is.

**A missing number is never a zero.** :class:`MetricValue` carries a
:class:`~aqrp.statistics.enums.MetricStatus`, and the two negative states are kept
apart: ``UNDEFINED`` means every input was there and the mathematics has no answer,
``NOT_APPLICABLE`` means an input the metric needs was never in the source. A
report that renders both as ``0.00`` says that a strategy which never lost, a
strategy with no trades and a strategy nobody measured are the same row.

**Uncertainty is offered, never asserted.** :class:`ConfidenceInterval` records a
sample size, a standard error and a level, and states which estimator produced
them. Nothing in this package decides that a result is statistically significant,
and nothing branches on an interval. That would be selection, and selection is not
this module's.

**Every value serialises.** A metric value is a record: it is stored, compared,
rendered and joined. Its :meth:`MetricValue.describe` is a JSON-ready mapping with
no floats that are not finite, because ``NaN`` is not JSON and a serialiser that
emitted it would produce a document that round-trips in Python and fails
everywhere else.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from aqrp.statistics.enums import MetricStatus, MetricUnit

__all__ = ["ConfidenceInterval", "MetricValue"]


@dataclass(frozen=True, slots=True, kw_only=True)
class ConfidenceInterval:
    """How precise an estimate is, and by what argument.

    Attributes:
        lower: The interval's lower bound.
        upper: The interval's upper bound.
        level: The confidence level, in ``(0, 1)``.
        method: Which estimator produced it - ``normal`` for the asymptotic
            standard-error interval this package computes, or a caller's own name.
            Recorded because an interval whose method is unknown is a pair of
            numbers rather than a statement.
        standard_error: The estimate's standard error.
        sample_size: How many observations the estimate rests on.

    Example:
        >>> interval = ConfidenceInterval(
        ...     lower=0.8, upper=1.6, level=0.95, standard_error=0.2, sample_size=252
        ... )
        >>> interval.includes(1.0)
        True
        >>> interval.includes(2.0)
        False
        >>> round(interval.width, 6)
        0.8
    """

    lower: float
    upper: float
    level: float = 0.95
    method: str = "normal"
    standard_error: float = 0.0
    sample_size: int = 0

    @property
    def width(self) -> float:
        """Return the interval's width."""
        return self.upper - self.lower

    def includes(self, value: float) -> bool:
        """Return whether a value falls inside the interval.

        Args:
            value: The value to test.

        Returns:
            ``True`` when the value lies within the bounds inclusive. Offered as a
            convenience for a reader; nothing in this package calls it, because
            branching on whether an interval excludes zero is exactly the
            significance test this module refuses to perform.
        """
        return self.lower <= value <= self.upper

    def describe(self) -> dict[str, Any]:
        """Return the interval as a JSON-ready mapping.

        Returns:
            Every field.
        """
        return {
            "lower": _jsonable(self.lower),
            "upper": _jsonable(self.upper),
            "level": self.level,
            "method": self.method,
            "standard_error": _jsonable(self.standard_error),
            "sample_size": self.sample_size,
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class MetricValue:
    """One metric's answer, or its refusal to give one.

    Attributes:
        metric_id: Which metric produced this.
        status: Whether there is a value, and if not, which kind of absence.
        value: The number, or ``None`` when the status is not ``DEFINED``.
        unit: What the number is measured in.
        reason: Why there is no number. Empty for a defined value, and required
            for the other two - an ``UNDEFINED`` with no reason is a report that
            says "no" and refuses to say why.
        sample_size: How many observations the value rests on. Reported even for a
            defined value, because a Sharpe ratio over nine observations and one
            over nine hundred are not the same claim.
        annualised: Whether the value was scaled to a year.
        confidence: The uncertainty around the estimate, when one was computed.
        detail: Any additional structured fact the metric wants recorded - the
            instant a maximum drawdown began, the threshold an Omega ratio used.

    Example:
        >>> defined = MetricValue.of("risk.sharpe", 1.42, unit=MetricUnit.RATIO)
        >>> defined.status.value
        'defined'
        >>> defined.is_defined
        True
        >>> absent = MetricValue.not_applicable("trade.win_rate", "no trade records")
        >>> absent.value is None
        True
        >>> absent.status.value
        'not_applicable'
    """

    metric_id: str
    status: MetricStatus
    value: float | None = None
    unit: MetricUnit = MetricUnit.DIMENSIONLESS
    reason: str = ""
    sample_size: int = 0
    annualised: bool = False
    confidence: ConfidenceInterval | None = None
    detail: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def of(
        cls,
        metric_id: str,
        value: float,
        *,
        unit: MetricUnit = MetricUnit.DIMENSIONLESS,
        **extra: Any,
    ) -> MetricValue:
        """Build a defined value.

        Args:
            metric_id: The metric's identifier.
            value: The number.
            unit: What it is measured in.
            **extra: ``sample_size``, ``annualised``, ``confidence`` or ``detail``.

        Returns:
            The value, marked ``DEFINED`` - or ``UNDEFINED`` when the number is
            not finite. A metric that computed its way to ``nan`` has not produced
            an answer, and letting one through would poison every aggregate built
            from the report.

        Example:
            >>> MetricValue.of("x", float("nan")).status.value
            'undefined'
        """
        if not math.isfinite(value):
            return cls.undefined(
                metric_id,
                f"the computation produced a non-finite value ({value})",
                unit=unit,
                **{key: item for key, item in extra.items() if key != "confidence"},
            )
        return cls(
            metric_id=metric_id,
            status=MetricStatus.DEFINED,
            value=float(value),
            unit=unit,
            **extra,
        )

    @classmethod
    def undefined(
        cls,
        metric_id: str,
        reason: str,
        *,
        unit: MetricUnit = MetricUnit.DIMENSIONLESS,
        **extra: Any,
    ) -> MetricValue:
        """Build a value the mathematics has no answer for.

        Args:
            metric_id: The metric's identifier.
            reason: Why. One sentence naming the condition that failed - a zero
                denominator, a variance of zero, too few observations.
            unit: What the number would have been measured in.
            **extra: ``sample_size``, ``annualised`` or ``detail``.

        Returns:
            The value.

        Example:
            >>> MetricValue.undefined("risk.sharpe", "volatility is zero").reason
            'volatility is zero'
        """
        return cls(
            metric_id=metric_id,
            status=MetricStatus.UNDEFINED,
            unit=unit,
            reason=reason,
            **extra,
        )

    @classmethod
    def not_applicable(
        cls,
        metric_id: str,
        reason: str,
        *,
        unit: MetricUnit = MetricUnit.DIMENSIONLESS,
        **extra: Any,
    ) -> MetricValue:
        """Build a value whose input the source never held.

        Args:
            metric_id: The metric's identifier.
            reason: Which input was missing.
            unit: What the number would have been measured in.
            **extra: ``sample_size``, ``annualised`` or ``detail``.

        Returns:
            The value.

        Example:
            >>> MetricValue.not_applicable("cost.impact", "impact was not recorded").is_defined
            False
        """
        return cls(
            metric_id=metric_id,
            status=MetricStatus.NOT_APPLICABLE,
            unit=unit,
            reason=reason,
            **extra,
        )

    @classmethod
    def infinite(
        cls,
        metric_id: str,
        sign: float,
        reason: str,
        *,
        unit: MetricUnit = MetricUnit.RATIO,
        **extra: Any,
    ) -> MetricValue:
        """Build a deliberately infinite value, under an explicit policy.

        Args:
            metric_id: The metric's identifier.
            sign: ``+1`` or ``-1``; the sign the infinity carries.
            reason: Why the denominator was zero.
            unit: What the number is measured in.
            **extra: ``sample_size``, ``annualised`` or ``detail``.

        Returns:
            The value, marked ``DEFINED`` and carrying a signed infinity. Reached
            only when the configuration sets
            :attr:`~aqrp.statistics.enums.UndefinedPolicy.INFINITE`, never by
            default: an infinite profit factor sorts above every finite one, and
            the strategy that produced it merely never lost.

        Example:
            >>> MetricValue.infinite("trade.profit_factor", 1.0, "no losing trade").value
            inf
        """
        return cls(
            metric_id=metric_id,
            status=MetricStatus.DEFINED,
            value=math.inf * (1.0 if sign >= 0 else -1.0),
            unit=unit,
            reason=reason,
            **extra,
        )

    @property
    def is_defined(self) -> bool:
        """Return whether the value carries a number."""
        return self.status is MetricStatus.DEFINED

    @property
    def is_finite(self) -> bool:
        """Return whether the value carries a finite number.

        Returns:
            ``False`` for every status except ``DEFINED``, and for a deliberate
            infinity. What a renderer branches on before formatting.
        """
        return self.is_defined and self.value is not None and math.isfinite(self.value)

    def or_default(self, fallback: float) -> float:
        """Return the number, or a caller's fallback.

        Args:
            fallback: What to return when there is no number.

        Returns:
            The value or the fallback. Provided for a caller that has decided what
            an absent statistic means in its own context; this package never calls
            it, because substituting a number for an absent one is the exact
            failure mode it exists to prevent.
        """
        return self.value if self.is_defined and self.value is not None else fallback

    def describe(self) -> dict[str, Any]:
        """Return the value as a JSON-ready mapping.

        Returns:
            Every field, with a non-finite number rendered as ``None`` beside a
            ``value_text`` naming it. ``NaN`` and ``Infinity`` are not JSON, and a
            document containing them round-trips in Python and fails everywhere
            else.
        """
        payload: dict[str, Any] = {
            "metric_id": self.metric_id,
            "status": self.status.value,
            "value": _jsonable(self.value),
            "unit": self.unit.value,
            "sample_size": self.sample_size,
            "annualised": self.annualised,
        }
        if self.value is not None and not math.isfinite(self.value):
            payload["value_text"] = repr(self.value)
        if self.reason:
            payload["reason"] = self.reason
        if self.confidence is not None:
            payload["confidence"] = self.confidence.describe()
        if self.detail:
            payload["detail"] = dict(sorted(self.detail.items()))
        return payload

    def __str__(self) -> str:
        """Return a compact human rendering."""
        if not self.is_defined:
            return f"{self.metric_id} = {self.status.value} ({self.reason})"
        return f"{self.metric_id} = {self.value!r} {self.unit.value}"


def _jsonable(value: float | None) -> float | None:
    """Return a float that JSON can carry.

    Args:
        value: The number, or ``None``.

    Returns:
        The number, or ``None`` when it is absent or not finite.
    """
    if value is None or not math.isfinite(value):
        return None
    return value
