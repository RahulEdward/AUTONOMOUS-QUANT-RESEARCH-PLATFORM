"""Expressing a multi-currency book in one currency, or admitting it cannot.

A portfolio holding an instrument quoted in EUR and an instrument quoted in JPY
has no equity until somebody says what a euro is worth. Module 013 does not
address this - every figure it produces is in the quote currency, and a
single-instrument backtest never notices. A portfolio does notice, and the two
wrong answers are equally available: add the numbers as though they were the
same currency, or invent a rate.

This module does neither. A conversion either succeeds and records the rate it
used, or fails and says which instrument it could not value. The failure is a
:class:`Conversion` with ``available=False``, not an exception, so a snapshot can
report *how much* of a book is unvaluable rather than refusing to exist.

**Rates are read as of an instant, and the instant is the portfolio's.** A rate
source is asked for the rate at time *T* and must not return one from *T + 1*.
Sources here are static or historical-by-timestamp for that reason; a source
that interpolated across its whole series would be a look-ahead channel that no
test of the portfolio engine would catch.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from aqrp.portfolio.enums import MissingRatePolicy
from aqrp.portfolio.errors import RiskConfigurationError, ValuationUnavailableError

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from datetime import datetime

__all__ = [
    "Conversion",
    "HistoricalRates",
    "RateSource",
    "StaticRates",
    "Valuation",
]


@runtime_checkable
class RateSource(Protocol):
    """Supplies the rate converting one currency into another.

    Declared here, by the module that consumes it, for the reason
    `ADR-0018 <../../../docs/adr/0018-the-engine-declares-the-protocols-it-consumes.md>`_
    gives: the implementations that matter live above or beside this layer, and
    ``aqrp.ports`` is the infrastructure inversion point rather than a home for
    every abstraction.
    """

    @property
    def name(self) -> str:
        """Return a short identifier, recorded in the portfolio's record."""
        ...

    def rate(self, *, base: str, quote: str, at: datetime) -> float | None:
        """Return how many units of ``quote`` one unit of ``base`` buys.

        Args:
            base: The currency being converted from.
            quote: The currency being converted into.
            at: The instant the rate is wanted for. A source must not return a
                rate observed after this instant.

        Returns:
            The rate, or ``None`` when the source has none. ``None`` is the
            honest answer and is handled; a fabricated ``1.0`` is not
            distinguishable from a real one downstream.
        """
        ...

    def fingerprint(self) -> dict[str, object]:
        """Return the source's identity and parameters."""
        ...


@dataclass(frozen=True, slots=True, kw_only=True)
class Conversion:
    """The result of converting one amount into the account currency.

    Attributes:
        amount: The converted amount, ``0.0`` when unavailable.
        rate: The rate applied, ``0.0`` when unavailable.
        available: Whether the conversion succeeded.
        assumed: Whether the rate was assumed rather than sourced - true only
            under :attr:`~aqrp.portfolio.enums.MissingRatePolicy.ASSUME_PARITY`.
        base: The currency converted from.
        quote: The currency converted into.

    Example:
        >>> Conversion(amount=110.0, rate=1.1, available=True, base="EUR", quote="USD").amount
        110.0
        >>> Conversion.unavailable(base="JPY", quote="USD").available
        False
    """

    amount: float = 0.0
    rate: float = 0.0
    available: bool = False
    assumed: bool = False
    base: str = ""
    quote: str = ""

    @classmethod
    def unavailable(cls, *, base: str, quote: str) -> Conversion:
        """Return the result meaning "this cannot be valued".

        Args:
            base: The currency that could not be converted.
            quote: The account currency.

        Returns:
            An unavailable conversion.
        """
        return cls(base=base, quote=quote)

    @classmethod
    def identity(cls, amount: float, *, currency: str) -> Conversion:
        """Return the result of converting a currency into itself.

        Args:
            amount: The amount.
            currency: The currency, which is also the account currency.

        Returns:
            The amount, unchanged, at a rate of one. Not a special case in the
            arithmetic - it is a special case in the *record*, because a
            same-currency portfolio should never appear to have consulted a rate
            source it does not have.
        """
        return cls(amount=amount, rate=1.0, available=True, base=currency, quote=currency)


@dataclass(frozen=True, slots=True)
class StaticRates:
    """A fixed table of rates, constant across the whole run.

    What a single-currency study uses when one instrument happens to settle
    elsewhere, and what a test uses when the rate is not the subject. A run that
    used this over a decade of data is assuming a decade of fixed exchange
    rates, which the fingerprint records so a reader can see the assumption.

    Attributes:
        rates: ``(base, quote)`` to rate. Reverses are derived, so declaring
            ``("EUR", "USD"): 1.1`` also answers ``("USD", "EUR")``.

    Example:
        >>> from datetime import UTC, datetime
        >>> source = StaticRates({("EUR", "USD"): 1.25})
        >>> source.rate(base="EUR", quote="USD", at=datetime(2026, 1, 1, tzinfo=UTC))
        1.25
        >>> source.rate(base="USD", quote="EUR", at=datetime(2026, 1, 1, tzinfo=UTC))
        0.8
        >>> source.rate(base="JPY", quote="USD", at=datetime(2026, 1, 1, tzinfo=UTC)) is None
        True
    """

    rates: Mapping[tuple[str, str], float]

    def __post_init__(self) -> None:
        """Validate every declared rate.

        Raises:
            RiskConfigurationError: If a rate is not positive and finite. A zero
                or negative exchange rate values a position at zero or at minus
                its worth, and both survive into equity without looking wrong.
        """
        for (base, quote), value in self.rates.items():
            if not math.isfinite(value) or value <= 0:
                message = "an exchange rate must be a positive, finite number"
                raise RiskConfigurationError(
                    message, context={"base": base, "quote": quote, "rate": repr(value)}
                )

    @property
    def name(self) -> str:
        """Return the source's short identifier."""
        return "static"

    def rate(self, *, base: str, quote: str, at: datetime) -> float | None:
        """Return the declared rate, or its reciprocal, or ``None``.

        Args:
            base: The currency being converted from.
            quote: The currency being converted into.
            at: Unused - the table is constant.

        Returns:
            The rate, or ``None`` when neither direction is declared.
        """
        del at
        if base == quote:
            return 1.0
        direct = self.rates.get((base, quote))
        if direct is not None:
            return direct
        inverse = self.rates.get((quote, base))
        if inverse is not None:
            return 1.0 / inverse
        return None

    def fingerprint(self) -> dict[str, object]:
        """Return the source's identity and every declared rate."""
        return {
            "source": self.name,
            "rates": {
                f"{base}{quote}": value for (base, quote), value in sorted(self.rates.items())
            },
        }


class HistoricalRates:
    """Rates observed at instants, read as of a portfolio's clock.

    Looks up the last rate observed **at or before** the instant asked for. That
    is the whole look-ahead defence, and it is one comparison: a source that
    returned the nearest observation, or interpolated between the surrounding
    two, would give the portfolio a number that did not exist yet, and the
    equity curve it produced would be smoother and better than the truth.

    Example:
        >>> from datetime import UTC, datetime
        >>> source = HistoricalRates(
        ...     "EUR",
        ...     "USD",
        ...     observations=[
        ...         (datetime(2026, 1, 1, tzinfo=UTC), 1.10),
        ...         (datetime(2026, 1, 3, tzinfo=UTC), 1.20),
        ...     ],
        ... )
        >>> source.rate(base="EUR", quote="USD", at=datetime(2026, 1, 2, tzinfo=UTC))
        1.1
        >>> source.rate(base="EUR", quote="USD", at=datetime(2026, 1, 3, tzinfo=UTC))
        1.2
        >>> source.rate(base="EUR", quote="USD", at=datetime(2025, 1, 1, tzinfo=UTC)) is None
        True
    """

    __slots__ = ("_base", "_instants", "_quote", "_values")

    def __init__(
        self, base: str, quote: str, *, observations: Sequence[tuple[datetime, float]]
    ) -> None:
        """Build a source for one currency pair.

        Args:
            base: The currency being converted from.
            quote: The currency being converted into.
            observations: ``(instant, rate)`` pairs. Sorted here rather than
                required sorted, so the source cannot be built in a state where
                the bisect silently returns the wrong observation.

        Raises:
            RiskConfigurationError: If a rate is not positive and finite, or if
                two observations share an instant. Two rates at one instant
                makes the lookup depend on input order.
        """
        self._base = base.strip().upper()
        self._quote = quote.strip().upper()
        ordered = sorted(observations, key=lambda entry: entry[0])
        for instant, value in ordered:
            if not math.isfinite(value) or value <= 0:
                message = "an exchange rate must be a positive, finite number"
                raise RiskConfigurationError(
                    message,
                    context={"pair": f"{self._base}{self._quote}", "at": instant.isoformat()},
                )
        self._instants = [instant for instant, _ in ordered]
        self._values = [value for _, value in ordered]
        if len(set(self._instants)) != len(self._instants):
            message = "an exchange-rate series holds two observations at one instant"
            raise RiskConfigurationError(message, context={"pair": f"{self._base}{self._quote}"})

    @property
    def name(self) -> str:
        """Return the source's short identifier."""
        return "historical"

    def rate(self, *, base: str, quote: str, at: datetime) -> float | None:
        """Return the last rate observed at or before an instant.

        Args:
            base: The currency being converted from.
            quote: The currency being converted into.
            at: The instant, from the portfolio's clock.

        Returns:
            The rate, its reciprocal for the reversed pair, or ``None`` when the
            pair is unknown or nothing had been observed yet.
        """
        base = base.strip().upper()
        quote = quote.strip().upper()
        if base == quote:
            return 1.0
        if {base, quote} != {self._base, self._quote}:
            return None
        position = bisect_right(self._instants, at)
        if position == 0:
            return None
        observed = self._values[position - 1]
        return observed if (base, quote) == (self._base, self._quote) else 1.0 / observed

    def fingerprint(self) -> dict[str, object]:
        """Return the source's identity and the span it covers."""
        return {
            "source": self.name,
            "pair": f"{self._base}{self._quote}",
            "observations": len(self._instants),
            "first": self._instants[0].isoformat() if self._instants else "",
            "last": self._instants[-1].isoformat() if self._instants else "",
        }

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"HistoricalRates({self._base}{self._quote}, observations={len(self._instants)})"


@dataclass(frozen=True, slots=True, kw_only=True)
class Valuation:
    """Converts amounts into the account currency under a stated policy.

    Attributes:
        currency: The account currency every figure is reported in.
        source: Where rates come from, ``None`` for a portfolio whose
            instruments all settle in the account currency.
        policy: What to do when a rate is missing.

    Example:
        >>> from datetime import UTC, datetime
        >>> valuation = Valuation(currency="USD", source=StaticRates({("EUR", "USD"): 1.2}))
        >>> valuation.convert(100.0, currency="EUR", at=datetime(2026, 1, 1, tzinfo=UTC)).amount
        120.0
        >>> valuation.convert(100.0, currency="USD", at=datetime(2026, 1, 1, tzinfo=UTC)).rate
        1.0
        >>> valuation.convert(100.0, currency="JPY", at=datetime(2026, 1, 1, tzinfo=UTC)).available
        False
    """

    currency: str = "USD"
    source: RateSource | None = None
    policy: MissingRatePolicy = MissingRatePolicy.REPORT

    def __post_init__(self) -> None:
        """Normalise the account currency.

        Raises:
            RiskConfigurationError: If it is blank.
        """
        cleaned = self.currency.strip().upper()
        if not cleaned:
            message = "the account currency must be named"
            raise RiskConfigurationError(message, context={"currency": repr(self.currency)})
        object.__setattr__(self, "currency", cleaned)

    def convert(self, amount: float, *, currency: str, at: datetime) -> Conversion:
        """Convert one amount into the account currency.

        Args:
            amount: The amount, in ``currency``.
            currency: The currency it is expressed in.
            at: The instant to value it at.

        Returns:
            The conversion, which may be unavailable.

        Raises:
            ValuationUnavailableError: Under
                :attr:`~aqrp.portfolio.enums.MissingRatePolicy.REJECT`, when no
                rate exists.
        """
        source_currency = currency.strip().upper()
        if source_currency == self.currency:
            return Conversion.identity(amount, currency=self.currency)

        rate = (
            None
            if self.source is None
            else self.source.rate(base=source_currency, quote=self.currency, at=at)
        )
        if rate is not None and math.isfinite(rate) and rate > 0:
            return Conversion(
                amount=amount * rate,
                rate=rate,
                available=True,
                base=source_currency,
                quote=self.currency,
            )

        if self.policy is MissingRatePolicy.REJECT:
            message = "no exchange rate is available to value this position"
            raise ValuationUnavailableError(
                message,
                context={
                    "base": source_currency,
                    "quote": self.currency,
                    "at": at.isoformat(),
                    "source": "none" if self.source is None else self.source.name,
                },
            )
        if self.policy is MissingRatePolicy.ASSUME_PARITY:
            return Conversion(
                amount=amount,
                rate=1.0,
                available=True,
                assumed=True,
                base=source_currency,
                quote=self.currency,
            )
        return Conversion.unavailable(base=source_currency, quote=self.currency)

    def is_trivial(self, currencies: Sequence[str]) -> bool:
        """Return whether no conversion is needed for a set of currencies.

        Args:
            currencies: The currencies the portfolio's instruments settle in.

        Returns:
            Whether every one of them is already the account currency - in which
            case the rate source is never consulted and its absence is not a
            limitation.
        """
        return all(currency.strip().upper() == self.currency for currency in currencies)

    def fingerprint(self) -> dict[str, object]:
        """Return the valuation's identity, for the portfolio's record."""
        return {
            "currency": self.currency,
            "policy": str(self.policy),
            "source": {"source": "none"} if self.source is None else self.source.fingerprint(),
        }
