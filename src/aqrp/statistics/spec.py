"""What a metric *is*, as a value a report can carry.

Two numbers reported under one name are comparable only if they were computed the
same way, and the way is not visible in the number. So every metric in this
package declares itself: a stable identifier, the family it belongs to, one
sentence saying what it measures and under what convention, the unit it is
measured in, the inputs it requires, whether it depends on an annualisation
convention, on a benchmark or on trade records, which direction is better where
that is meaningful, and its own version.

**The identifier is stable and namespaced.** ``risk.sharpe`` is what a stored row,
a report column, a cache key and a caller's selection all name, and it is never
renamed. The namespace before the dot is one of a closed set, checked at
registration, so a typo produces a refusal rather than a metric nobody can find.

**The namespace and the category are different axes.** ``risk.sharpe`` sits in the
``risk`` namespace because that is what a reader looks under, and in the
``RISK_ADJUSTED`` category because that is how it is computed. One field cannot
answer both questions, exactly as Module 018 keeps a finding's severity apart from
its category.

**The version is honest.** A metric's version changes whenever the quantity it
computes changes - a different quantile rule, a different divisor, a different
treatment of a zero denominator. It reaches the metric-set fingerprint, which
reaches the result identity and the cache key, which is what stops a number
produced under an older definition from being served to a caller who asked under
the newer one.

**A definition is a sentence, not a formula reference.** ``"annualised excess
return divided by annualised volatility, sample standard deviation, excess over
the declared risk-free rate"`` says everything a reader needs to know they are
comparing like with like. A definition reading "Sharpe ratio" says nothing at all.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from aqrp.statistics.enums import MetricCategory, MetricInput, MetricUnit
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Iterable

__all__ = ["METRIC_NAMESPACES", "Direction", "MetricSpec", "metric_set_fingerprint"]

#: The namespaces a metric identifier may use. Closed and checked at registration:
#: an identifier outside this set is a metric a caller cannot find by browsing,
#: and a browsing surface that is incomplete is one nobody trusts.
METRIC_NAMESPACES: Final[frozenset[str]] = frozenset(
    {"return", "risk", "drawdown", "trade", "distribution", "exposure", "cost", "benchmark"}
)


class Direction:
    """Which way is better for a metric, as a namespace of string constants.

    Not an enumeration, and deliberately so. This is metadata a renderer uses to
    choose an arrow, and nothing in this package branches on it. A closed
    enumeration would invite exactly the branch that must not exist: a module that
    knew "higher is better" could sort by it, and sorting strategies by a
    performance metric is the ranking this module refuses to do.
    """

    HIGHER = "higher_is_better"
    """More is better - a return, a Sharpe ratio, a win rate."""

    LOWER = "lower_is_better"
    """Less is better - a drawdown, a volatility, a cost."""

    NEUTRAL = "neutral"
    """Neither - a skewness, an exposure, a trade count. Most metrics are here,
    because "better" is a property of a mandate rather than of a number."""


@dataclass(frozen=True, slots=True, kw_only=True)
class MetricSpec:
    """Everything about a metric except its value.

    Attributes:
        metric_id: The stable, namespaced identifier. Never renamed.
        name: A short human name.
        category: The family the metric belongs to.
        definition: One sentence saying what is computed and under what
            convention, including the divisor, the quantile rule or the threshold
            where the answer depends on it.
        unit: What the value is measured in.
        requires: The inputs the metric reads. A metric whose inputs are not all
            present reports ``NOT_APPLICABLE`` without running.
        annualised: Whether the value is scaled to a year, and therefore depends
            on a declared annualisation convention.
        needs_benchmark: Whether the metric requires a caller-supplied benchmark.
        needs_trades: Whether the metric requires trade records.
        direction: Which way is better, where that is meaningful. Metadata for a
            renderer; nothing here branches on it.
        version: The metric's own version, bumped when the quantity changes.

    Example:
        >>> spec = MetricSpec(
        ...     metric_id="risk.sharpe",
        ...     name="Sharpe ratio",
        ...     category=MetricCategory.RISK_ADJUSTED,
        ...     definition="annualised mean excess return over annualised volatility",
        ...     unit=MetricUnit.RATIO,
        ...     requires=(MetricInput.RETURNS, MetricInput.ANNUALISATION),
        ...     annualised=True,
        ...     direction=Direction.HIGHER,
        ... )
        >>> spec.namespace
        'risk'
        >>> spec.fingerprint() == spec.fingerprint()
        True
    """

    metric_id: str
    name: str
    category: MetricCategory
    definition: str
    unit: MetricUnit = MetricUnit.DIMENSIONLESS
    requires: tuple[MetricInput, ...] = ()
    annualised: bool = False
    needs_benchmark: bool = False
    needs_trades: bool = False
    direction: str = Direction.NEUTRAL
    version: str = "1.0.0"

    @property
    def namespace(self) -> str:
        """Return the identifier's namespace - everything before the first dot.

        Returns:
            The namespace, or the whole identifier when it holds no dot.
        """
        head, _, _ = self.metric_id.partition(".")
        return head

    def needs(self, requirement: MetricInput) -> bool:
        """Return whether the metric reads one input.

        Args:
            requirement: The input.

        Returns:
            ``True`` when the metric declared it.
        """
        return requirement in self.requires

    def describe(self) -> dict[str, Any]:
        """Return the specification as a JSON-ready mapping.

        Returns:
            Every field. This is what ``aqrp statistics list --json`` emits and
            what a stored result carries beside its numbers, so that a reader six
            months later can tell what was measured.
        """
        return {
            "metric_id": self.metric_id,
            "name": self.name,
            "namespace": self.namespace,
            "category": self.category.value,
            "definition": self.definition,
            "unit": self.unit.value,
            "requires": [item.value for item in self.requires],
            "annualised": self.annualised,
            "needs_benchmark": self.needs_benchmark,
            "needs_trades": self.needs_trades,
            "direction": self.direction,
            "version": self.version,
        }

    def fingerprint(self) -> str:
        """Return a content digest of the specification.

        Returns:
            A hex digest over every field. Summed across a selection, this is what
            "the same metric definitions" means in a result identity.
        """
        return hash_value(self.describe())

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.metric_id} ({self.unit.value})"


def metric_set_fingerprint(specs: Iterable[MetricSpec]) -> str:
    """Return a digest over a whole selection of metrics.

    Args:
        specs: The specifications, in any order.

    Returns:
        A hex digest over every specification, taken in identifier order so that
        two selections assembled differently fingerprint identically. A metric
        whose definition changed changes its version, which changes its
        fingerprint, which changes this - which invalidates every cached result
        produced under the old definition.

    Example:
        >>> metric_set_fingerprint(()) == metric_set_fingerprint(())
        True
    """
    ordered = sorted(specs, key=lambda spec: spec.metric_id)
    return hash_value({"metrics": [spec.describe() for spec in ordered]})
