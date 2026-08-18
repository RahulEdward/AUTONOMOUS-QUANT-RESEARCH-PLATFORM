"""The metric contract, and the set of metrics a run may draw on.

A metric is a small object with a stable identifier and one method. It reads a
:class:`~aqrp.statistics.context.MetricContext` and returns a
:class:`~aqrp.statistics.values.MetricValue`. That is the whole contract, and the
things it deliberately excludes are what make this package safe to sit under a
research layer.

**A metric cannot reach the result it measures.** It is handed derived series, not
a backtest request, a strategy or an engine. There is no path by which computing a
number could change the number.

**A metric cannot see another metric.** No metric reads a second metric's value,
so no metric can be defined in terms of a ranking, a threshold on a peer, or a
selection among alternatives. Where a statistic genuinely needs two quantities -
a Calmar ratio needs an annualised return and a maximum drawdown - it computes
both from the context, which is the same derived series the other metric read.

**A metric holds no state between calls.** A metric may carry its own definition -
that is what lets a hundred of them be declared as data rather than as a hundred
class bodies - but nothing accumulates across results, so one instance is reused
across results and across processes and a metric's output depends on its input and
on nothing else. That is what makes a report reproducible.

**Adding a metric is adding a class.** There is no dispatch table to edit and no
function growing its eleventh branch. The registry collects them, and the
registry's fingerprint - a digest over every registered specification - is what
tells a cached result produced under an older definition from one produced under
this.

**A registry is not a global.** It is constructed and handed to an analyser, for
the reason Module 018's rule registry is not global: a metric set that depended on
what a process happened to import would make a result's contents depend on
execution order.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any, Final

from aqrp.statistics.enums import MetricCategory, MetricInput, MetricUnit
from aqrp.statistics.errors import MetricNotFoundError, MetricRegistrationError
from aqrp.statistics.spec import METRIC_NAMESPACES, Direction, MetricSpec, metric_set_fingerprint
from aqrp.statistics.values import MetricValue
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence

    from aqrp.statistics.context import MetricContext

__all__ = ["METRIC_CONTRACT_VERSION", "Metric", "MetricRegistry"]

#: The version of the metric *contract* - what a metric is handed and what it must
#: return. Distinct from any individual metric's version, and bumped only when the
#: shape of a metric changes rather than when a quantity does.
METRIC_CONTRACT_VERSION: Final[str] = "1.0.0"


class Metric(ABC):
    """One measurement over a completed result.

    A subclass declares its identity as class attributes - or, for the hundred
    metrics this package declares as data, sets them on the instance - and
    implements :meth:`measure`. It must not accumulate state between calls, and it
    must not read anything but the context it is given.

    Attributes:
        metric_id: The stable, namespaced identifier. Never renamed.
        name: A short human name.
        category: The family it belongs to.
        definition: One sentence saying what is computed and under what convention.
        unit: What the value is measured in.
        requires: The inputs it reads.
        annualised: Whether the value is scaled to a year.
        needs_benchmark: Whether it requires a caller-supplied benchmark.
        needs_trades: Whether it requires trade records.
        direction: Which way is better, as renderer metadata.
        version: Its own version, bumped when the quantity changes.

    Example:
        >>> class Doubled(Metric):
        ...     metric_id = "return.doubled"
        ...     name = "doubled net profit"
        ...     category = MetricCategory.RETURN
        ...     definition = "twice the change in equity, for illustration"
        ...     unit = MetricUnit.CURRENCY
        ...     requires = (MetricInput.EQUITY,)
        ...
        ...     def measure(self, context):
        ...         return self.defined(2.0 * context.observations.net_pnl)
        >>> Doubled().spec().namespace
        'return'
    """

    metric_id: str = ""
    name: str = ""
    category: MetricCategory = MetricCategory.RETURN
    definition: str = ""
    unit: MetricUnit = MetricUnit.DIMENSIONLESS
    requires: tuple[MetricInput, ...] = ()
    annualised: bool = False
    needs_benchmark: bool = False
    needs_trades: bool = False
    direction: str = Direction.NEUTRAL
    version: str = "1.0.0"

    def spec(self) -> MetricSpec:
        """Return the metric's specification.

        Returns:
            The identity, the definition, the unit, the declared inputs and the
            version as one value. An instance method rather than a class method,
            because a metric declared as data carries its identity on the instance
            and a class-level reader would report the base class's blank defaults
            for it.
        """
        documentation = (type(self).__doc__ or "").strip().splitlines()
        return MetricSpec(
            metric_id=self.metric_id,
            name=self.name or self.metric_id,
            category=self.category,
            definition=self.definition or (documentation[0] if documentation else ""),
            unit=self.unit,
            requires=self.requires,
            annualised=self.annualised,
            needs_benchmark=self.needs_benchmark or MetricInput.BENCHMARK in self.requires,
            needs_trades=self.needs_trades or MetricInput.TRADES in self.requires,
            direction=self.direction,
            version=self.version,
        )

    @abstractmethod
    def measure(self, context: MetricContext) -> MetricValue:
        """Return the metric's value over one result.

        Args:
            context: The observations, the conventions and the derived series.

        Returns:
            The value. A metric that cannot compute returns an ``UNDEFINED`` value
            with a reason rather than raising; the analyser converts an exception
            into the same thing, but a metric that knows why should say so itself.
        """

    def defined(self, value: float, **extra: Any) -> MetricValue:
        """Build a defined value carrying this metric's identity and unit.

        Args:
            value: The number.
            **extra: ``sample_size``, ``confidence`` or ``detail``.

        Returns:
            The value, or an ``UNDEFINED`` one when the number is not finite.
        """
        return MetricValue.of(
            self.metric_id,
            value,
            unit=self.unit,
            annualised=self.annualised,
            **extra,
        )

    def undefined(self, reason: str, **extra: Any) -> MetricValue:
        """Build an undefined value carrying this metric's identity.

        Args:
            reason: Why the mathematics has no answer.
            **extra: ``sample_size`` or ``detail``.

        Returns:
            The value.
        """
        return MetricValue.undefined(
            self.metric_id,
            reason,
            unit=self.unit,
            annualised=self.annualised,
            **extra,
        )

    def not_applicable(self, reason: str, **extra: Any) -> MetricValue:
        """Build a not-applicable value carrying this metric's identity.

        Args:
            reason: Which input the source never held.
            **extra: ``sample_size`` or ``detail``.

        Returns:
            The value.
        """
        return MetricValue.not_applicable(
            self.metric_id,
            reason,
            unit=self.unit,
            annualised=self.annualised,
            **extra,
        )

    def optional(self, value: float | None, reason: str, **extra: Any) -> MetricValue:
        """Build a value from an estimate that may not exist.

        Args:
            value: The number, or ``None`` when the estimator had no answer.
            reason: Why it would not, phrased for the ``None`` case.
            **extra: ``sample_size``, ``confidence`` or ``detail``.

        Returns:
            The defined value, or an undefined one carrying the reason. The one
            helper most metrics in this package are written in terms of, because
            almost every estimator in :mod:`aqrp.statistics.numerics` returns
            ``float | None`` for exactly this reason.
        """
        if value is None:
            return self.undefined(reason, **{k: v for k, v in extra.items() if k != "confidence"})
        return self.defined(value, **extra)

    def __repr__(self) -> str:
        """Return a debugging rendering naming the metric."""
        return f"{type(self).__name__}({self.metric_id!r})"


class MetricRegistry:
    """The set of metrics a statistics run may draw on.

    Example:
        >>> registry = MetricRegistry()
        >>> len(registry)
        0
        >>> registry.ids()
        ()
    """

    def __init__(self, metrics: Iterable[Metric] = ()) -> None:
        """Build a registry.

        Args:
            metrics: The metrics to register, in any order.

        Raises:
            MetricRegistrationError: If a metric declares no identifier, uses a
                namespace outside :data:`~aqrp.statistics.spec.METRIC_NAMESPACES`,
                or claims an identifier another metric already holds.
        """
        self._metrics: dict[str, Metric] = {}
        for metric in metrics:
            self.register(metric)

    def register(self, metric: Metric) -> None:
        """Add one metric.

        Args:
            metric: The metric to add.

        Raises:
            MetricRegistrationError: If the metric declares no identifier, its
                namespace is not one of the declared families, or another metric
                already claims the identifier. Refused rather than resolved by
                registration order: a metric identifier is what a stored row, a
                report column and a caller's selection all name, and two meanings
                for one identifier makes every one of those unsound.
        """
        metric_id = metric.metric_id
        if not metric_id:
            message = "a metric must declare a stable identifier"
            raise MetricRegistrationError(message, context={"metric": type(metric).__name__})
        namespace, _, leaf = metric_id.partition(".")
        if namespace not in METRIC_NAMESPACES or not leaf:
            message = "a metric identifier must be 'namespace.name' with a declared namespace"
            raise MetricRegistrationError(
                message,
                context={"metric_id": metric_id, "namespaces": sorted(METRIC_NAMESPACES)},
            )
        existing = self._metrics.get(metric_id)
        if existing is not None:
            message = "two metrics claim the same identifier"
            raise MetricRegistrationError(
                message,
                context={
                    "metric_id": metric_id,
                    "registered": type(existing).__name__,
                    "offered": type(metric).__name__,
                },
            )
        self._metrics[metric_id] = metric

    def __len__(self) -> int:
        """Return how many metrics the registry holds."""
        return len(self._metrics)

    def __contains__(self, metric_id: str) -> bool:
        """Return whether the registry holds a metric."""
        return metric_id in self._metrics

    def __iter__(self) -> Iterator[Metric]:
        """Iterate the metrics in identifier order.

        Returns:
            An iterator in sorted identifier order rather than registration order,
            so the set a run computed is a property of the registry's contents and
            not of the order somebody imported them.
        """
        return iter(self.ordered())

    def ordered(self) -> tuple[Metric, ...]:
        """Return every metric, in identifier order."""
        return tuple(self._metrics[key] for key in sorted(self._metrics))

    def ids(self) -> tuple[str, ...]:
        """Return every registered identifier, sorted."""
        return tuple(sorted(self._metrics))

    def get(self, metric_id: str) -> Metric | None:
        """Return one metric by identifier.

        Args:
            metric_id: The identifier.

        Returns:
            The metric, or ``None`` when nothing registers it.
        """
        return self._metrics.get(metric_id)

    def require(self, metric_id: str) -> Metric:
        """Return one metric, refusing an unknown identifier.

        Args:
            metric_id: The identifier.

        Returns:
            The metric.

        Raises:
            MetricNotFoundError: When nothing registers it. The context lists the
                registered identifiers in the same namespace, because a caller who
                typed ``risk.sharp`` wants to be shown ``risk.sharpe`` rather than
                all one hundred.
        """
        found = self._metrics.get(metric_id)
        if found is None:
            namespace, _, _ = metric_id.partition(".")
            message = "no metric is registered under that identifier"
            raise MetricNotFoundError(
                message,
                context={
                    "metric_id": metric_id,
                    "in_namespace": [
                        item for item in self.ids() if item.startswith(f"{namespace}.")
                    ],
                },
            )
        return found

    def select(self, metric_ids: Sequence[str] = ()) -> tuple[Metric, ...]:
        """Return the metrics a caller asked for, in identifier order.

        Args:
            metric_ids: The identifiers, in any order. Every registered metric
                when empty.

        Returns:
            The metrics, sorted by identifier and de-duplicated. Deterministic by
            construction, which is half of why two runs of one configuration
            produce the same result.

        Raises:
            MetricNotFoundError: If an identifier names nothing.
        """
        if not metric_ids:
            return self.ordered()
        wanted = sorted(set(metric_ids))
        return tuple(self.require(metric_id) for metric_id in wanted)

    def in_namespace(self, namespace: str) -> tuple[Metric, ...]:
        """Return every metric in one namespace, in identifier order.

        Args:
            namespace: The namespace, without the dot.

        Returns:
            The metrics.
        """
        return tuple(
            metric for metric in self.ordered() if metric.metric_id.startswith(f"{namespace}.")
        )

    def of_category(self, category: MetricCategory) -> tuple[Metric, ...]:
        """Return every metric in one category, in identifier order.

        Args:
            category: The category.

        Returns:
            The metrics.
        """
        return tuple(metric for metric in self.ordered() if metric.category is category)

    def specs(self) -> tuple[MetricSpec, ...]:
        """Return every metric's specification, in identifier order."""
        return tuple(metric.spec() for metric in self.ordered())

    def fingerprint(self) -> str:
        """Return a digest over every registered metric's definition.

        Returns:
            A hex digest over the contract version and every specification. A
            metric whose quantity changed changes its version, which changes this
            digest, which invalidates every cached result produced under the old
            definition.
        """
        return hash_value(
            {
                "contract": METRIC_CONTRACT_VERSION,
                "metrics": metric_set_fingerprint(self.specs()),
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the registry as a JSON-ready mapping.

        Returns:
            The contract version, the digest and every specification.
        """
        return {
            "contract_version": METRIC_CONTRACT_VERSION,
            "fingerprint": self.fingerprint(),
            "count": len(self),
            "metrics": [spec.describe() for spec in self.specs()],
        }

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"MetricRegistry(metrics={len(self)})"
