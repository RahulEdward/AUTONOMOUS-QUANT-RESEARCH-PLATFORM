"""What a position ties up, and what is left to open another.

Module 013 states one margin rule and asserts it on every bar: used margin is
the sum over open positions of ``notional / leverage``, and free margin is
``equity - used_margin``. At a leverage of one that makes margin equal to full
notional, which is why one model serves a cash equity account and a margined
futures account alike.

This module keeps that rule as the default and adds the two things a portfolio
needs beyond it: a **maintenance** requirement distinct from the initial one,
and an extension point for a venue whose schedule is not a flat divisor.

**No broker's rules are invented here.** There is no SPAN implementation, no
exchange margin table, no overnight multiplier and no concentration add-on.
Those are real, they differ by venue, by product and by year, and a shipped
constant would carry the authority of a measurement while being a guess. What
ships is the arithmetic Module 013 already asserts, a percentage-of-notional
model for a venue that quotes one, and a protocol so a study that *has* the real
schedule can supply it without patching anything.

**Maintenance defaults to the initial requirement.** A model where maintenance
is lower than initial permits a position to be opened and then to sit through a
loss that would have prevented it being opened. That is how most venues work and
it is not something to assume on a caller's behalf, so the default ratio is one
and a study that knows its venue's ratio states it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from aqrp.portfolio.errors import RiskConfigurationError
from aqrp.portfolio.exposure import safe_ratio

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from aqrp.engine.positions import EnginePosition
    from aqrp.engine.specs import TradingSpec

__all__ = [
    "MarginModel",
    "MarginReport",
    "NotionalMargin",
    "SpecLeverageMargin",
    "compute_margin",
]


@runtime_checkable
class MarginModel(Protocol):
    """States what one position requires, initially and to be maintained.

    Declared by the module that consumes it, following
    `ADR-0018 <../../../docs/adr/0018-the-engine-declares-the-protocols-it-consumes.md>`_.
    An implementation inherits nothing: a frozen dataclass with the three
    members is a margin model.
    """

    @property
    def name(self) -> str:
        """Return a short identifier, recorded in the portfolio's record."""
        ...

    def initial(self, *, quantity: float, price: float, spec: TradingSpec) -> float:
        """Return what opening this position requires.

        Args:
            quantity: Size, unsigned.
            price: The price to value it at.
            spec: The instrument's trading terms.

        Returns:
            A non-negative requirement in the instrument's quote currency.
        """
        ...

    def maintenance(self, *, quantity: float, price: float, spec: TradingSpec) -> float:
        """Return what holding this position requires.

        Args:
            quantity: Size, unsigned.
            price: The price to value it at.
            spec: The instrument's trading terms.

        Returns:
            A non-negative requirement, never above :meth:`initial` for any
            venue that exists - checked by the models here rather than assumed.
        """
        ...

    def fingerprint(self) -> dict[str, object]:
        """Return the model's identity and parameters."""
        ...


@dataclass(frozen=True, slots=True)
class SpecLeverageMargin:
    """Module 013's rule: notional divided by the instrument's leverage.

    The default, and the only model whose figures are guaranteed to agree with
    the engine's own accounting identities - which are asserted on every bar of
    every run. A portfolio configured with a different model will disagree with
    the engine's ``used_margin``, legitimately, and the reconciliation test says
    so rather than failing.

    Attributes:
        maintenance_ratio: Maintenance requirement as a fraction of the initial
            one, in ``(0, 1]``. ``1.0`` - the default - means a position that
            could be opened can always be held.

    Example:
        >>> from aqrp.engine.specs import TradingSpec
        >>> spec = TradingSpec.futures("ES", tick_size=0.25, contract_size=50.0)
        >>> model = SpecLeverageMargin()
        >>> model.initial(quantity=2.0, price=5000.0, spec=spec)
        25000.0
        >>> SpecLeverageMargin(maintenance_ratio=0.5).maintenance(
        ...     quantity=2.0, price=5000.0, spec=spec
        ... )
        12500.0
    """

    maintenance_ratio: float = 1.0

    def __post_init__(self) -> None:
        """Validate the maintenance ratio.

        Raises:
            RiskConfigurationError: If it lies outside ``(0, 1]``. Above one it
                would require more to hold a position than to open it, which no
                venue does and which would make every position immediately
                deficient the instant it filled.
        """
        _require_fraction("maintenance_ratio", self.maintenance_ratio)

    @property
    def name(self) -> str:
        """Return the model's short identifier."""
        return "spec_leverage"

    def initial(self, *, quantity: float, price: float, spec: TradingSpec) -> float:
        """Return ``notional / leverage``.

        Args:
            quantity: Size, unsigned.
            price: The price to value it at.
            spec: The instrument's trading terms.

        Returns:
            The requirement, from the one formula Module 013 asserts.
        """
        return spec.margin_required(abs(quantity), price)

    def maintenance(self, *, quantity: float, price: float, spec: TradingSpec) -> float:
        """Return the initial requirement scaled by the maintenance ratio.

        Args:
            quantity: Size, unsigned.
            price: The price to value it at.
            spec: The instrument's trading terms.

        Returns:
            The requirement.
        """
        return self.initial(quantity=quantity, price=price, spec=spec) * self.maintenance_ratio

    def fingerprint(self) -> dict[str, object]:
        """Return the model's identity and parameters."""
        return {"margin": self.name, "maintenance_ratio": self.maintenance_ratio}


@dataclass(frozen=True, slots=True, kw_only=True)
class NotionalMargin:
    """A flat percentage of notional, as several venues quote it.

    Attributes:
        initial_fraction: Share of notional required to open, in ``(0, 1]``.
        maintenance_fraction: Share required to hold, in ``(0, 1]`` and never
            above ``initial_fraction``. ``None`` - the default - means the two
            are equal, so a position that could be opened can always be held.

    Example:
        >>> from aqrp.engine.specs import TradingSpec
        >>> spec = TradingSpec.futures("ES", tick_size=0.25, contract_size=50.0)
        >>> model = NotionalMargin(initial_fraction=0.1, maintenance_fraction=0.07)
        >>> model.initial(quantity=2.0, price=5000.0, spec=spec)
        50000.0
        >>> model.maintenance(quantity=2.0, price=5000.0, spec=spec)
        35000.0
        >>> NotionalMargin(initial_fraction=0.1).effective_maintenance_fraction
        0.1
    """

    initial_fraction: float
    maintenance_fraction: float | None = None

    def __post_init__(self) -> None:
        """Validate the fractions.

        Raises:
            RiskConfigurationError: If either lies outside ``(0, 1]``, or if the
                maintenance fraction exceeds the initial one.
        """
        _require_fraction("initial_fraction", self.initial_fraction)
        if self.maintenance_fraction is None:
            return
        _require_fraction("maintenance_fraction", self.maintenance_fraction)
        if self.maintenance_fraction > self.initial_fraction:
            message = "the maintenance requirement cannot exceed the initial requirement"
            raise RiskConfigurationError(
                message,
                context={
                    "initial_fraction": self.initial_fraction,
                    "maintenance_fraction": self.maintenance_fraction,
                },
            )

    @property
    def name(self) -> str:
        """Return the model's short identifier."""
        return "notional_percentage"

    @property
    def effective_maintenance_fraction(self) -> float:
        """Return the maintenance share actually applied."""
        return (
            self.initial_fraction
            if self.maintenance_fraction is None
            else (self.maintenance_fraction)
        )

    def initial(self, *, quantity: float, price: float, spec: TradingSpec) -> float:
        """Return the initial share of notional.

        Args:
            quantity: Size, unsigned.
            price: The price to value it at.
            spec: The instrument's trading terms.

        Returns:
            The requirement.
        """
        return spec.notional(price, abs(quantity)) * self.initial_fraction

    def maintenance(self, *, quantity: float, price: float, spec: TradingSpec) -> float:
        """Return the maintenance share of notional.

        Args:
            quantity: Size, unsigned.
            price: The price to value it at.
            spec: The instrument's trading terms.

        Returns:
            The requirement.
        """
        return spec.notional(price, abs(quantity)) * self.effective_maintenance_fraction

    def fingerprint(self) -> dict[str, object]:
        """Return the model's identity and parameters."""
        return {
            "margin": self.name,
            "initial_fraction": self.initial_fraction,
            "maintenance_fraction": self.effective_maintenance_fraction,
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class MarginReport:
    """What the book requires and what remains, at one instant.

    Two ratios are reported because two different questions get asked, and
    quoting one as the other is a common way to be wrong by a factor of the
    other:

    * :attr:`utilisation` - ``used / equity``. How much of the account is
      committed. Rises toward one as the book fills up.
    * :attr:`margin_level` - ``equity / maintenance``. How far the account is
      from a margin call. Falls toward one as the account approaches it, and is
      the figure venues quote as a percentage.

    Attributes:
        equity: Account worth.
        used: Initial requirement summed over open positions.
        maintenance: Maintenance requirement summed over open positions.
        free: ``equity - used``. What is available to open more.
        currency: The currency the figures are expressed in.

    Example:
        >>> report = MarginReport(equity=100_000.0, used=40_000.0, maintenance=30_000.0)
        >>> report.free
        60000.0
        >>> report.utilisation
        0.4
        >>> round(report.margin_level, 4)
        3.3333
        >>> report.is_deficient
        False
    """

    equity: float
    used: float = 0.0
    maintenance: float = 0.0
    currency: str = "USD"

    @property
    def free(self) -> float:
        """Return what is available to open more, matching Module 013's identity."""
        return self.equity - self.used

    @property
    def utilisation(self) -> float:
        """Return committed margin as a fraction of equity."""
        return safe_ratio(self.used, self.equity)

    @property
    def margin_level(self) -> float:
        """Return equity as a multiple of the maintenance requirement.

        Returns:
            The multiple, or ``0.0`` when nothing is held - a flat account has
            no margin level, and reporting an infinity would poison any
            statistic that averaged it.
        """
        return safe_ratio(self.equity, self.maintenance)

    @property
    def is_deficient(self) -> bool:
        """Return whether equity has fallen below the maintenance requirement.

        Returns:
            Whether the account is in deficit. The portfolio reports this; it
            does **not** liquidate. Forced liquidation is a venue's decision and
            a strategy's response, and an engine that closed positions on this
            flag would be making a trading decision nobody asked it to make.
        """
        return self.maintenance > 0 and self.equity < self.maintenance

    def to_dict(self) -> dict[str, float | str | bool]:
        """Return the report as a JSON-serialisable mapping."""
        return {
            "currency": self.currency,
            "equity": self.equity,
            "used": self.used,
            "maintenance": self.maintenance,
            "free": self.free,
            "utilisation": self.utilisation,
            "margin_level": self.margin_level,
            "is_deficient": self.is_deficient,
        }


def compute_margin(
    positions: Sequence[EnginePosition],
    *,
    prices: Mapping[str, float],
    model: MarginModel,
    equity: float,
    currency: str = "USD",
) -> MarginReport:
    """Sum a book's margin requirement under one model.

    Args:
        positions: The open positions or legs.
        prices: Marking price per symbol; a symbol with no price is valued at
            its own average entry, matching every other aggregate here.
        model: The margin model.
        equity: Account worth.
        currency: The currency the figures are expressed in.

    Returns:
        The report.

    Example:
        >>> compute_margin((), prices={}, model=SpecLeverageMargin(), equity=100_000.0).free
        100000.0
    """
    used = 0.0
    maintenance = 0.0
    for position in positions:
        price = prices.get(position.symbol, position.average_entry_price)
        used += model.initial(quantity=position.quantity, price=price, spec=position.spec)
        maintenance += model.maintenance(
            quantity=position.quantity, price=price, spec=position.spec
        )
    return MarginReport(equity=equity, used=used, maintenance=maintenance, currency=currency)


def _require_fraction(name: str, value: float) -> None:
    """Refuse a fraction outside ``(0, 1]``.

    Args:
        name: The parameter's name, for the message.
        value: The supplied value.

    Raises:
        RiskConfigurationError: If the value is outside the range or not finite.
    """
    if not math.isfinite(value) or not 0 < value <= 1:
        message = "a margin fraction must lie in (0, 1]"
        raise RiskConfigurationError(message, context={"parameter": name, "value": repr(value)})
