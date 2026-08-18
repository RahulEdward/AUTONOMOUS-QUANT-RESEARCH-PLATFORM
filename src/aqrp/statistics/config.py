"""What a statistics run was asked to measure, and under what conventions.

A :class:`StatisticsConfig` is to a performance result what a
:class:`~aqrp.validation.config.ValidationConfig` is to a validation report: the
recordable value that says how the numbers were produced. A report quoting a
Sharpe ratio of 1.8 without saying what annualisation, what risk-free rate, what
divisor and what treatment of a zero denominator produced it is a claim nobody can
reproduce and everybody repeats.

**Every convention is here, and none of them has a silent default.** The
annualisation policy begins undeclared. The risk-free policy begins at zero and
says so. The variance divisor, the downside threshold, the Omega threshold, the
tail confidence level, the quantile levels and the zero-denominator policy are all
fields, all fingerprinted, and all rendered into the result.

**Deviations are named, never implied.** There is no "lenient" flag that quietly
changes three estimators. Turning an infinity on means setting
:attr:`~aqrp.statistics.enums.UndefinedPolicy.INFINITE` by name, which means the
result records that it was set and a reviewer can ask why.

**It is deterministic and serialisable.** Every field is a value; the quantile
levels are held as a sorted tuple so two configurations built in different orders
fingerprint identically; nothing is a callable, a live engine or a clock. That is
what lets a result identity be derived from the configuration alone, and what lets
a cache key be trusted.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import Any, Final

from aqrp.statistics.enums import (
    AnnualisationBasis,
    EquityPolicy,
    NonFinitePolicy,
    UndefinedPolicy,
)
from aqrp.statistics.errors import StatisticsConfigError
from aqrp.statistics.policies import AnnualisationPolicy, RiskFreePolicy
from aqrp.utils.hashing import hash_value

__all__ = ["CONFIG_ID_PREFIX", "DEFAULT_QUANTILES", "StatisticsConfig"]

#: Prefix on every statistics configuration identifier, so that one appearing in a
#: log line or a database column is recognisable without its column name.
CONFIG_ID_PREFIX: Final[str] = "sc-"

#: The quantile levels a distribution summary reports unless a caller names others.
#: Five levels rather than three: the 5th and 95th are what a tail measure is read
#: against, and the quartiles are what a reader compares the median to.
DEFAULT_QUANTILES: Final[tuple[float, ...]] = (0.05, 0.25, 0.50, 0.75, 0.95)


@dataclass(frozen=True, slots=True, kw_only=True)
class StatisticsConfig:
    """Every convention that decides what a performance number means.

    Attributes:
        annualisation: How a per-observation statistic is scaled to a year.
            Undeclared by default, which makes every annualised metric undefined
            until a caller names a convention.
        risk_free: The rate an excess return is measured against. Zero by default,
            recorded rather than assumed.
        sample_variance: Divide variances by ``n - 1`` rather than ``n``. The
            default: a backtest's returns are a sample of the process that
            produced them.
        downside_threshold: The minimum acceptable return per observation, for the
            downside deviation and the Sortino ratio. Zero by default, which is
            the common convention and not the only defensible one.
        omega_threshold: The return level an Omega ratio is taken about.
        tail_confidence: The confidence level for value at risk and conditional
            value at risk.
        quantiles: The levels a distribution summary reports, sorted.
        excess_kurtosis: Report kurtosis with three subtracted, so a normal sample
            reads about zero. Recorded because "kurtosis 3" and "excess kurtosis 0"
            describe the same sample and a reader must know which was meant.
        zero_denominator: What a ratio produces when its denominator is zero.
        non_finite: What happens when an observation is ``nan`` or infinite.
        equity: What happens when equity reaches zero or goes negative.
        confidence_level: The level for the optional standard-error intervals.
        with_uncertainty: Compute standard errors and intervals where an estimator
            supports them. Off by default: an interval is an extra claim, and a
            report that always carries one invites the significance test this
            module refuses to perform.
        raise_on_metric_error: Propagate an exception raised inside a metric
            instead of converting it into an undefined value.

    Example:
        >>> config = StatisticsConfig()
        >>> config.annualisation.is_declared
        False
        >>> config.config_id.startswith("sc-")
        True
        >>> annual = config.with_annualisation(AnnualisationPolicy.trading_days())
        >>> annual.config_id == config.config_id
        False
        >>> StatisticsConfig().config_id == config.config_id
        True
    """

    annualisation: AnnualisationPolicy = field(default_factory=AnnualisationPolicy)
    risk_free: RiskFreePolicy = field(default_factory=RiskFreePolicy)
    sample_variance: bool = True
    downside_threshold: float = 0.0
    omega_threshold: float = 0.0
    tail_confidence: float = 0.95
    quantiles: tuple[float, ...] = DEFAULT_QUANTILES
    excess_kurtosis: bool = True
    zero_denominator: UndefinedPolicy = UndefinedPolicy.UNDEFINED
    non_finite: NonFinitePolicy = NonFinitePolicy.UNDEFINED
    equity: EquityPolicy = EquityPolicy.TRUNCATE
    confidence_level: float = 0.95
    with_uncertainty: bool = False
    raise_on_metric_error: bool = False

    def __post_init__(self) -> None:
        """Normalise the quantile levels and check every bounded field.

        Raises:
            StatisticsConfigError: If a quantile level falls outside ``[0, 1]``, a
                confidence level falls outside ``(0, 1)``, or a threshold is not
                finite. Raised at construction, because a configuration reaches the
                result's identity and one that cannot be resolved would produce a
                report claiming to have measured something under a convention that
                does not exist.
        """
        levels = tuple(sorted({float(level) for level in self.quantiles}))
        object.__setattr__(self, "quantiles", levels)
        outside = [level for level in levels if not 0.0 <= level <= 1.0]
        if outside:
            message = "every quantile level must lie in [0, 1]"
            raise StatisticsConfigError(message, context={"levels": outside})
        for name, value in (
            ("tail_confidence", self.tail_confidence),
            ("confidence_level", self.confidence_level),
        ):
            if not 0.0 < value < 1.0:
                message = "a confidence level must lie strictly inside (0, 1)"
                raise StatisticsConfigError(message, context={"field": name, "value": value})
        for name, value in (
            ("downside_threshold", self.downside_threshold),
            ("omega_threshold", self.omega_threshold),
        ):
            if not math.isfinite(value):
                message = "a threshold must be finite"
                raise StatisticsConfigError(message, context={"field": name, "value": value})

    @classmethod
    def of(cls, **overrides: Any) -> StatisticsConfig:
        """Build a configuration, refusing a setting the model does not hold.

        Args:
            **overrides: Any field of the configuration.

        Returns:
            The configuration.

        Raises:
            StatisticsConfigError: If an override names a field the configuration
                does not hold - a typo in a field name would otherwise be a
                convention that silently did nothing.

        Example:
            >>> StatisticsConfig.of(sample_variance=False).sample_variance
            False
        """
        permitted = {
            "annualisation",
            "risk_free",
            "sample_variance",
            "downside_threshold",
            "omega_threshold",
            "tail_confidence",
            "quantiles",
            "excess_kurtosis",
            "zero_denominator",
            "non_finite",
            "equity",
            "confidence_level",
            "with_uncertainty",
            "raise_on_metric_error",
        }
        unknown = sorted(set(overrides) - permitted)
        if unknown:
            message = "a statistics configuration holds no such convention"
            raise StatisticsConfigError(
                message, context={"settings": unknown, "available": sorted(permitted)}
            )
        return cls(**overrides)

    def with_annualisation(self, policy: AnnualisationPolicy) -> StatisticsConfig:
        """Return a copy that declares an annualisation convention.

        Args:
            policy: The convention.

        Returns:
            A new configuration; this one is unchanged.

        Example:
            >>> base = StatisticsConfig()
            >>> base.with_annualisation(AnnualisationPolicy.trading_days()).is_annualised
            True
            >>> base.is_annualised
            False
        """
        return replace(self, annualisation=policy)

    def with_risk_free(self, policy: RiskFreePolicy) -> StatisticsConfig:
        """Return a copy that declares a risk-free rate.

        Args:
            policy: The rate.

        Returns:
            A new configuration; this one is unchanged.
        """
        return replace(self, risk_free=policy)

    @property
    def is_annualised(self) -> bool:
        """Return whether an annualisation convention was declared."""
        return self.annualisation.is_declared

    @property
    def config_id(self) -> str:
        """Return the configuration's deterministic identifier.

        Returns:
            The fingerprint under the ``sc-`` prefix. Two configurations that would
            produce the same numbers share it, whoever built them and in whatever
            order.
        """
        return f"{CONFIG_ID_PREFIX}{self.fingerprint()}"

    def fingerprint(self) -> str:
        """Return a content digest over every convention.

        Returns:
            A hex digest. Reaches the result identity and the cache key, so a run
            under a different annualisation is never served a run under this one.
        """
        return hash_value(self.describe())

    def describe(self) -> dict[str, Any]:
        """Return the configuration as a JSON-ready mapping.

        Returns:
            Every convention, so a stored result records how its numbers were
            produced rather than only what they were.
        """
        return {
            "annualisation": self.annualisation.describe(),
            "risk_free": self.risk_free.describe(),
            "sample_variance": self.sample_variance,
            "downside_threshold": self.downside_threshold,
            "omega_threshold": self.omega_threshold,
            "tail_confidence": self.tail_confidence,
            "quantiles": list(self.quantiles),
            "excess_kurtosis": self.excess_kurtosis,
            "zero_denominator": self.zero_denominator.value,
            "non_finite": self.non_finite.value,
            "equity": self.equity.value,
            "confidence_level": self.confidence_level,
            "with_uncertainty": self.with_uncertainty,
            "raise_on_metric_error": self.raise_on_metric_error,
        }

    def lines(self) -> tuple[str, ...]:
        """Return the conventions as human-readable lines.

        Returns:
            One line per convention that a reader must know to interpret the
            numbers. Deliberately short: this is the header of a report, not its
            appendix.
        """
        return (
            f"annualisation   {self.annualisation.label}",
            f"risk-free rate  {self.risk_free.label}",
            f"variance        {'sample (n-1)' if self.sample_variance else 'population (n)'}",
            f"downside        below {self.downside_threshold:g} per observation",
            f"tail            {self.tail_confidence:.0%} confidence",
            f"zero divisor    {self.zero_denominator.value}",
            f"non-finite      {self.non_finite.value}",
            f"equity <= 0     {self.equity.value}",
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        basis = (
            self.annualisation.label
            if self.annualisation.basis is not AnnualisationBasis.UNDECLARED
            else "unannualised"
        )
        return f"{self.config_id} ({basis}, {self.risk_free.label})"
