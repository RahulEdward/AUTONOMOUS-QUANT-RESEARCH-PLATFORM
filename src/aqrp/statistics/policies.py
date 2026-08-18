"""The two conventions that decide what a risk-adjusted number means.

An annualised return and a Sharpe ratio are not measurements. They are
measurements *plus a convention*, and the convention moves the number by more
than most strategy differences do: the same hourly return series annualised at
252 rather than 6 048 reports a volatility 4.9 times too small and a Sharpe ratio
4.9 times too large. Nothing in the resulting number says which was used.

So this module holds both conventions as explicit, recordable values, and neither
has a usable default.

**Annualisation begins undeclared.** :class:`AnnualisationPolicy` starts at
:attr:`~aqrp.statistics.enums.AnnualisationBasis.UNDECLARED`, and while it is
there every annualised metric reports ``UNDEFINED`` with the reason "no
annualisation convention was declared". That is a refusal, not a gap. The named
constructors - :meth:`AnnualisationPolicy.per_year`,
:meth:`AnnualisationPolicy.trading_days`, :meth:`AnnualisationPolicy.calendar_days`,
:meth:`AnnualisationPolicy.hours_24_7`, :meth:`AnnualisationPolicy.calendar_time` -
exist so that choosing 252 is one short call that *names* 252, and never
something that happens because nobody chose.

**The risk-free rate begins at zero and says so.** :class:`RiskFreePolicy`
defaults to :attr:`~aqrp.statistics.enums.RiskFreeBasis.ZERO`, which is a
convention rather than an absence: the excess return is the return, the result
records that this is what was assumed, and a Sharpe ratio quoted without its rate
is one nobody can reproduce. A constant rate or a per-observation series is
supplied by the caller and is never fetched, inferred or defaulted from a
currency.

Both fingerprint, both serialise, and both reach the result's identity.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

import numpy as np

from aqrp.statistics.enums import AnnualisationBasis, Compounding, RateQuote, RiskFreeBasis
from aqrp.statistics.errors import StatisticsConfigError
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Sequence

    from numpy.typing import NDArray

__all__ = [
    "CALENDAR_DAYS_PER_YEAR",
    "HOURS_PER_YEAR_CONTINUOUS",
    "UNDECLARED_ANNUALISATION",
    "ZERO_RISK_FREE",
    "AnnualisationPolicy",
    "RiskFreePolicy",
]

#: The count a caller gets from :meth:`AnnualisationPolicy.calendar_days`. Named
#: here so that the number appears once, attached to the convention it belongs
#: to, rather than as a literal inside an estimator.
CALENDAR_DAYS_PER_YEAR: Final[float] = 365.0

#: The count a caller gets from :meth:`AnnualisationPolicy.hours_24_7`.
HOURS_PER_YEAR_CONTINUOUS: Final[float] = 8_760.0

#: Seconds in a day, used to turn an elapsed span into years under a declared
#: days-per-year figure.
_SECONDS_PER_DAY: Final[float] = 86_400.0


@dataclass(frozen=True, slots=True, kw_only=True)
class AnnualisationPolicy:
    """How a per-observation statistic is scaled to a year.

    Attributes:
        basis: Where the scale factor comes from. ``UNDECLARED`` until a caller
            names a convention, and while it is, every annualised metric is
            undefined.
        periods_per_year: How many observations make a year, under
            ``PERIODS_PER_YEAR``.
        days_per_year: How many days make a year, under ``CALENDAR_TIME``. Stated
            rather than assumed, because 365 and 365.25 are both defensible.
        compounding: How per-period returns combine into a horizon return.
        label: A short human name for the convention, carried into the result so
            a reader sees "252 trading days" rather than a bare number.

    Example:
        >>> AnnualisationPolicy().is_declared
        False
        >>> policy = AnnualisationPolicy.trading_days()
        >>> policy.periods_per_year
        252.0
        >>> policy.label
        '252 trading days per year'
        >>> round(policy.scale_volatility(0.01), 6)
        0.158745
    """

    basis: AnnualisationBasis = AnnualisationBasis.UNDECLARED
    periods_per_year: float = 0.0
    days_per_year: float = CALENDAR_DAYS_PER_YEAR
    compounding: Compounding = Compounding.GEOMETRIC
    label: str = ""

    def __post_init__(self) -> None:
        """Check that the declared basis carries the numbers it needs.

        Raises:
            StatisticsConfigError: If ``PERIODS_PER_YEAR`` was declared without a
                positive period count, or ``CALENDAR_TIME`` without a positive
                days-per-year figure. A basis whose scale factor is zero would
                annualise every statistic to zero, which is a plausible-looking
                answer and the worst possible failure mode.
        """
        if self.basis is AnnualisationBasis.PERIODS_PER_YEAR and self.periods_per_year <= 0:
            message = "an annualisation basis of periods-per-year needs a positive period count"
            raise StatisticsConfigError(
                message, context={"periods_per_year": self.periods_per_year}
            )
        if self.basis is AnnualisationBasis.CALENDAR_TIME and self.days_per_year <= 0:
            message = "an annualisation basis of calendar time needs a positive days-per-year"
            raise StatisticsConfigError(message, context={"days_per_year": self.days_per_year})
        if not self.label:
            object.__setattr__(self, "label", self._derive_label())

    def _derive_label(self) -> str:
        """Return a short human name for the declared convention.

        Returns:
            A phrase naming the basis and its number.
        """
        if self.basis is AnnualisationBasis.PERIODS_PER_YEAR:
            return f"{self.periods_per_year:g} periods per year"
        if self.basis is AnnualisationBasis.CALENDAR_TIME:
            return f"calendar time, {self.days_per_year:g} days per year"
        return "no annualisation convention declared"

    @classmethod
    def per_year(cls, periods: float, *, label: str = "", **overrides: Any) -> AnnualisationPolicy:
        """Declare a fixed number of observations per year.

        Args:
            periods: How many observations make a year.
            label: A human name for the convention; derived when omitted.
            **overrides: ``compounding``, for a caller who wants arithmetic
                combination.

        Returns:
            The policy.

        Example:
            >>> AnnualisationPolicy.per_year(52).periods_per_year
            52.0
        """
        return cls(
            basis=AnnualisationBasis.PERIODS_PER_YEAR,
            periods_per_year=float(periods),
            label=label,
            **overrides,
        )

    @classmethod
    def trading_days(cls, periods: float = 252.0) -> AnnualisationPolicy:
        """Declare the trading-day convention.

        Args:
            periods: Trading days per year; 252 unless a venue's calendar says
                otherwise.

        Returns:
            The policy, labelled so that the choice appears in the result rather
            than being inferred from the number.

        Example:
            >>> AnnualisationPolicy.trading_days().label
            '252 trading days per year'
        """
        return cls(
            basis=AnnualisationBasis.PERIODS_PER_YEAR,
            periods_per_year=float(periods),
            label=f"{periods:g} trading days per year",
        )

    @classmethod
    def calendar_days(cls, periods: float = CALENDAR_DAYS_PER_YEAR) -> AnnualisationPolicy:
        """Declare the calendar-day convention, for a daily series with no holidays.

        Args:
            periods: Calendar days per year.

        Returns:
            The policy.

        Example:
            >>> AnnualisationPolicy.calendar_days().periods_per_year
            365.0
        """
        return cls(
            basis=AnnualisationBasis.PERIODS_PER_YEAR,
            periods_per_year=float(periods),
            label=f"{periods:g} calendar days per year",
        )

    @classmethod
    def hours_24_7(cls, periods: float = HOURS_PER_YEAR_CONTINUOUS) -> AnnualisationPolicy:
        """Declare the continuous-market hourly convention.

        Args:
            periods: Hours per year.

        Returns:
            The policy, for a venue that never closes.

        Example:
            >>> AnnualisationPolicy.hours_24_7().periods_per_year
            8760.0
        """
        return cls(
            basis=AnnualisationBasis.PERIODS_PER_YEAR,
            periods_per_year=float(periods),
            label=f"{periods:g} hours per year, continuous market",
        )

    @classmethod
    def calendar_time(cls, *, days_per_year: float = CALENDAR_DAYS_PER_YEAR) -> AnnualisationPolicy:
        """Declare that the horizon comes from the elapsed wall-clock span.

        Args:
            days_per_year: How many days make a year.

        Returns:
            The policy. The observation count over the elapsed span implies the
            frequency, which is the right convention for an irregular series - one
            sampled at trade times, or one with a data outage in it - where a
            fixed period count would be a fiction.

        Example:
            >>> AnnualisationPolicy.calendar_time().basis.value
            'calendar_time'
        """
        return cls(
            basis=AnnualisationBasis.CALENDAR_TIME,
            days_per_year=float(days_per_year),
            label=f"calendar time, {days_per_year:g} days per year",
        )

    @property
    def is_declared(self) -> bool:
        """Return whether a convention was named.

        Returns:
            ``False`` while the basis is ``UNDECLARED``, which is what makes every
            annualised metric undefined.
        """
        return self.basis is not AnnualisationBasis.UNDECLARED

    def effective_periods_per_year(
        self,
        *,
        observations: int = 0,
        elapsed_seconds: float = 0.0,
    ) -> float | None:
        """Return how many observations the convention treats as a year.

        Args:
            observations: How many return observations the series holds. Used only
                under ``CALENDAR_TIME``.
            elapsed_seconds: The wall-clock span the observations cover. Used only
                under ``CALENDAR_TIME``.

        Returns:
            The period count, or ``None`` when the convention is undeclared or the
            elapsed span is not positive. ``None`` is what a metric turns into an
            ``UNDEFINED`` status with a reason.

        Example:
            >>> AnnualisationPolicy.trading_days().effective_periods_per_year()
            252.0
            >>> policy = AnnualisationPolicy.calendar_time()
            >>> policy.effective_periods_per_year(observations=365, elapsed_seconds=365 * 86400)
            365.0
        """
        if self.basis is AnnualisationBasis.PERIODS_PER_YEAR:
            return self.periods_per_year
        if self.basis is AnnualisationBasis.CALENDAR_TIME:
            years = self.years_from_seconds(elapsed_seconds)
            if years is None or observations <= 0:
                return None
            return observations / years
        return None

    def years_from_seconds(self, elapsed_seconds: float) -> float | None:
        """Return an elapsed span in years under the declared day count.

        Args:
            elapsed_seconds: The span.

        Returns:
            The span in years, or ``None`` when it is not positive - a run that
            covered no time has no annual rate, and inventing one by dividing by
            an epsilon produces a number in the millions.

        Example:
            >>> AnnualisationPolicy.calendar_days().years_from_seconds(86400 * 365)
            1.0
        """
        if elapsed_seconds <= 0 or self.days_per_year <= 0:
            return None
        return elapsed_seconds / (_SECONDS_PER_DAY * self.days_per_year)

    def scale_volatility(
        self, per_period: float, *, periods_per_year: float | None = None
    ) -> float:
        """Return a per-period dispersion scaled to a year.

        Args:
            per_period: The per-observation standard deviation.
            periods_per_year: The period count to use; the policy's own when
                omitted.

        Returns:
            ``per_period * sqrt(periods_per_year)``. The square-root rule assumes
            observations are serially uncorrelated; that assumption is stated in
            the definition of every metric that relies on it, and it is the
            reason an annualised volatility over autocorrelated returns is
            understated.

        Raises:
            StatisticsConfigError: If no period count is available, which means a
                caller reached this without checking :attr:`is_declared`.

        Example:
            >>> round(AnnualisationPolicy.trading_days().scale_volatility(0.01), 6)
            0.158745
        """
        count = periods_per_year if periods_per_year is not None else self.periods_per_year
        if count <= 0:
            message = "cannot annualise without a declared period count"
            raise StatisticsConfigError(message, context={"basis": self.basis.value})
        return per_period * math.sqrt(count)

    def describe(self) -> dict[str, Any]:
        """Return the policy as a JSON-ready mapping.

        Returns:
            Every field, so that a stored result records the convention alongside
            the numbers it produced.
        """
        return {
            "basis": self.basis.value,
            "periods_per_year": self.periods_per_year,
            "days_per_year": self.days_per_year,
            "compounding": self.compounding.value,
            "label": self.label,
        }

    def fingerprint(self) -> str:
        """Return a content digest of the convention.

        Returns:
            A hex digest over every field.
        """
        return hash_value(self.describe())

    def __str__(self) -> str:
        """Return the convention's human label."""
        return self.label


@dataclass(frozen=True, slots=True, kw_only=True)
class RiskFreePolicy:
    """The rate an excess return is measured against.

    Attributes:
        basis: Zero, a constant, or a supplied series.
        rate: The constant rate, under ``CONSTANT``.
        series: One rate per return observation, under ``SERIES``.
        quote: Whether ``rate`` and ``series`` are quoted per year or per
            observation.
        label: A short human name, carried into the result.

    Example:
        >>> RiskFreePolicy().basis.value
        'zero'
        >>> policy = RiskFreePolicy.constant(0.04)
        >>> policy.label
        '4% per year'
        >>> policy.per_period(periods_per_year=252, observations=2).round(8).tolist()
        [0.00015565, 0.00015565]
    """

    basis: RiskFreeBasis = RiskFreeBasis.ZERO
    rate: float = 0.0
    series: tuple[float, ...] = ()
    quote: RateQuote = RateQuote.ANNUAL
    label: str = ""

    def __post_init__(self) -> None:
        """Check the basis carries what it needs and derive a label.

        Raises:
            StatisticsConfigError: If ``SERIES`` was declared with no values, or
                if a rate is not finite. An empty series would silently become a
                zero rate under any implementation that tolerated it.
        """
        if self.basis is RiskFreeBasis.SERIES and not self.series:
            message = "a risk-free basis of series needs at least one rate"
            raise StatisticsConfigError(message, context={"basis": self.basis.value})
        if not math.isfinite(self.rate):
            message = "a risk-free rate must be finite"
            raise StatisticsConfigError(message, context={"rate": self.rate})
        if any(not math.isfinite(value) for value in self.series):
            message = "every risk-free rate in a series must be finite"
            raise StatisticsConfigError(message, context={"length": len(self.series)})
        if not self.label:
            object.__setattr__(self, "label", self._derive_label())

    def _derive_label(self) -> str:
        """Return a short human name for the declared rate.

        Returns:
            A phrase naming the basis, the number and the quotation horizon.
        """
        horizon = "per year" if self.quote is RateQuote.ANNUAL else "per observation"
        if self.basis is RiskFreeBasis.CONSTANT:
            return f"{self.rate * 100:g}% {horizon}"
        if self.basis is RiskFreeBasis.SERIES:
            return f"{len(self.series)} supplied rates, {horizon}"
        return "zero risk-free rate"

    @classmethod
    def zero(cls) -> RiskFreePolicy:
        """Declare a zero risk-free rate.

        Returns:
            The policy. Explicit rather than absent: the result records that the
            excess return is the return, so a reader knows the assumption was made
            rather than forgotten.

        Example:
            >>> RiskFreePolicy.zero().label
            'zero risk-free rate'
        """
        return cls(basis=RiskFreeBasis.ZERO)

    @classmethod
    def constant(cls, rate: float, *, quote: RateQuote = RateQuote.ANNUAL) -> RiskFreePolicy:
        """Declare one rate for the whole horizon.

        Args:
            rate: The rate, as a fraction.
            quote: Whether it is quoted per year or per observation.

        Returns:
            The policy.

        Example:
            >>> RiskFreePolicy.constant(0.02).rate
            0.02
        """
        return cls(basis=RiskFreeBasis.CONSTANT, rate=float(rate), quote=quote)

    @classmethod
    def from_series(
        cls,
        rates: Sequence[float],
        *,
        quote: RateQuote = RateQuote.PER_PERIOD,
    ) -> RiskFreePolicy:
        """Declare a rate per return observation.

        Args:
            rates: One rate per observation, in chronological order.
            quote: Whether the rates are quoted per year or per observation.
                Per observation by default, which is what a bill series resampled
                to the return frequency already is.

        Returns:
            The policy.

        Example:
            >>> RiskFreePolicy.from_series([0.0001, 0.0002]).basis.value
            'series'
        """
        return cls(
            basis=RiskFreeBasis.SERIES,
            series=tuple(float(rate) for rate in rates),
            quote=quote,
        )

    @property
    def is_zero(self) -> bool:
        """Return whether the policy contributes nothing to an excess return."""
        return self.basis is RiskFreeBasis.ZERO

    def per_period(
        self,
        *,
        periods_per_year: float | None,
        observations: int,
    ) -> NDArray[np.float64] | None:
        """Return the per-observation rate, aligned to the return series.

        Args:
            periods_per_year: The declared period count, needed only to
                de-annualise an annually quoted rate.
            observations: How many return observations the rate must cover.

        Returns:
            An array of length ``observations``, or ``None`` when the rate cannot
            be resolved: an annual quote with no declared convention to
            de-annualise it, or a supplied series of the wrong length. ``None``
            makes every metric that needs an excess return ``UNDEFINED`` with a
            reason, which is the honest outcome - a Sharpe ratio computed against
            a rate that had to be guessed is not a Sharpe ratio.

        Example:
            >>> RiskFreePolicy.zero().per_period(periods_per_year=252, observations=3).tolist()
            [0.0, 0.0, 0.0]
            >>> RiskFreePolicy.constant(0.05).per_period(
            ...     periods_per_year=None, observations=3
            ... ) is None
            True
        """
        if observations < 0:
            return None
        if self.basis is RiskFreeBasis.ZERO:
            return np.zeros(observations, dtype=np.float64)
        if self.basis is RiskFreeBasis.CONSTANT:
            resolved = self._de_annualise(self.rate, periods_per_year)
            if resolved is None:
                return None
            return np.full(observations, resolved, dtype=np.float64)
        return self._resolved_series(periods_per_year, observations)

    def _resolved_series(
        self,
        periods_per_year: float | None,
        observations: int,
    ) -> NDArray[np.float64] | None:
        """Return a supplied rate series, de-annualised where it was quoted annually.

        Args:
            periods_per_year: The declared period count.
            observations: How many return observations the series must cover.

        Returns:
            The array, or ``None`` when the series does not align one-to-one with
            the returns or an annual quote cannot be converted.
        """
        if len(self.series) != observations:
            return None
        raw = np.asarray(self.series, dtype=np.float64)
        if self.quote is RateQuote.PER_PERIOD:
            return raw
        if periods_per_year is None or periods_per_year <= 0:
            return None
        return np.expm1(np.log1p(raw) / periods_per_year)

    def _de_annualise(self, rate: float, periods_per_year: float | None) -> float | None:
        """Return an annually quoted rate as a per-observation rate.

        Args:
            rate: The rate as quoted.
            periods_per_year: The declared period count.

        Returns:
            The per-observation rate, or ``None`` when an annual quote cannot be
            converted. The conversion is geometric - ``(1 + r)^(1/n) - 1`` - to
            match the geometric compounding the return statistics use; dividing by
            ``n`` would put a systematic wedge between the return and the rate it
            is measured against.
        """
        if self.quote is RateQuote.PER_PERIOD:
            return rate
        if periods_per_year is None or periods_per_year <= 0:
            return None
        if rate <= -1.0:
            return None
        return float(np.expm1(np.log1p(rate) / periods_per_year))

    def describe(self) -> dict[str, Any]:
        """Return the policy as a JSON-ready mapping.

        Returns:
            Every field. The series is included in full, because a Sharpe ratio
            whose rate series is not recorded cannot be reproduced.
        """
        return {
            "basis": self.basis.value,
            "rate": self.rate,
            "series_length": len(self.series),
            "series_digest": hash_value(list(self.series)) if self.series else "",
            "quote": self.quote.value,
            "label": self.label,
        }

    def fingerprint(self) -> str:
        """Return a content digest of the rate policy.

        Returns:
            A hex digest over the basis, the rate, the whole series and the quote.
        """
        return hash_value(
            {
                "basis": self.basis.value,
                "rate": self.rate,
                "series": list(self.series),
                "quote": self.quote.value,
            }
        )

    def __str__(self) -> str:
        """Return the rate's human label."""
        return self.label


#: A policy that declares nothing, used as the default everywhere. Held as a
#: module constant rather than constructed per call so that two configurations
#: built independently fingerprint identically.
UNDECLARED_ANNUALISATION: Final[AnnualisationPolicy] = AnnualisationPolicy()

#: A zero rate, explicitly declared.
ZERO_RISK_FREE: Final[RiskFreePolicy] = RiskFreePolicy()
