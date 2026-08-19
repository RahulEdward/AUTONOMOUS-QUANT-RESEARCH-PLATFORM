"""What a robustness run was asked to do, and under what policy.

A :class:`RobustnessConfig` is to a robustness result what a
:class:`~aqrp.statistics.config.StatisticsConfig` is to a performance result: the
recordable value that says how the numbers were produced. A report saying "Sharpe
degraded 34%" without saying which metrics were measured, under which
annualisation, against which degradation form and with which mask policy is a
claim nobody can reproduce.

**Every policy is here, and none of them is a verdict.** The metric set, the
Module 019 conventions those metrics are measured under, the degradation forms,
the mask policy, the trade reconstruction, whether an unusable scenario stops the
run. Thresholds live in a separate collection and are *empty by default*: this
module publishes no universal pass mark, because there is no Sharpe ratio that is
good for every strategy at every horizon and a default one would be quoted as
though there were.

**The metric set is named, and it is small by default.** Module 019 offers 137
metrics; measuring all of them across ninety scenarios is 12,330 numbers, most of
which nobody reads. The default is
:data:`DEFAULT_ROBUSTNESS_METRICS` - nine metrics that between them describe
return, risk, drawdown, trade economics and cost - and a caller who wants others
names them. The set reaches the identity, so two runs measuring different metrics
are never confused.

**Nothing here can be tuned against an outcome.** There is no field whose value
could be chosen to make a strategy pass. The thresholds are the only fields that
decide anything, they are supplied by the caller, and every one of them is
recorded on the result beside the value it judged - so a threshold chosen after
seeing the number is visible to anybody reading the report.

**It is deterministic and serialisable.** Every field is a value; the metric
identifiers and the degradation forms are held sorted so two configurations built
in different orders fingerprint identically; nothing is a callable, a live engine
or a clock.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Final

from aqrp.robustness.enums import DegradationForm, MaskPolicy, TradeReconstruction
from aqrp.robustness.errors import RobustnessConfigError
from aqrp.statistics.config import StatisticsConfig
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Sequence

    from aqrp.robustness.thresholds import ThresholdRule

__all__ = [
    "CONFIG_ID_PREFIX",
    "DEFAULT_DEGRADATION_FORMS",
    "DEFAULT_ROBUSTNESS_METRICS",
    "RobustnessConfig",
]

#: Prefix on every robustness configuration identifier.
CONFIG_ID_PREFIX: Final[str] = "rc-"

#: The metrics a robustness run measures unless a caller names others.
#:
#: Nine, chosen to span the families a fragility question actually turns on rather
#: than to be comprehensive: two return metrics, two risk-adjusted ratios, the
#: drawdown, three trade statistics and the cost total. A caller who wants the
#: other 128 names them, and the set they named reaches the identity.
#:
#: Note what is *not* here: no metric is marked primary, none is weighted, and the
#: order is the identifier order Module 019 returns. A "headline" metric would be
#: the first step towards a ranking, which this module's boundary forbids.
DEFAULT_ROBUSTNESS_METRICS: Final[tuple[str, ...]] = (
    "cost.total",
    "drawdown.maximum",
    "return.cagr",
    "return.cumulative",
    "risk.sharpe",
    "risk.sortino",
    "trade.count",
    "trade.expectancy",
    "trade.profit_factor",
)

#: The degradation forms computed unless a caller names others. Absolute and
#: percentage: the first is always defined when both values are, the second is
#: what a reader quotes. The ratio form is available and off, because a ratio
#: through zero is undefined more often than it is useful.
DEFAULT_DEGRADATION_FORMS: Final[tuple[DegradationForm, ...]] = (
    DegradationForm.ABSOLUTE,
    DegradationForm.PERCENTAGE,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class RobustnessConfig:
    """Every policy that decides what a robustness number means.

    Attributes:
        metrics: Which Module 019 metrics to measure on every scenario, by
            identifier. :data:`DEFAULT_ROBUSTNESS_METRICS` when empty.
        statistics: The Module 019 conventions those metrics are measured under.
            The same configuration for the baseline and for every scenario - a
            comparison between two numbers annualised differently is not a
            comparison.
        degradation_forms: Which comparisons against the reference to compute.
        mask_policy: What happens to the return that spans a gap in a masked view.
            Recorded rather than assumed, and identical for every masked scenario
            in one run.
        trade_reconstruction: How a curve is rebuilt when a scenario changes which
            trades are counted.
        thresholds: Explicit pass/fail rules. **Empty by default.** This module
            publishes no universal pass mark.
        raise_on_scenario_error: Propagate an exception raised inside a
            perturbation instead of recording a ``FAILED`` scenario.
        include_baseline_scenario: Add an identity scenario to every result, so a
            reader sees the unperturbed numbers in the same table and in the same
            units as everything they are being compared with.
        warn_on_undeclared_provenance: Note in the result's warnings that a
            scenario did not say where it came from. On by default: a robustness
            report whose scenarios might have been chosen after seeing the
            performance, and does not say, is the failure mode this module exists
            to make visible.

    Example:
        >>> config = RobustnessConfig()
        >>> config.config_id.startswith("rc-")
        True
        >>> len(config.metric_set)
        9
        >>> config.thresholds
        ()
        >>> RobustnessConfig().config_id == config.config_id
        True
    """

    metrics: tuple[str, ...] = ()
    statistics: StatisticsConfig = field(default_factory=StatisticsConfig)
    degradation_forms: tuple[DegradationForm, ...] = DEFAULT_DEGRADATION_FORMS
    mask_policy: MaskPolicy = MaskPolicy.DROP_SPANNING
    trade_reconstruction: TradeReconstruction = TradeReconstruction.NET_PNL_PATH
    thresholds: tuple[ThresholdRule, ...] = ()
    raise_on_scenario_error: bool = False
    include_baseline_scenario: bool = True
    warn_on_undeclared_provenance: bool = True

    def __post_init__(self) -> None:
        """Normalise the selections and refuse a configuration that cannot resolve.

        The metric identifiers and the degradation forms are held sorted and
        de-duplicated, so a configuration that asked for the same three metrics in
        a different order fingerprints identically and shares a cache entry.

        Raises:
            RobustnessConfigError: If the degradation forms are empty. A run that
                computed no comparison would produce a table of scenario values
                with nothing to read them against, which is a performance report
                with extra steps rather than a robustness analysis.
        """
        object.__setattr__(self, "metrics", tuple(sorted(set(self.metrics))))
        forms = tuple(sorted(set(self.degradation_forms), key=lambda item: item.value))
        if not forms:
            message = "a robustness run must compute at least one degradation form"
            raise RobustnessConfigError(
                message, context={"available": [item.value for item in DegradationForm]}
            )
        object.__setattr__(self, "degradation_forms", forms)
        object.__setattr__(
            self,
            "thresholds",
            tuple(sorted(self.thresholds, key=lambda rule: rule.sort_key())),
        )

    @classmethod
    def of(cls, **overrides: Any) -> RobustnessConfig:
        """Build a configuration, refusing a setting the model does not hold.

        Args:
            **overrides: Any field of the configuration.

        Returns:
            The configuration.

        Raises:
            RobustnessConfigError: If an override names a field the configuration
                does not hold - a typo in a field name would otherwise be a policy
                that silently did nothing.

        Example:
            >>> RobustnessConfig.of(include_baseline_scenario=False).include_baseline_scenario
            False
        """
        permitted = {
            "metrics",
            "statistics",
            "degradation_forms",
            "mask_policy",
            "trade_reconstruction",
            "thresholds",
            "raise_on_scenario_error",
            "include_baseline_scenario",
            "warn_on_undeclared_provenance",
        }
        unknown = sorted(set(overrides) - permitted)
        if unknown:
            message = "a robustness configuration holds no such policy"
            raise RobustnessConfigError(
                message, context={"settings": unknown, "available": sorted(permitted)}
            )
        return cls(**overrides)

    @property
    def metric_set(self) -> tuple[str, ...]:
        """Return the metrics that will actually be measured.

        Returns:
            The caller's selection, or :data:`DEFAULT_ROBUSTNESS_METRICS` when
            they named none. Resolved here rather than at the call site, so that
            the identity, the cache key and the report all agree about which set
            a run used.
        """
        return self.metrics or DEFAULT_ROBUSTNESS_METRICS

    def with_metrics(self, *metric_ids: str) -> RobustnessConfig:
        """Return a copy measuring a different metric set.

        Args:
            *metric_ids: The Module 019 identifiers.

        Returns:
            A new configuration; this one is unchanged.
        """
        return replace(self, metrics=tuple(metric_ids))

    def with_statistics(self, statistics: StatisticsConfig) -> RobustnessConfig:
        """Return a copy measuring under different Module 019 conventions.

        Args:
            statistics: The conventions.

        Returns:
            A new configuration; this one is unchanged.
        """
        return replace(self, statistics=statistics)

    def with_thresholds(self, thresholds: Sequence[ThresholdRule]) -> RobustnessConfig:
        """Return a copy carrying explicit pass/fail rules.

        Args:
            thresholds: The rules. Every one of them is recorded on the result
                beside the value it judged, so a rule chosen after seeing the
                number is visible to anybody reading the report.

        Returns:
            A new configuration; this one is unchanged.
        """
        return replace(self, thresholds=tuple(thresholds))

    @property
    def has_thresholds(self) -> bool:
        """Return whether any explicit pass/fail rule was supplied."""
        return bool(self.thresholds)

    @property
    def config_id(self) -> str:
        """Return the configuration's deterministic identifier.

        Returns:
            The fingerprint under the ``rc-`` prefix. Two configurations that
            would produce the same analysis share it, whoever built them and in
            whatever order.
        """
        return f"{CONFIG_ID_PREFIX}{self.fingerprint()}"

    def fingerprint(self) -> str:
        """Return a content digest over every policy.

        Returns:
            A hex digest. Reaches the result identity and the cache key, so a run
            under different thresholds is never served a run under these.
        """
        return hash_value(self.describe())

    def describe(self) -> dict[str, Any]:
        """Return the configuration as a JSON-ready mapping.

        Returns:
            Every policy, so a stored result records how its numbers were produced
            rather than only what they were.
        """
        return {
            "metrics": list(self.metric_set),
            "statistics": self.statistics.describe(),
            "degradation_forms": [item.value for item in self.degradation_forms],
            "mask_policy": self.mask_policy.value,
            "trade_reconstruction": self.trade_reconstruction.value,
            "thresholds": [rule.describe() for rule in self.thresholds],
            "raise_on_scenario_error": self.raise_on_scenario_error,
            "include_baseline_scenario": self.include_baseline_scenario,
            "warn_on_undeclared_provenance": self.warn_on_undeclared_provenance,
        }

    def lines(self) -> tuple[str, ...]:
        """Return the configuration as human-readable lines.

        Returns:
            One line per policy, plus the threshold count. The thresholds are
            always rendered - including as ``none`` - because "this report applied
            no pass mark" is the single most important thing a reader can be told
            about a robustness table.
        """
        return (
            f"config         {self.config_id}",
            f"metrics        {len(self.metric_set)}: {', '.join(self.metric_set)}",
            f"statistics     {self.statistics.config_id}",
            f"degradation    {', '.join(item.value for item in self.degradation_forms)}",
            f"mask policy    {self.mask_policy.value}",
            f"reconstruction {self.trade_reconstruction.value}",
            f"thresholds     {len(self.thresholds) or 'none'}",
        )

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return (
            f"RobustnessConfig(metrics={len(self.metric_set)}, "
            f"thresholds={len(self.thresholds)}, config_id={self.config_id!r})"
        )
