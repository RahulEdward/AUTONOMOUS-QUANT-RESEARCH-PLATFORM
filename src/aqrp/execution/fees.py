"""Charges that are not the broker's commission.

An exchange fee, a regulatory levy, a clearing charge. Small individually, and
collectively the difference between a rule that clears its costs and one that
does not - which is why they are modelled separately rather than folded into a
commission and forgotten.

**Every fee is named and categorised.** A schedule returns
:class:`FeeCharge` values carrying a :class:`~aqrp.execution.enums.FeeKind` and
the name the venue's own document uses, so a cost breakdown can be reconciled
line by line against that document. A single "fees" total cannot be checked
against anything, and a number that cannot be checked will not be.

**Nothing here is invented.** The module ships three *shapes* - a flat charge, a
charge per unit, and a charge on notional with an optional floor and cap - and
no populated schedule for any venue. There is no ``FeeSchedule.us_equities()``
and there will not be: those rates change, they differ per broker and per
account, and a shipped constant would carry the authority of a measurement while
being a guess. A deployment states its own schedule from its own documents, and
:data:`UNAVAILABLE` names what this module cannot model at all.

**Side matters and is not optional.** Several regulatory fees are levied on
sales only. A schedule that ignored the direction would make a round trip's cost
symmetric when it is not, and would understate every short. ``applies_to``
carries it, and the engine forwards the direction to the charge channel through
the seam ADR-0019 opened.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aqrp.execution.checks import require_non_negative
from aqrp.execution.enums import FeeKind
from aqrp.execution.errors import ExecutionConfigurationError
from aqrp.execution.identity import fingerprint_of

if TYPE_CHECKING:
    from collections.abc import Iterable

    from aqrp.domain.enums import Side

__all__ = ["UNAVAILABLE", "FeeCharge", "FeeSchedule", "FixedFee", "NotionalFee", "PerUnitFee"]

#: Basis points in one, matching Module 013's conversion.
_BASIS_POINTS = 10_000.0

#: What this module cannot model, stated rather than approximated. Each entry is
#: a real cost of trading that an execution-time fee schedule is the wrong place
#: for, because each accrues while a position is *held* rather than when it is
#: traded - and the engine has no hook that fires on a bar where nothing traded.
#: They belong to Module 015's accounting. A schedule that charged them at
#: execution would put a holding cost on a strategy's turnover, which is exactly
#: backwards: it would penalise the rule that trades often and subsidise the one
#: that holds.
UNAVAILABLE: tuple[str, ...] = (
    "overnight financing or swap on an open position",
    "borrow cost on a short position",
    "dividend adjustment on a held equity or CFD",
    "futures roll financing between contracts",
)


@dataclass(frozen=True, slots=True, kw_only=True)
class FeeCharge:
    """One levied charge, named and categorised.

    Attributes:
        kind: What sort of charge it is.
        name: The charge's name, as the schedule's source document spells it.
        amount: The charge in quote currency, non-negative.

    Example:
        >>> FeeCharge(kind=FeeKind.EXCHANGE, name="venue_execution", amount=0.35).amount
        0.35
    """

    kind: FeeKind
    name: str
    amount: float

    def to_dict(self) -> dict[str, Any]:
        """Return the charge as a JSON-serialisable mapping."""
        return {"kind": str(self.kind), "name": self.name, "amount": self.amount}


@dataclass(frozen=True, slots=True, kw_only=True)
class _Fee:
    """Shared identity and side rule for every fee shape.

    Attributes:
        kind: What sort of charge it is.
        name: The charge's name.
        applies_to: The direction the charge is levied on, or ``None`` for both.
    """

    kind: FeeKind = FeeKind.OTHER
    name: str = ""
    applies_to: Side | None = None

    def _levied_on(self, side: Side | None) -> bool:
        """Return whether the charge applies to a fill on this side.

        Args:
            side: The direction, or ``None`` when the caller did not supply one.

        Returns:
            Whether to charge. A one-sided fee with no direction supplied is
            **not** charged: guessing which side a fill was would silently
            double the cost of a round trip or halve it, and there is no way to
            tell from the result which happened.
        """
        if self.applies_to is None:
            return True
        return side is self.applies_to

    def _identity(self, shape: str) -> dict[str, Any]:
        """Return the fields every fee's fingerprint carries.

        Args:
            shape: The fee's shape, for the fingerprint.

        Returns:
            The common fields.
        """
        return {
            "fee": shape,
            "kind": str(self.kind),
            "name": self.name,
            "applies_to": str(self.applies_to) if self.applies_to is not None else None,
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class FixedFee(_Fee):
    """A flat charge per fill, regardless of size.

    Attributes:
        amount: The charge in quote currency.

    Example:
        >>> fee = FixedFee(kind=FeeKind.CLEARING, name="clearing", amount=0.02)
        >>> fee.charge(price=100.0, quantity=7.0, contract_size=1.0)
        0.02
    """

    amount: float = 0.0

    def __post_init__(self) -> None:
        """Validate the charge.

        Raises:
            ExecutionConfigurationError: If it is negative or not finite.
        """
        require_non_negative(f"fixed fee {self.name or self.kind}", self.amount)

    def charge(
        self,
        *,
        price: float,
        quantity: float,
        contract_size: float,
        symbol: str = "",
        side: Side | None = None,
    ) -> float:
        """Return the charge for one fill.

        Args:
            price: Executed price. Unused.
            quantity: Size traded.
            contract_size: Units per contract. Unused.
            symbol: The instrument. Unused.
            side: The direction, checked against ``applies_to``.

        Returns:
            The charge, or ``0.0`` when nothing traded or the side does not
            match.
        """
        del price, contract_size, symbol
        if quantity <= 0 or not self._levied_on(side):
            return 0.0
        return self.amount

    def fingerprint(self) -> dict[str, Any]:
        """Return the fee's identity for the run manifest."""
        return {**self._identity("fixed"), "amount": self.amount}


@dataclass(frozen=True, slots=True, kw_only=True)
class PerUnitFee(_Fee):
    """A charge per contract or lot.

    The shape most exchange and clearing fees take.

    Attributes:
        amount: The charge per unit of quantity, in quote currency.

    Example:
        >>> fee = PerUnitFee(kind=FeeKind.EXCHANGE, name="exchange", amount=1.33)
        >>> round(fee.charge(price=5000.0, quantity=3.0, contract_size=50.0), 2)
        3.99
    """

    amount: float = 0.0

    def __post_init__(self) -> None:
        """Validate the charge.

        Raises:
            ExecutionConfigurationError: If it is negative or not finite.
        """
        require_non_negative(f"per-unit fee {self.name or self.kind}", self.amount)

    def charge(
        self,
        *,
        price: float,
        quantity: float,
        contract_size: float,
        symbol: str = "",
        side: Side | None = None,
    ) -> float:
        """Return the charge for one fill.

        Args:
            price: Executed price. Unused.
            quantity: Size traded.
            contract_size: Units per contract. Unused - the charge is per
                contract, not per unit of the underlying, matching Module 013's
                per-unit commission.
            symbol: The instrument. Unused.
            side: The direction, checked against ``applies_to``.

        Returns:
            The charge in quote currency.
        """
        del price, contract_size, symbol
        if quantity <= 0 or not self._levied_on(side):
            return 0.0
        return self.amount * quantity

    def fingerprint(self) -> dict[str, Any]:
        """Return the fee's identity for the run manifest."""
        return {**self._identity("per_unit"), "amount": self.amount}


@dataclass(frozen=True, slots=True, kw_only=True)
class NotionalFee(_Fee):
    """A charge proportional to the traded notional, with optional bounds.

    The shape most regulatory levies take, and they are commonly capped - a cap
    that a backtest omits overstates the cost of every large trade, which is the
    one direction of error that makes a strategy look *worse* than it was and is
    still an error.

    Attributes:
        basis_points: The charge as basis points of notional.
        minimum: Floor per fill, in quote currency.
        maximum: Cap per fill, ``None`` for none.

    Example:
        >>> fee = NotionalFee(
        ...     kind=FeeKind.REGULATORY, name="transaction", basis_points=0.278, applies_to=None
        ... )
        >>> round(fee.charge(price=100.0, quantity=1000.0, contract_size=1.0), 4)
        2.78
    """

    basis_points: float = 0.0
    minimum: float = 0.0
    maximum: float | None = None

    def __post_init__(self) -> None:
        """Validate the rate and the bounds.

        Raises:
            ExecutionConfigurationError: If any figure is negative or not
                finite, or if the cap sits below the floor.
        """
        label = self.name or str(self.kind)
        require_non_negative(f"notional fee basis points {label}", self.basis_points)
        require_non_negative(f"notional fee minimum {label}", self.minimum)
        if self.maximum is not None:
            require_non_negative(f"notional fee maximum {label}", self.maximum)
            if self.maximum < self.minimum:
                message = "a fee cap below its floor cannot be satisfied"
                raise ExecutionConfigurationError(
                    message,
                    context={"fee": label, "minimum": self.minimum, "maximum": self.maximum},
                )

    def charge(
        self,
        *,
        price: float,
        quantity: float,
        contract_size: float,
        symbol: str = "",
        side: Side | None = None,
    ) -> float:
        """Return the charge for one fill.

        Args:
            price: Executed price.
            quantity: Size traded.
            contract_size: Units per contract.
            symbol: The instrument. Unused.
            side: The direction, checked against ``applies_to``.

        Returns:
            The charge on the notional, floored and capped.
        """
        del symbol
        if quantity <= 0 or not self._levied_on(side):
            return 0.0
        notional = abs(price) * quantity * contract_size
        charged = max(notional * self.basis_points / _BASIS_POINTS, self.minimum)
        return charged if self.maximum is None else min(charged, self.maximum)

    def fingerprint(self) -> dict[str, Any]:
        """Return the fee's identity for the run manifest."""
        return {
            **self._identity("notional"),
            "basis_points": self.basis_points,
            "minimum": self.minimum,
            "maximum": self.maximum,
        }


@dataclass(frozen=True, slots=True)
class FeeSchedule:
    """Every fee levied on a fill, kept as separate named lines.

    The order of the components is the order they were declared in and is the
    order they are reported in, so a breakdown reads down a venue's document
    rather than in whatever order a dictionary iterated.

    Attributes:
        components: The fee models, in reporting order. Empty by default, which
            charges nothing and says so - distinct from a schedule that happens
            to sum to zero.

    Example:
        >>> schedule = FeeSchedule(
        ...     components=(
        ...         PerUnitFee(kind=FeeKind.EXCHANGE, name="exchange", amount=1.20),
        ...         PerUnitFee(kind=FeeKind.CLEARING, name="clearing", amount=0.30),
        ...     )
        ... )
        >>> schedule.total(price=5000.0, quantity=2.0, contract_size=50.0)
        3.0
        >>> [
        ...     charge.name
        ...     for charge in schedule.charges(price=5000.0, quantity=2.0, contract_size=50.0)
        ... ]
        ['exchange', 'clearing']
    """

    components: tuple[Any, ...] = ()

    def __post_init__(self) -> None:
        """Check that every component can be charged.

        Raises:
            ExecutionConfigurationError: If an entry does not expose a callable
                ``charge``.
        """
        for position, component in enumerate(self.components):
            if not callable(getattr(component, "charge", None)):
                message = "a fee schedule entry is not a fee model"
                raise ExecutionConfigurationError(
                    message, context={"position": position, "type": type(component).__name__}
                )

    def __bool__(self) -> bool:
        """Return whether the schedule levies anything at all."""
        return bool(self.components)

    def charges(
        self,
        *,
        price: float,
        quantity: float,
        contract_size: float,
        symbol: str = "",
        side: Side | None = None,
    ) -> tuple[FeeCharge, ...]:
        """Return every charge this fill attracts, as separate lines.

        Args:
            price: Executed price.
            quantity: Size traded.
            contract_size: Units per contract.
            symbol: The instrument.
            side: The direction.

        Returns:
            One :class:`FeeCharge` per component that levied something.
            Components charging nothing on this fill - a sell-only fee on a buy,
            say - are omitted rather than reported as zero, so a breakdown lists
            what was actually paid.

        Raises:
            ExecutionConfigurationError: If a component returned a negative or
                non-finite charge. Checked rather than trusted: a fee that paid
                the strategy would arrive as a credit in the cost line, which is
                the last place anyone looks for a profit.
        """
        levied: list[FeeCharge] = []
        for component in self.components:
            amount = float(
                component.charge(
                    price=price,
                    quantity=quantity,
                    contract_size=contract_size,
                    symbol=symbol,
                    side=side,
                )
            )
            require_non_negative(f"fee {getattr(component, 'name', '')}", amount)
            if amount > 0:
                levied.append(
                    FeeCharge(
                        kind=getattr(component, "kind", FeeKind.OTHER),
                        name=str(getattr(component, "name", "")) or str(FeeKind.OTHER),
                        amount=amount,
                    )
                )
        return tuple(levied)

    def total(
        self,
        *,
        price: float,
        quantity: float,
        contract_size: float,
        symbol: str = "",
        side: Side | None = None,
    ) -> float:
        """Return the summed fees for one fill.

        Args:
            price: Executed price.
            quantity: Size traded.
            contract_size: Units per contract.
            symbol: The instrument.
            side: The direction.

        Returns:
            The total in quote currency.
        """
        return sum(
            (
                charge.amount
                for charge in self.charges(
                    price=price,
                    quantity=quantity,
                    contract_size=contract_size,
                    symbol=symbol,
                    side=side,
                )
            ),
            0.0,
        )

    def fingerprint(self) -> dict[str, Any]:
        """Return the schedule's identity for the run manifest.

        Returns:
            Every component's fingerprint, in declaration order, plus the
            categories the schedule cannot model at all. Naming the gaps in the
            manifest is the point: a reader of a result can see that overnight
            financing was not charged rather than having to know it.
        """
        return {
            "fees": [fingerprint_of(component, "fee") for component in self.components],
            "unavailable": list(UNAVAILABLE),
        }

    @classmethod
    def of(cls, components: Iterable[Any]) -> FeeSchedule:
        """Build a schedule from any iterable of fee models.

        Args:
            components: The fee models, in reporting order.

        Returns:
            The schedule.
        """
        return cls(tuple(components))
