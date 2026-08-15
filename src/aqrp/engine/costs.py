"""Transaction costs: the spread, the slippage and the commission.

Three separate models rather than one "cost" number, because a strategy killed
by the spread and a strategy killed by commission need different fixes, and a
single netted figure cannot tell a researcher which one they have. The engine
keeps them apart all the way to the ledger.

**Costs are always adverse.** Every model here returns a magnitude, and the
engine applies it against the direction of the trade: a buy is filled higher, a
sell lower. There is no configuration under which a cost model improves a fill,
because there is no reason to want one and every reason not to make it possible.

**What is here and what is Module 014's.** These are the *reference*
implementations - fixed and proportional spreads, fixed, proportional and
bounded-random slippage, and three commission shapes. They exist because a
protocol with no implementation cannot be tested and an engine with no cost
model cannot run. Module 014 owns the catalogue that a real study wants:
latency, queue position, partial fills driven by traded volume, rejections and
market impact. It implements the same three protocols, so nothing here needed to
change for it to arrive - and nothing here should be extended in its place.
See ``docs/adr/0018-the-engine-declares-the-protocols-it-consumes.md``.

The one exception is :meth:`CostModel.charge`, which now forwards the instrument
and the direction to a commission model that declares them. A symbol-specific
schedule and a regulatory fee levied on sales alone are not expressible without
them, and the spread and slippage protocols already receive both. Models that do
not declare them - every one in this module - are called exactly as before; see
``docs/adr/0019-module-014-extends-two-module-013-seams.md``.

**Randomness is seeded or absent.** :class:`RandomSlippage` takes a root seed
and derives its generator through :func:`~aqrp.core.determinism.derive_seed`, so
two runs of the same request produce the same fills. A cost model that read the
global random state would make every result unreproducible while looking
perfectly reasonable.
"""

from __future__ import annotations

import inspect
import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.core.determinism import derive_seed
from aqrp.core.errors import ValidationError

if TYPE_CHECKING:
    from aqrp.domain.enums import Side
    from aqrp.engine.specs import BarSnapshot, TradingSpec

__all__ = [
    "CostModel",
    "FixedCommission",
    "FixedSlippage",
    "FixedSpread",
    "NoCommission",
    "NoSlippage",
    "NoSpread",
    "PerUnitCommission",
    "PercentageCommission",
    "PercentageSlippage",
    "RandomSlippage",
    "RelativeSpread",
    "TickSlippage",
    "optional_commission_arguments",
]

#: Basis points in one, for converting a rate expressed in bps.
_BASIS_POINTS = 10_000.0


# ==============================================================================
# Spread
# ==============================================================================
@dataclass(frozen=True, slots=True)
class NoSpread:
    """A frictionless quote: mid price for both sides.

    Correct for a study of a mid-price series where the spread is modelled
    elsewhere, and a fiction anywhere else. It is offered because the
    alternative - a default spread nobody chose - would be a fiction that is
    harder to notice.

    Example:
        >>> NoSpread().half_spread(price=1.2)
        0.0
    """

    def half_spread(self, *, price: float, bar: BarSnapshot | None = None) -> float:
        """Return zero.

        Args:
            price: The reference price. Unused.
            bar: The bar being traded. Unused.

        Returns:
            ``0.0``.
        """
        del price, bar
        return 0.0

    def fingerprint(self) -> dict[str, Any]:
        """Return the model's identity for the run manifest."""
        return {"spread": "none"}


@dataclass(frozen=True, slots=True)
class FixedSpread:
    """A constant spread in price units.

    Attributes:
        points: The full bid-ask spread, in price units. Half is applied to each
            side, which is what makes a round trip cost exactly one spread.

    Example:
        >>> FixedSpread(points=0.0002).half_spread(price=1.2)
        0.0001
    """

    points: float

    def __post_init__(self) -> None:
        """Validate the spread.

        Raises:
            ValidationError: If the spread is negative or not finite. A negative
                spread pays the strategy to trade, which is the one thing a cost
                model must never do.
        """
        _require_non_negative("spread points", self.points)

    def half_spread(self, *, price: float, bar: BarSnapshot | None = None) -> float:
        """Return half the configured spread.

        Args:
            price: The reference price. Unused.
            bar: The bar being traded. Unused.

        Returns:
            Half the spread, in price units.
        """
        del price, bar
        return self.points / 2.0

    def fingerprint(self) -> dict[str, Any]:
        """Return the model's identity for the run manifest."""
        return {"spread": "fixed", "points": self.points}


@dataclass(frozen=True, slots=True)
class RelativeSpread:
    """A spread proportional to the price.

    Attributes:
        basis_points: The full spread, in basis points of the traded price.

    Example:
        >>> round(RelativeSpread(basis_points=2.0).half_spread(price=100.0), 4)
        0.01
    """

    basis_points: float

    def __post_init__(self) -> None:
        """Validate the spread.

        Raises:
            ValidationError: If it is negative or not finite.
        """
        _require_non_negative("spread basis points", self.basis_points)

    def half_spread(self, *, price: float, bar: BarSnapshot | None = None) -> float:
        """Return half the spread at this price.

        Args:
            price: The reference price.
            bar: The bar being traded. Unused.

        Returns:
            Half the spread, in price units.
        """
        del bar
        return abs(price) * self.basis_points / _BASIS_POINTS / 2.0

    def fingerprint(self) -> dict[str, Any]:
        """Return the model's identity for the run manifest."""
        return {"spread": "relative", "basis_points": self.basis_points}


# ==============================================================================
# Slippage
# ==============================================================================
@dataclass(frozen=True, slots=True)
class NoSlippage:
    """Fills exactly at the reference price.

    Example:
        >>> NoSlippage().slippage(price=1.2, quantity=1.0)
        0.0
    """

    def slippage(
        self,
        *,
        price: float,
        quantity: float,
        bar: BarSnapshot | None = None,
        spec: TradingSpec | None = None,
        side: Side | None = None,
        sequence: int = 0,
    ) -> float:
        """Return zero.

        Args:
            price: Reference price. Unused.
            quantity: Size. Unused.
            bar: The bar. Unused.
            spec: The instrument. Unused.
            side: The direction. Unused.
            sequence: Deterministic draw index. Unused.

        Returns:
            ``0.0``.
        """
        del price, quantity, bar, spec, side, sequence
        return 0.0

    def fingerprint(self) -> dict[str, Any]:
        """Return the model's identity for the run manifest."""
        return {"slippage": "none"}


@dataclass(frozen=True, slots=True)
class FixedSlippage:
    """A constant adverse move in price units.

    Attributes:
        points: How far the fill is worse than the reference, in price units.

    Example:
        >>> FixedSlippage(points=0.0001).slippage(price=1.2, quantity=1.0)
        0.0001
    """

    points: float

    def __post_init__(self) -> None:
        """Validate the slippage.

        Raises:
            ValidationError: If it is negative or not finite.
        """
        _require_non_negative("slippage points", self.points)

    def slippage(
        self,
        *,
        price: float,
        quantity: float,
        bar: BarSnapshot | None = None,
        spec: TradingSpec | None = None,
        side: Side | None = None,
        sequence: int = 0,
    ) -> float:
        """Return the configured slippage.

        Args:
            price: Reference price. Unused.
            quantity: Size. Unused.
            bar: The bar. Unused.
            spec: The instrument. Unused.
            side: The direction. Unused.
            sequence: Deterministic draw index. Unused.

        Returns:
            The slippage magnitude, in price units.
        """
        del price, quantity, bar, spec, side, sequence
        return self.points

    def fingerprint(self) -> dict[str, Any]:
        """Return the model's identity for the run manifest."""
        return {"slippage": "fixed", "points": self.points}


@dataclass(frozen=True, slots=True)
class TickSlippage:
    """Slippage measured in the instrument's ticks.

    The shape most execution desks actually quote, and the one that stays
    meaningful across instruments: "one tick" means the same thing on ES and on
    EURUSD, while "0.25" does not.

    Attributes:
        ticks: How many ticks worse than the reference the fill is.

    Example:
        >>> from aqrp.engine.specs import TradingSpec
        >>> spec = TradingSpec.futures("ES", tick_size=0.25, contract_size=50.0)
        >>> TickSlippage(ticks=1.0).slippage(price=5000.0, quantity=1.0, spec=spec)
        0.25
    """

    ticks: float

    def __post_init__(self) -> None:
        """Validate the slippage.

        Raises:
            ValidationError: If it is negative or not finite.
        """
        _require_non_negative("slippage ticks", self.ticks)

    def slippage(
        self,
        *,
        price: float,
        quantity: float,
        bar: BarSnapshot | None = None,
        spec: TradingSpec | None = None,
        side: Side | None = None,
        sequence: int = 0,
    ) -> float:
        """Return the slippage in price units.

        Args:
            price: Reference price. Unused.
            quantity: Size. Unused.
            bar: The bar. Unused.
            spec: The instrument, whose tick size converts ticks to price.
            side: The direction. Unused.
            sequence: Deterministic draw index. Unused.

        Returns:
            ``ticks * tick_size``, or ``0.0`` when no instrument was supplied -
            the honest answer, since ticks have no meaning without one.
        """
        del price, quantity, bar, side, sequence
        if spec is None:
            return 0.0
        return self.ticks * spec.instrument.tick_size

    def fingerprint(self) -> dict[str, Any]:
        """Return the model's identity for the run manifest."""
        return {"slippage": "tick", "ticks": self.ticks}


@dataclass(frozen=True, slots=True)
class PercentageSlippage:
    """Slippage proportional to the traded price.

    Attributes:
        basis_points: Adverse move as basis points of the reference price.

    Example:
        >>> PercentageSlippage(basis_points=1.0).slippage(price=100.0, quantity=1.0)
        0.01
    """

    basis_points: float

    def __post_init__(self) -> None:
        """Validate the slippage.

        Raises:
            ValidationError: If it is negative or not finite.
        """
        _require_non_negative("slippage basis points", self.basis_points)

    def slippage(
        self,
        *,
        price: float,
        quantity: float,
        bar: BarSnapshot | None = None,
        spec: TradingSpec | None = None,
        side: Side | None = None,
        sequence: int = 0,
    ) -> float:
        """Return the slippage in price units.

        Args:
            price: Reference price.
            quantity: Size. Unused.
            bar: The bar. Unused.
            spec: The instrument. Unused.
            side: The direction. Unused.
            sequence: Deterministic draw index. Unused.

        Returns:
            The adverse move, in price units.
        """
        del quantity, bar, spec, side, sequence
        return abs(price) * self.basis_points / _BASIS_POINTS


@dataclass(frozen=True, slots=True)
class RandomSlippage:
    """Slippage drawn uniformly from ``[0, maximum]``, deterministically.

    The only stochastic component the engine ships, and it exists as much to
    prove the seeding contract as to model anything: a run's manifest records
    the root seed, the draw is derived from that seed and the *fill sequence
    number*, and two runs of the same request therefore produce byte-identical
    fills. Nothing here touches the global random state.

    Attributes:
        maximum_points: Upper bound of the draw, in price units.
        seed: Root seed for the run. Supplied by the engine from the request.
        namespace: Derivation namespace, so this model's draws are independent
            of every other consumer of randomness in the run.

    Example:
        >>> model = RandomSlippage(maximum_points=0.001, seed=20260812)
        >>> first = model.slippage(price=1.2, quantity=1.0, sequence=1)
        >>> first == model.slippage(price=1.2, quantity=1.0, sequence=1)
        True
        >>> 0.0 <= first <= 0.001
        True
    """

    maximum_points: float
    seed: int = 0
    namespace: str = "engine.slippage"

    def __post_init__(self) -> None:
        """Validate the bound.

        Raises:
            ValidationError: If it is negative or not finite.
        """
        _require_non_negative("maximum slippage points", self.maximum_points)

    def slippage(
        self,
        *,
        price: float,
        quantity: float,
        bar: BarSnapshot | None = None,
        spec: TradingSpec | None = None,
        side: Side | None = None,
        sequence: int = 0,
    ) -> float:
        """Return a deterministic draw for this fill.

        Args:
            price: Reference price. Unused.
            quantity: Size. Unused.
            bar: The bar. Unused.
            spec: The instrument. Unused.
            side: The direction. Unused.
            sequence: The fill's sequence number in the run. The draw is a pure
                function of it and the root seed, so re-running produces the
                same number and re-ordering unrelated work does not shift it.

        Returns:
            A value in ``[0, maximum_points]``.
        """
        del price, quantity, bar, spec, side
        import random  # noqa: PLC0415 - local: nothing else in the engine draws

        generator = random.Random(derive_seed(self.seed, self.namespace, str(sequence)))  # noqa: S311
        return generator.uniform(0.0, self.maximum_points)

    def fingerprint(self) -> dict[str, Any]:
        """Return the model's identity for the run manifest."""
        return {
            "slippage": "random_uniform",
            "maximum_points": self.maximum_points,
            "seed": self.seed,
            "namespace": self.namespace,
        }


# ==============================================================================
# Commission
# ==============================================================================
@dataclass(frozen=True, slots=True)
class NoCommission:
    """Free execution.

    Example:
        >>> NoCommission().commission(price=1.2, quantity=1.0, contract_size=1.0)
        0.0
    """

    def commission(self, *, price: float, quantity: float, contract_size: float) -> float:
        """Return zero.

        Args:
            price: Executed price. Unused.
            quantity: Size. Unused.
            contract_size: Units per contract. Unused.

        Returns:
            ``0.0``.
        """
        del price, quantity, contract_size
        return 0.0

    def fingerprint(self) -> dict[str, Any]:
        """Return the model's identity for the run manifest."""
        return {"commission": "none"}


@dataclass(frozen=True, slots=True)
class FixedCommission:
    """A flat charge per order, regardless of size.

    Attributes:
        amount: Charge per executed order, in quote currency.

    Example:
        >>> FixedCommission(amount=1.0).commission(price=100.0, quantity=7.0, contract_size=1.0)
        1.0
    """

    amount: float

    def __post_init__(self) -> None:
        """Validate the charge.

        Raises:
            ValidationError: If it is negative or not finite.
        """
        _require_non_negative("commission amount", self.amount)

    def commission(self, *, price: float, quantity: float, contract_size: float) -> float:
        """Return the flat charge.

        Args:
            price: Executed price. Unused.
            quantity: Size. Unused.
            contract_size: Units per contract. Unused.

        Returns:
            The charge, or ``0.0`` when nothing traded.
        """
        del price, contract_size
        return self.amount if quantity > 0 else 0.0

    def fingerprint(self) -> dict[str, Any]:
        """Return the model's identity for the run manifest."""
        return {"commission": "fixed", "amount": self.amount}


@dataclass(frozen=True, slots=True)
class PerUnitCommission:
    """A charge per contract or lot, with an optional floor.

    Attributes:
        amount: Charge per unit of quantity, in quote currency.
        minimum: Floor per order. Real brokers have one, and a backtest that
            omits it makes a high-frequency rule look far cheaper than it is.

    Example:
        >>> model = PerUnitCommission(amount=2.5, minimum=5.0)
        >>> model.commission(price=100.0, quantity=1.0, contract_size=1.0)
        5.0
        >>> model.commission(price=100.0, quantity=4.0, contract_size=1.0)
        10.0
    """

    amount: float
    minimum: float = 0.0

    def __post_init__(self) -> None:
        """Validate the charges.

        Raises:
            ValidationError: If either is negative or not finite.
        """
        _require_non_negative("commission amount", self.amount)
        _require_non_negative("commission minimum", self.minimum)

    def commission(self, *, price: float, quantity: float, contract_size: float) -> float:
        """Return the charge for this fill.

        Args:
            price: Executed price. Unused.
            quantity: Size traded.
            contract_size: Units per contract. Unused - the charge is per
                contract, not per unit of the underlying.

        Returns:
            The charge, floored at ``minimum``.
        """
        del price, contract_size
        if quantity <= 0:
            return 0.0
        return max(self.amount * quantity, self.minimum)

    def fingerprint(self) -> dict[str, Any]:
        """Return the model's identity for the run manifest."""
        return {"commission": "per_unit", "amount": self.amount, "minimum": self.minimum}


@dataclass(frozen=True, slots=True)
class PercentageCommission:
    """A charge proportional to the traded notional.

    Attributes:
        basis_points: Charge as basis points of notional.
        minimum: Floor per order, in quote currency.

    Example:
        >>> model = PercentageCommission(basis_points=10.0)
        >>> model.commission(price=100.0, quantity=2.0, contract_size=1.0)
        0.2
    """

    basis_points: float
    minimum: float = 0.0

    def __post_init__(self) -> None:
        """Validate the charges.

        Raises:
            ValidationError: If either is negative or not finite.
        """
        _require_non_negative("commission basis points", self.basis_points)
        _require_non_negative("commission minimum", self.minimum)

    def commission(self, *, price: float, quantity: float, contract_size: float) -> float:
        """Return the charge for this fill.

        Args:
            price: Executed price.
            quantity: Size traded.
            contract_size: Units per contract.

        Returns:
            The charge on the notional, floored at ``minimum``.
        """
        if quantity <= 0:
            return 0.0
        notional = abs(price) * quantity * contract_size
        return max(notional * self.basis_points / _BASIS_POINTS, self.minimum)

    def fingerprint(self) -> dict[str, Any]:
        """Return the model's identity for the run manifest."""
        return {
            "commission": "percentage",
            "basis_points": self.basis_points,
            "minimum": self.minimum,
        }


# ==============================================================================
# The bundle
# ==============================================================================
@dataclass(frozen=True, slots=True, kw_only=True)
class CostModel:
    """The three cost components a run applies, as one value.

    Attributes:
        spread: How far the tradeable price sits from the reference.
        slippage: How much worse than that the fill is.
        commission: What the venue charges.

    Example:
        >>> costs = CostModel(
        ...     spread=FixedSpread(points=0.0002),
        ...     slippage=FixedSlippage(points=0.0001),
        ...     commission=PerUnitCommission(amount=3.0),
        ... )
        >>> round(costs.price_adjustment(price=1.2), 6)
        0.0002
        >>> costs.charge(price=1.2, quantity=2.0, contract_size=100000.0)
        6.0
    """

    spread: Any = field(default_factory=NoSpread)
    slippage: Any = field(default_factory=NoSlippage)
    commission: Any = field(default_factory=NoCommission)
    #: Which of the optional commission arguments the bound model accepts,
    #: resolved once at construction. Not part of the bundle's identity or its
    #: equality: it is a property of the model already recorded in ``spread``,
    #: ``slippage`` and ``commission``, not a separate setting.
    _commission_context: tuple[str, ...] = field(default=(), init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        """Resolve which optional arguments the commission model accepts.

        Done once, here, rather than per fill: :func:`inspect.signature` on
        every leg of a ten-million-bar run would cost more than the whole cost
        model. See :class:`~aqrp.engine.protocols.CommissionModel` for why the
        arguments are optional at all.
        """
        object.__setattr__(
            self, "_commission_context", optional_commission_arguments(self.commission)
        )

    def half_spread(self, *, price: float, bar: BarSnapshot | None = None) -> float:
        """Return the half spread at a price.

        Args:
            price: The reference price.
            bar: The bar being traded.

        Returns:
            Half the bid-ask spread, in price units.
        """
        return float(self.spread.half_spread(price=price, bar=bar))

    def slip(
        self,
        *,
        price: float,
        quantity: float,
        bar: BarSnapshot | None = None,
        spec: TradingSpec | None = None,
        side: Side | None = None,
        sequence: int = 0,
    ) -> float:
        """Return the slippage for a fill.

        Args:
            price: The reference price.
            quantity: Size traded.
            bar: The bar being traded.
            spec: The instrument.
            side: The direction.
            sequence: The fill's sequence number, for a seeded model.

        Returns:
            The adverse move, in price units.
        """
        return float(
            self.slippage.slippage(
                price=price,
                quantity=quantity,
                bar=bar,
                spec=spec,
                side=side,
                sequence=sequence,
            )
        )

    def price_adjustment(
        self,
        *,
        price: float,
        quantity: float = 1.0,
        bar: BarSnapshot | None = None,
        spec: TradingSpec | None = None,
        side: Side | None = None,
        sequence: int = 0,
    ) -> float:
        """Return the total adverse move applied to a fill.

        Args:
            price: The reference price.
            quantity: Size traded.
            bar: The bar being traded.
            spec: The instrument.
            side: The direction.
            sequence: The fill's sequence number.

        Returns:
            Half spread plus slippage, in price units. Always non-negative; the
            engine applies it against the direction of the trade.
        """
        return self.half_spread(price=price, bar=bar) + self.slip(
            price=price, quantity=quantity, bar=bar, spec=spec, side=side, sequence=sequence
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
        """Return the commission for a fill.

        Args:
            price: Executed price.
            quantity: Size traded.
            contract_size: Units per contract.
            symbol: The instrument. Forwarded only to a model that declares it;
                every reference model here does not, and is called exactly as it
                was before this argument existed.
            side: The direction, forwarded on the same terms.

        Returns:
            The charge in quote currency.
        """
        if not self._commission_context:
            return float(
                self.commission.commission(
                    price=price, quantity=quantity, contract_size=contract_size
                )
            )
        available: dict[str, Any] = {"symbol": symbol, "side": side}
        extra = {name: available[name] for name in self._commission_context}
        return float(
            self.commission.commission(
                price=price, quantity=quantity, contract_size=contract_size, **extra
            )
        )

    def fingerprint(self) -> dict[str, Any]:
        """Return the bundle's identity, for the run manifest.

        Returns:
            A JSON-serialisable mapping identifying all three components. Two
            runs whose cost fingerprints differ are not comparable, and this is
            what lets a reader see that at a glance.
        """
        return {
            **_fingerprint_of(self.spread, "spread"),
            **_fingerprint_of(self.slippage, "slippage"),
            **_fingerprint_of(self.commission, "commission"),
        }

    @classmethod
    def frictionless(cls) -> CostModel:
        """Return a cost model that charges nothing.

        Returns:
            The zero-cost bundle. Useful for isolating a rule's raw signal and
            for reference fixtures whose arithmetic must be checkable by hand;
            never appropriate for a result anyone acts on.
        """
        return cls()

    @classmethod
    def retail_forex(cls, *, spread_points: float = 0.0002, per_lot: float = 7.0) -> CostModel:
        """Return a plausible retail spot-FX cost model.

        Args:
            spread_points: Full spread in price units; two pips by default.
            per_lot: Round-turn commission per standard lot.

        Returns:
            The bundle. A starting point to be replaced with a broker's actual
            terms, not a claim about any particular broker.
        """
        return cls(
            spread=FixedSpread(points=spread_points),
            slippage=FixedSlippage(points=spread_points / 4.0),
            commission=PerUnitCommission(amount=per_lot / 2.0),
        )


def _fingerprint_of(model: Any, kind: str) -> dict[str, Any]:
    """Return a model's fingerprint, falling back to its class name.

    Args:
        model: The cost component.
        kind: Which component it is, for the fallback key.

    Returns:
        The component's ``fingerprint()``, or its class name when it does not
        publish one. A third-party model without a fingerprint still leaves a
        trace in the manifest rather than vanishing from it.
    """
    fingerprint = getattr(model, "fingerprint", None)
    if callable(fingerprint):
        result = fingerprint()
        if isinstance(result, dict):
            return dict(result)
    return {kind: type(model).__name__}


#: The optional context :meth:`CostModel.charge` will forward to a commission
#: model that declares it. Deliberately short: every name here is a promise the
#: engine must keep for every model, and one that no model reads is dead weight
#: in a protocol that Module 014 and every third party implements.
_OPTIONAL_COMMISSION_ARGUMENTS: tuple[str, ...] = ("symbol", "side")


def optional_commission_arguments(model: Any) -> tuple[str, ...]:
    """Return which optional arguments a commission model accepts.

    Args:
        model: The commission model.

    Returns:
        The subset of :data:`_OPTIONAL_COMMISSION_ARGUMENTS` its ``commission``
        method declares, in declaration order; everything, when it accepts
        ``**kwargs``; nothing, when its signature cannot be read. Resolved by
        inspection rather than by calling and catching ``TypeError``, because
        catching would also swallow a ``TypeError`` raised *inside* a model and
        turn a real bug into a silently different cost.

    Example:
        >>> optional_commission_arguments(NoCommission())
        ()
    """
    method = getattr(model, "commission", None)
    if method is None:
        return ()
    try:
        parameters = inspect.signature(method).parameters
    except (TypeError, ValueError):  # pragma: no cover - builtins and C callables
        return ()
    if any(parameter.kind is inspect.Parameter.VAR_KEYWORD for parameter in parameters.values()):
        return _OPTIONAL_COMMISSION_ARGUMENTS
    return tuple(name for name in _OPTIONAL_COMMISSION_ARGUMENTS if name in parameters)


def _require_non_negative(name: str, value: float) -> None:
    """Refuse a cost parameter that is negative or not finite.

    Args:
        name: The parameter's name, for the message.
        value: The supplied value.

    Raises:
        ValidationError: If the value is negative, ``nan`` or infinite. A
            negative cost pays a strategy to trade; a ``nan`` cost propagates
            into every subsequent equity point and turns the whole curve into
            ``nan`` several hundred bars after the mistake was made.
    """
    if not math.isfinite(value) or value < 0:
        message = "cost parameters must be non-negative, finite numbers"
        raise ValidationError(message, context={"parameter": name, "value": repr(value)})
