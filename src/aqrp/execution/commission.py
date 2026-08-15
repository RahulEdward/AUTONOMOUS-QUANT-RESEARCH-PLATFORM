"""What the broker charges, in the shapes brokers actually use.

Module 013 ships a flat charge per order, a charge per unit with a floor, and a
charge on notional with a floor. This module adds the three that a real schedule
needs and a reference implementation cannot express:

* :class:`SymbolCommission` - one schedule per instrument, because a book
  holding futures and cash equities is charged two different ways;
* :class:`TieredCommission` - a rate that falls as monthly or per-order volume
  rises, which is how every institutional schedule is written;
* :class:`MinimumCommission` - a floor applied to *any* model, including the
  per-order and tiered ones that have no floor of their own.

**Commission is not a fee and the two never merge.** A commission is negotiated
with a broker; a fee is published by a venue or a regulator
(:mod:`aqrp.execution.fees`). A researcher reconciling a backtest against a
statement has to see which line is which, and a schedule that summed them would
be checkable against neither document. They travel together through the engine's
single charge channel - see
:class:`~aqrp.execution.costing.ChargeSchedule` - and they are reported
separately everywhere a number is read.

**Symbol-aware by declaration.** :class:`SymbolCommission` declares a ``symbol``
parameter, and :meth:`~aqrp.engine.costs.CostModel.charge` forwards the
instrument only to a model that declares one - which is the Module 013 seam
ADR-0019 opened for exactly this. Models that do not need it are called as they
always were.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.engine.costs import optional_commission_arguments
from aqrp.execution.checks import require_non_negative
from aqrp.execution.errors import ExecutionConfigurationError
from aqrp.execution.identity import fingerprint_of

if TYPE_CHECKING:
    from collections.abc import Mapping

    from aqrp.domain.enums import Side

__all__ = [
    "CommissionTier",
    "MinimumCommission",
    "SymbolCommission",
    "TieredCommission",
    "call_commission_model",
]

#: Basis points in one, matching Module 013's conversion.
_BASIS_POINTS = 10_000.0

#: Key under which a per-symbol map stores its default entry's resolved
#: signature. Not a valid symbol, so it cannot collide with a real one.
_DEFAULT = ""


@dataclass(frozen=True, slots=True)
class SymbolCommission:
    """A different commission schedule per instrument, with a declared default.

    The default is required rather than optional, for the reason
    :class:`~aqrp.execution.spread.SymbolSpread` gives: a mapping that returned
    zero for an unlisted instrument would make the forgotten instrument the free
    one.

    Attributes:
        schedules: A commission model per symbol. Any model satisfying
            :class:`~aqrp.engine.protocols.CommissionModel` may appear, Module
            013's included.
        default: The model for a symbol the mapping does not name.

    Example:
        >>> from aqrp.engine.costs import NoCommission, PerUnitCommission
        >>> model = SymbolCommission(
        ...     schedules={"ES": PerUnitCommission(amount=2.10)},
        ...     default=NoCommission(),
        ... )
        >>> model.commission(price=5000.0, quantity=3.0, contract_size=50.0, symbol="ES")
        6.300000000000001
        >>> model.commission(price=100.0, quantity=3.0, contract_size=1.0, symbol="AAPL")
        0.0
    """

    schedules: Mapping[str, Any] = field(default_factory=dict)
    default: Any = None
    #: Which optional arguments each entry accepts, resolved once. Excluded
    #: from the schedule's identity: it is a property of models already named
    #: in the fingerprint, not a separate setting.
    _accepted: Mapping[str, tuple[str, ...]] = field(
        default_factory=dict, init=False, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        """Check that every schedule can be called, and resolve its signature.

        Raises:
            ExecutionConfigurationError: If an entry does not expose a callable
                ``commission``. Checked here rather than at the first fill,
                because a typo in a symbol map surfaces two hundred thousand
                bars into a run otherwise.
        """
        if self.default is None:
            message = "a per-symbol commission schedule must declare a default"
            raise ExecutionConfigurationError(message, context={"symbols": sorted(self.schedules)})
        for symbol, schedule in [*sorted(self.schedules.items()), ("<default>", self.default)]:
            if not callable(getattr(schedule, "commission", None)):
                message = "a commission schedule entry is not a commission model"
                raise ExecutionConfigurationError(
                    message, context={"symbol": symbol, "type": type(schedule).__name__}
                )
        object.__setattr__(
            self,
            "_accepted",
            {
                symbol: optional_commission_arguments(schedule)
                for symbol, schedule in [*self.schedules.items(), (_DEFAULT, self.default)]
            },
        )

    def commission(
        self,
        *,
        price: float,
        quantity: float,
        contract_size: float,
        symbol: str = "",
        side: Side | None = None,
    ) -> float:
        """Return the charge under the instrument's schedule.

        Args:
            price: Executed price.
            quantity: Size traded.
            contract_size: Units per contract.
            symbol: The instrument. An empty symbol selects the default, which
                is what happens when a model that does not forward the
                instrument is used - and is why the default must be declared.
            side: The direction, forwarded to a schedule that declares it.

        Returns:
            The charge in quote currency.
        """
        known = symbol in self.schedules
        schedule = self.schedules[symbol] if known else self.default
        return float(
            call_commission_model(
                schedule,
                accepted=self._accepted[symbol if known else _DEFAULT],
                price=price,
                quantity=quantity,
                contract_size=contract_size,
                symbol=symbol,
                side=side,
            )
        )

    def fingerprint(self) -> dict[str, Any]:
        """Return the model's identity for the run manifest."""
        return {
            "commission": "per_symbol",
            "schedules": {
                symbol: fingerprint_of(schedule, "commission")
                for symbol, schedule in sorted(self.schedules.items())
            },
            "default": fingerprint_of(self.default, "commission"),
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class CommissionTier:
    """One band of a tiered schedule.

    Attributes:
        threshold: Smallest order size the band applies from, in contracts or
            lots. The first band's threshold is normally ``0``.
        per_unit: Charge per unit inside the band, in quote currency.
        basis_points: Charge on notional inside the band, in basis points.
            Additive with ``per_unit``; most schedules use one or the other, and
            a few use both.
        label: A name for the band, carried into the fingerprint.

    Example:
        >>> CommissionTier(threshold=0.0, per_unit=2.5).per_unit
        2.5
    """

    threshold: float
    per_unit: float = 0.0
    basis_points: float = 0.0
    label: str = ""

    def __post_init__(self) -> None:
        """Validate the band.

        Raises:
            ExecutionConfigurationError: If any figure is negative or not
                finite.
        """
        require_non_negative("commission tier threshold", self.threshold)
        require_non_negative("commission tier per unit", self.per_unit)
        require_non_negative("commission tier basis points", self.basis_points)


@dataclass(frozen=True, slots=True)
class TieredCommission:
    """A rate that changes with the size of the order.

    **The whole order is charged at the band its size falls in.** That is the
    common retail and futures arrangement, and it is the one shape that can be
    checked against a schedule by eye. The alternative - charging each unit at
    the band it falls in, as an income-tax bracket does - is a different
    schedule, and offering both behind one flag would make a fingerprint that
    named the tiers ambiguous about what it charged.

    The bands are sorted by threshold at construction, so a caller may declare
    them in any order and the model's behaviour does not depend on which.

    Attributes:
        tiers: The bands. At least one, and one must start at or below zero so
            that every order size falls in a band.

    Example:
        >>> model = TieredCommission(
        ...     tiers=(
        ...         CommissionTier(threshold=0.0, per_unit=2.50),
        ...         CommissionTier(threshold=100.0, per_unit=1.50),
        ...     )
        ... )
        >>> model.commission(price=100.0, quantity=10.0, contract_size=1.0)
        25.0
        >>> model.commission(price=100.0, quantity=200.0, contract_size=1.0)
        300.0
    """

    tiers: tuple[CommissionTier, ...]

    def __post_init__(self) -> None:
        """Sort and validate the bands.

        Raises:
            ExecutionConfigurationError: If there are none, if none covers the
                smallest order, or if two share a threshold - which would make
                the charge depend on the order the bands were written in.
        """
        if not self.tiers:
            message = "a tiered commission needs at least one band"
            raise ExecutionConfigurationError(message)
        ordered = tuple(sorted(self.tiers, key=lambda tier: tier.threshold))
        thresholds = [tier.threshold for tier in ordered]
        if len(set(thresholds)) != len(thresholds):
            message = "two commission bands share a threshold"
            raise ExecutionConfigurationError(message, context={"thresholds": thresholds})
        if thresholds[0] > 0:
            message = "the lowest commission band must start at zero"
            raise ExecutionConfigurationError(message, context={"thresholds": thresholds})
        object.__setattr__(self, "tiers", ordered)

    def commission(self, *, price: float, quantity: float, contract_size: float) -> float:
        """Return the charge for this fill.

        Args:
            price: Executed price.
            quantity: Size traded.
            contract_size: Units per contract.

        Returns:
            The whole order charged at the band its size falls in.
        """
        if quantity <= 0:
            return 0.0
        tier = self._band_for(quantity)
        notional = abs(price) * quantity * contract_size
        return tier.per_unit * quantity + notional * tier.basis_points / _BASIS_POINTS

    def _band_for(self, quantity: float) -> CommissionTier:
        """Return the band an order size falls in.

        Args:
            quantity: Size traded, unsigned.

        Returns:
            The highest band whose threshold the size reaches. The bands are
            sorted and the lowest starts at zero, so one always matches.
        """
        chosen = self.tiers[0]
        for tier in self.tiers:
            if quantity >= tier.threshold:
                chosen = tier
            else:
                break
        return chosen

    def fingerprint(self) -> dict[str, Any]:
        """Return the model's identity for the run manifest."""
        return {
            "commission": "tiered",
            "basis": "whole_order",
            "tiers": [
                {
                    "label": tier.label,
                    "threshold": tier.threshold,
                    "per_unit": tier.per_unit,
                    "basis_points": tier.basis_points,
                }
                for tier in self.tiers
            ],
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class MinimumCommission:
    """A floor under any commission model.

    Module 013's per-unit and percentage models carry their own ``minimum``.
    A flat per-order charge and a tiered schedule do not, and every real broker
    has one - a backtest that omits it makes a high-frequency rule look far
    cheaper than it is, and the error grows with the trade count, which is
    precisely where a rule is most likely to look good.

    A floor is not applied to an order that did not trade: zero quantity costs
    nothing, because there was no order to charge for.

    Attributes:
        schedule: The model to floor.
        minimum: The floor per fill, in quote currency.

    Example:
        >>> from aqrp.engine.costs import PercentageCommission
        >>> model = MinimumCommission(schedule=PercentageCommission(basis_points=1.0), minimum=1.0)
        >>> model.commission(price=100.0, quantity=1.0, contract_size=1.0)
        1.0
        >>> model.commission(price=100.0, quantity=0.0, contract_size=1.0)
        0.0
    """

    schedule: Any
    minimum: float
    #: Which optional arguments the wrapped model accepts, resolved once.
    _accepted: tuple[str, ...] = field(default=(), init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        """Validate the floor and the wrapped model, and resolve its signature.

        Raises:
            ExecutionConfigurationError: If the floor is negative or not finite,
                or the wrapped object is not a commission model.
        """
        require_non_negative("minimum commission", self.minimum)
        if not callable(getattr(self.schedule, "commission", None)):
            message = "a minimum commission must wrap a commission model"
            raise ExecutionConfigurationError(
                message, context={"type": type(self.schedule).__name__}
            )
        object.__setattr__(self, "_accepted", optional_commission_arguments(self.schedule))

    def commission(
        self,
        *,
        price: float,
        quantity: float,
        contract_size: float,
        symbol: str = "",
        side: Side | None = None,
    ) -> float:
        """Return the wrapped charge, floored.

        Args:
            price: Executed price.
            quantity: Size traded.
            contract_size: Units per contract.
            symbol: The instrument, forwarded to a model that declares it.
            side: The direction, forwarded on the same terms.

        Returns:
            The charge, at least ``minimum`` whenever anything traded.
        """
        if quantity <= 0:
            return 0.0
        charged = float(
            call_commission_model(
                self.schedule,
                accepted=self._accepted,
                price=price,
                quantity=quantity,
                contract_size=contract_size,
                symbol=symbol,
                side=side,
            )
        )
        return max(charged, self.minimum)

    def fingerprint(self) -> dict[str, Any]:
        """Return the model's identity for the run manifest."""
        return {
            "commission": "minimum",
            "minimum": self.minimum,
            "schedule": fingerprint_of(self.schedule, "commission"),
        }


def call_commission_model(
    schedule: Any,
    *,
    accepted: tuple[str, ...],
    price: float,
    quantity: float,
    contract_size: float,
    symbol: str,
    side: Side | None,
) -> float:
    """Call a commission model, forwarding only the context it declares.

    Args:
        schedule: The commission model.
        accepted: Which optional arguments it takes, already resolved by
            :func:`~aqrp.engine.costs.optional_commission_arguments`. Passed in
            rather than looked up: :func:`inspect.signature` costs microseconds,
            which is nothing once per run and dominates every other cost in the
            charge channel once per fill. Every wrapper here resolves it in
            ``__post_init__``, exactly as
            :class:`~aqrp.engine.costs.CostModel` does - which is the whole
            point of ADR-0019's inspect-once decision, and would be quietly
            undone by resolving it here.
        price: Executed price.
        quantity: Size traded.
        contract_size: Units per contract.
        symbol: The instrument.
        side: The direction.

    Returns:
        The charge.

    A wrapper that composes commission models has the same forwarding problem
    :meth:`~aqrp.engine.costs.CostModel.charge` has, and solves it the same way
    and against the same resolver - so there is one rule about what a commission
    model is called with, rather than two that could drift apart.
    """
    if not accepted:
        return float(
            schedule.commission(price=price, quantity=quantity, contract_size=contract_size)
        )
    available: dict[str, Any] = {"symbol": symbol, "side": side}
    extra = {name: available[name] for name in accepted}
    return float(
        schedule.commission(price=price, quantity=quantity, contract_size=contract_size, **extra)
    )
