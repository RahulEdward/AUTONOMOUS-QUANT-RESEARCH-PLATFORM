"""Instrument identity and contract specification.

An instrument is two things at once, and conflating them causes real bugs:

* an **identity** - the symbol under which a series of prices is stored and
  retrieved;
* a **contract specification** - tick size, contract size, currency - which
  determines what a price move is worth in money.

A backtest that omits the specification and treats a one-point move as one
currency unit is not a backtest. :class:`Instrument` carries both, is immutable
and is the unit of reference everywhere a price appears.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import ClassVar, Final

from aqrp.core.errors import ValidationError
from aqrp.domain.base import DomainModel

# Imported at runtime, not under TYPE_CHECKING: DomainModel resolves field
# annotations with typing.get_type_hints in order to deserialise them.
from aqrp.domain.enums import AssetClass

__all__ = ["Instrument", "Symbol", "normalise_symbol"]

#: Vendors disagree on symbol punctuation (``EUR/USD``, ``EURUSD``, ``EUR_USD``)
#: and on case. Symbols are normalised on construction so that the same
#: instrument from two feeds compares equal and hits the same cache key.
_SYMBOL_ALLOWED: Final[re.Pattern[str]] = re.compile(r"^[A-Z0-9][A-Z0-9._#-]{0,31}$")
_SYMBOL_STRIP: Final[re.Pattern[str]] = re.compile(r"[\s/\\_]+")

#: Symbol type alias. It is deliberately a plain ``str`` subtype rather than a
#: wrapper class: symbols are used as dict keys and path segments constantly,
#: and a wrapper would force unwrapping at every one of those sites.
Symbol = str


def normalise_symbol(raw: str) -> Symbol:
    """Normalise a vendor symbol to the platform's canonical form.

    Args:
        raw: The symbol as written by the source.

    Returns:
        The symbol uppercased with separators removed, for example
        ``EUR/USD`` -> ``EURUSD``.

    Raises:
        ValidationError: If nothing usable remains, or the result contains
            characters that are unsafe as a filesystem path segment - symbols
            become directory names in the dataset tree.

    Example:
        >>> normalise_symbol("eur/usd")
        'EURUSD'
    """
    candidate = _SYMBOL_STRIP.sub("", raw.strip()).upper()
    if not _SYMBOL_ALLOWED.match(candidate):
        message = "invalid instrument symbol"
        raise ValidationError(
            message,
            context={"raw": raw, "normalised": candidate, "pattern": _SYMBOL_ALLOWED.pattern},
        )
    return candidate


@dataclass(frozen=True, slots=True)
class Instrument(DomainModel):
    """A tradable instrument with its contract specification.

    Attributes:
        symbol: Canonical symbol; normalised on construction.
        asset_class: Instrument family, which selects financing and calendar
            rules.
        tick_size: Smallest price increment the venue quotes. Prices are
            quantised to it before storage and before any comparison, because
            a strategy that reacts to a price the venue cannot quote is not
            executable.
        contract_size: Units of the underlying per contract or lot.
        quote_currency: Currency in which the price is expressed and in which
            profit and loss accrues.
        base_currency: For FX pairs, the currency being bought or sold. Empty
            for instruments where the concept does not apply.
        price_precision: Decimal places retained when rendering prices.
        description: Human-readable name for reports.

    Example:
        >>> from aqrp.domain.enums import AssetClass
        >>> eurusd = Instrument(
        ...     symbol="EUR/USD",
        ...     asset_class=AssetClass.FX,
        ...     tick_size=0.00001,
        ...     contract_size=100_000,
        ...     quote_currency="USD",
        ...     base_currency="EUR",
        ...     price_precision=5,
        ... )
        >>> eurusd.symbol
        'EURUSD'
        >>> eurusd.round_to_tick(1.234567)
        1.23457
        >>> round(eurusd.value_of_move(0.0010), 2)
        100.0
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    symbol: Symbol
    asset_class: AssetClass
    tick_size: float
    contract_size: float = 1.0
    quote_currency: str = "USD"
    base_currency: str = ""
    price_precision: int = 5
    description: str = ""
    metadata: dict[str, str] = field(default_factory=dict, compare=False)

    def _normalise(self) -> None:
        """Canonicalise the symbol and the currency codes.

        Raises:
            ValidationError: If the symbol cannot be normalised into a form
                that is safe as a filesystem path segment.
        """
        object.__setattr__(self, "symbol", normalise_symbol(self.symbol))
        object.__setattr__(self, "quote_currency", self.quote_currency.strip().upper())
        object.__setattr__(self, "base_currency", self.base_currency.strip().upper())

    def _validate(self) -> None:
        """Validate the contract specification.

        Raises:
            ValidationError: If a size is not positive. A non-positive tick or
                contract size silently produces infinite or zero position
                values downstream, so it is rejected at construction where the
                offending source is still identifiable.
        """
        if self.tick_size <= 0:
            message = "tick size must be positive"
            raise ValidationError(
                message, context={"symbol": self.symbol, "tick_size": self.tick_size}
            )
        if self.contract_size <= 0:
            message = "contract size must be positive"
            raise ValidationError(
                message, context={"symbol": self.symbol, "contract_size": self.contract_size}
            )
        if self.price_precision < 0:
            message = "price precision must be non-negative"
            raise ValidationError(
                message, context={"symbol": self.symbol, "precision": self.price_precision}
            )

    @property
    def pair(self) -> str:
        """Return ``BASE/QUOTE`` for FX, or the symbol for everything else."""
        if self.base_currency and self.quote_currency:
            return f"{self.base_currency}/{self.quote_currency}"
        return self.symbol

    def round_to_tick(self, price: float) -> float:
        """Quantise a price to the instrument's tick grid.

        Uses :class:`~decimal.Decimal` with half-up rounding rather than
        :func:`round`, for two reasons: banker's rounding would bias a series
        of quantised prices toward even ticks, and binary floats cannot
        represent tick sizes such as ``0.00001`` exactly, so float arithmetic
        drifts off the grid over long series.

        Args:
            price: The raw price.

        Returns:
            The nearest price on the tick grid.

        Raises:
            ValidationError: If the price is not finite, or cannot be quantised.
        """
        # NaN survives Decimal arithmetic and quantisation without raising, so
        # it is rejected explicitly: a NaN price that reaches the tick grid
        # propagates silently into every statistic computed from it.
        if not math.isfinite(price):
            message = "price must be a finite number"
            raise ValidationError(message, context={"symbol": self.symbol, "price": repr(price)})
        try:
            quantum = Decimal(str(self.tick_size))
            ticks = (Decimal(str(price)) / quantum).quantize(Decimal(1), rounding=ROUND_HALF_UP)
            return float(ticks * quantum)
        except (InvalidOperation, ValueError, OverflowError) as exc:
            message = "price cannot be quantised"
            raise ValidationError(
                message,
                context={"symbol": self.symbol, "price": price, "tick_size": self.tick_size},
                cause=exc,
            ) from exc

    def value_of_move(self, price_delta: float, quantity: float = 1.0) -> float:
        """Return the monetary value of a price move.

        This is the single formula that converts price space into money space.
        Every P&L calculation in the platform routes through it, so a venue
        with an unusual contract size is handled in one place.

        Args:
            price_delta: The price change, in quote currency per unit.
            quantity: Number of contracts or lots.

        Returns:
            The value of the move in the quote currency.
        """
        return price_delta * self.contract_size * quantity

    def format_price(self, price: float) -> str:
        """Render a price at the instrument's precision.

        Args:
            price: The price to render.

        Returns:
            A fixed-point string, for example ``1.23457``.
        """
        return f"{price:.{self.price_precision}f}"

    def __str__(self) -> str:
        """Return the canonical symbol."""
        return self.symbol
