"""How much of an order one bar can absorb.

The constraint that turns a backtest from an arithmetic exercise into a claim
about something that could have been traded. A rule sized at ten thousand lots
in an instrument that trades three hundred a bar is not a rule with a large
position; it is a rule with no fills, and an engine that filled it anyway has
tested nothing.

**Capacity, never price.** Every model here returns a quantity and a reason. A
liquidity model that could also move the fill price would be a second, hidden
cost channel, and the cost it charged would appear in no breakdown. What a
constraint does is refuse or reduce; what it never does is charge.

**No volume is not zero volume.** An OHLCV bar reporting ``0`` may mean the
instrument did not trade or may mean the feed does not publish volume - most
retail FX among them - and nothing in the bar distinguishes the two. A model
that treated them alike would silently disable every FX backtest, so the choice
is the caller's, is stated as a :class:`~aqrp.execution.enums.LiquidityFallback`
on each model, and defaults to applying no constraint. That default is the
permissive one, which is unusual for this platform and is deliberate: the
conservative alternative fails *closed* on data that is perfectly good, and a
backtest that silently stopped trading is far harder to diagnose than one whose
liquidity model plainly did nothing.

**One known limitation, stated here and in ``docs/EXECUTION.md``.** A cap is
applied per order, not as a budget shared across the orders competing for one
bar. Two orders on the same bar may each take the full participation cap, so a
run with many simultaneous orders in one instrument fills more than a single
book would have allowed. Keeping the models pure functions of order, bar and
instrument is what makes a recorded stream re-costable, and a shared budget
would make a fill depend on which other orders happened to exist - the
completion criterion Module 014 is held to. The error is in the optimistic
direction and is not hidden.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aqrp.execution.checks import require_fraction, require_non_negative, require_positive
from aqrp.execution.enums import LiquidityFallback
from aqrp.execution.identity import fingerprint_of

if TYPE_CHECKING:
    from aqrp.engine.specs import BarSnapshot, TradingSpec

__all__ = [
    "CompositeLiquidity",
    "LiquidityDecision",
    "MaxOrderSize",
    "MaxQuantityPerBar",
    "MinimumVolume",
    "ParticipationLimit",
    "UnlimitedLiquidity",
]

#: The capacity of a model that imposes no constraint. Infinite rather than a
#: large number: the caller takes ``min(remaining, capacity)``, and a finite
#: sentinel would silently become a cap for an order larger than it.
UNLIMITED = math.inf


@dataclass(frozen=True, slots=True, kw_only=True)
class LiquidityDecision:
    """What a liquidity model concluded about one order on one bar.

    Attributes:
        quantity: How much the bar can absorb, unsigned. May be
            :data:`UNLIMITED`.
        refused: Whether the order should be refused outright rather than
            partially filled or left to rest. A refusal is recorded in the order
            ledger with
            :attr:`~aqrp.engine.enums.RejectionReason.INSUFFICIENT_LIQUIDITY`.
        note: Why, for the ledger. Written for a reader who is asking why their
            orders stopped filling.

    Example:
        >>> LiquidityDecision.unlimited().quantity == UNLIMITED
        True
        >>> LiquidityDecision.refuse("order above the declared threshold").refused
        True
    """

    quantity: float = UNLIMITED
    refused: bool = False
    note: str = ""

    @classmethod
    def unlimited(cls) -> LiquidityDecision:
        """Return the decision meaning "this bar constrains nothing"."""
        return cls()

    @classmethod
    def of(cls, quantity: float, note: str = "") -> LiquidityDecision:
        """Return a capacity.

        Args:
            quantity: What the bar can absorb, unsigned.
            note: Why, for the ledger.

        Returns:
            The decision.
        """
        return cls(quantity=max(0.0, quantity), note=note)

    @classmethod
    def refuse(cls, note: str) -> LiquidityDecision:
        """Return a refusal.

        Args:
            note: Why, for the ledger.

        Returns:
            The decision.
        """
        return cls(quantity=0.0, refused=True, note=note)


@dataclass(frozen=True, slots=True)
class UnlimitedLiquidity:
    """Every bar absorbs any order, in full.

    Module 013's behaviour and this package's default. Defensible for a study at
    sizes far below what the instrument trades, and a fiction above that - which
    is why it is a named model with a fingerprint rather than the absence of one.
    A manifest that recorded no liquidity model and a manifest that recorded this
    one would otherwise be indistinguishable, and only the second is a statement.

    Example:
        >>> UnlimitedLiquidity().fingerprint()
        {'liquidity': 'unlimited'}
    """

    def capacity(
        self, *, quantity: float, bar: BarSnapshot, spec: TradingSpec
    ) -> LiquidityDecision:
        """Return an unconstrained capacity.

        Args:
            quantity: Size still working. Unused.
            bar: The bar. Unused.
            spec: The instrument. Unused.

        Returns:
            :meth:`LiquidityDecision.unlimited`.
        """
        del quantity, bar, spec
        return LiquidityDecision.unlimited()

    def fingerprint(self) -> dict[str, Any]:
        """Return the model's identity for the run manifest."""
        return {"liquidity": "unlimited"}


@dataclass(frozen=True, slots=True, kw_only=True)
class ParticipationLimit:
    """A fill may take at most a stated fraction of the bar's volume.

    The standard constraint, and the one that most often changes a result. A rate
    of ``0.1`` says the strategy could have been one tenth of everything that
    traded in that bar, which for most instruments is already optimistic.

    Attributes:
        maximum_participation: The fraction, in ``(0, 1]``.
        without_volume: What to do on a bar with no usable volume.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.engine.specs import BarSnapshot, TradingSpec
        >>> bar = BarSnapshot(
        ...     symbol="ES",
        ...     index=0,
        ...     timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        ...     open=100.0,
        ...     high=100.0,
        ...     low=100.0,
        ...     close=100.0,
        ...     volume=500.0,
        ... )
        >>> spec = TradingSpec.futures("ES", tick_size=0.25, contract_size=50.0)
        >>> ParticipationLimit(maximum_participation=0.1).capacity(
        ...     quantity=200.0, bar=bar, spec=spec
        ... ).quantity
        50.0
    """

    maximum_participation: float
    without_volume: LiquidityFallback = LiquidityFallback.IGNORE

    def __post_init__(self) -> None:
        """Validate the rate.

        Raises:
            ExecutionConfigurationError: If it is outside ``(0, 1]``.
        """
        require_fraction("maximum participation", self.maximum_participation)

    def capacity(
        self, *, quantity: float, bar: BarSnapshot, spec: TradingSpec
    ) -> LiquidityDecision:
        """Return the fraction of the bar's volume this order may take.

        Args:
            quantity: Size still working. Unused - the cap is a property of the
                bar, and the caller takes the smaller of the two.
            bar: The bar, whose volume is the base.
            spec: The instrument. Unused.

        Returns:
            The capacity, or the configured fallback when the bar reports no
            usable volume.
        """
        del quantity, spec
        if not math.isfinite(bar.volume) or bar.volume <= 0:
            return _fallback(
                self.without_volume,
                f"{bar.symbol} reported no volume at bar {bar.index}",
            )
        return LiquidityDecision.of(
            bar.volume * self.maximum_participation,
            f"capped at {self.maximum_participation:g} of {bar.volume:g} traded",
        )

    def fingerprint(self) -> dict[str, Any]:
        """Return the model's identity for the run manifest."""
        return {
            "liquidity": "participation",
            "maximum_participation": self.maximum_participation,
            "without_volume": str(self.without_volume),
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class MaxQuantityPerBar:
    """A fill may not exceed a stated size on any one bar.

    An absolute cap rather than a relative one, for an instrument whose volume
    is not published or not trustworthy but whose tradeable size a desk knows
    from experience. The remainder rests and continues on later bars, under the
    order's time in force.

    Attributes:
        maximum: The largest quantity one bar may absorb, unsigned.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.engine.specs import BarSnapshot, TradingSpec
        >>> bar = BarSnapshot(
        ...     symbol="X",
        ...     index=0,
        ...     timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        ...     open=1.0,
        ...     high=1.0,
        ...     low=1.0,
        ...     close=1.0,
        ...     volume=0.0,
        ... )
        >>> MaxQuantityPerBar(maximum=5.0).capacity(
        ...     quantity=12.0, bar=bar, spec=TradingSpec.equity("X")
        ... ).quantity
        5.0
    """

    maximum: float

    def __post_init__(self) -> None:
        """Validate the cap.

        Raises:
            ExecutionConfigurationError: If it is not positive and finite. A cap
                of zero is a switch that disables trading, and a caller who
                means that should not reach for a liquidity model to express it.
        """
        require_positive("maximum quantity per bar", self.maximum)

    def capacity(
        self, *, quantity: float, bar: BarSnapshot, spec: TradingSpec
    ) -> LiquidityDecision:
        """Return the per-bar cap.

        Args:
            quantity: Size still working. Unused.
            bar: The bar. Unused.
            spec: The instrument. Unused.

        Returns:
            The cap.
        """
        del quantity, bar, spec
        return LiquidityDecision.of(self.maximum, f"capped at {self.maximum:g} per bar")

    def fingerprint(self) -> dict[str, Any]:
        """Return the model's identity for the run manifest."""
        return {"liquidity": "max_quantity_per_bar", "maximum": self.maximum}


@dataclass(frozen=True, slots=True, kw_only=True)
class MinimumVolume:
    """A bar too thin to trade in refuses the order rather than filling it.

    Different from a participation cap: this does not scale the fill down, it
    declares the bar untradeable below a threshold. The shape that matches a
    venue where a quote exists but nothing is behind it.

    Attributes:
        minimum: The volume a bar must report to be tradeable.
        when_below: What to do when it does not - refuse the order or leave it
            resting. Refusing by default, because a threshold a caller took the
            trouble to declare is a statement that the bar is not tradeable.
        without_volume: What to do on a bar reporting no volume at all, which is
            the ambiguous case the module docstring describes.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.engine.specs import BarSnapshot, TradingSpec
        >>> bar = BarSnapshot(
        ...     symbol="X",
        ...     index=3,
        ...     timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        ...     open=1.0,
        ...     high=1.0,
        ...     low=1.0,
        ...     close=1.0,
        ...     volume=5.0,
        ... )
        >>> MinimumVolume(minimum=100.0).capacity(
        ...     quantity=1.0, bar=bar, spec=TradingSpec.equity("X")
        ... ).refused
        True
    """

    minimum: float
    when_below: LiquidityFallback = LiquidityFallback.REFUSE
    without_volume: LiquidityFallback = LiquidityFallback.IGNORE

    def __post_init__(self) -> None:
        """Validate the threshold.

        Raises:
            ExecutionConfigurationError: If it is negative or not finite.
        """
        require_non_negative("minimum volume", self.minimum)

    def capacity(
        self, *, quantity: float, bar: BarSnapshot, spec: TradingSpec
    ) -> LiquidityDecision:
        """Return whether the bar is thick enough to trade in.

        Args:
            quantity: Size still working. Unused.
            bar: The bar, whose volume is tested.
            spec: The instrument. Unused.

        Returns:
            An unconstrained capacity when the bar clears the threshold, and the
            configured fallback when it does not.
        """
        del quantity, spec
        if not math.isfinite(bar.volume) or bar.volume <= 0:
            return _fallback(
                self.without_volume, f"{bar.symbol} reported no volume at bar {bar.index}"
            )
        if bar.volume < self.minimum:
            return _fallback(
                self.when_below,
                f"{bar.symbol} traded {bar.volume:g} at bar {bar.index}, "
                f"below the {self.minimum:g} threshold",
            )
        return LiquidityDecision.unlimited()

    def fingerprint(self) -> dict[str, Any]:
        """Return the model's identity for the run manifest."""
        return {
            "liquidity": "minimum_volume",
            "minimum": self.minimum,
            "when_below": str(self.when_below),
            "without_volume": str(self.without_volume),
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class MaxOrderSize:
    """An order above a stated size is refused outright, not trimmed.

    The order-size threshold. It refuses rather than caps because the two model
    different things: a cap says "you get part of it now", and a threshold says
    "an order this large would not have been accepted". Trimming a five-thousand
    lot order to fifty and reporting a fill would be the more flattering reading
    and the wrong one.

    Attributes:
        maximum: The largest order the venue accepts, unsigned.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.engine.specs import BarSnapshot, TradingSpec
        >>> bar = BarSnapshot(
        ...     symbol="X",
        ...     index=0,
        ...     timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        ...     open=1.0,
        ...     high=1.0,
        ...     low=1.0,
        ...     close=1.0,
        ...     volume=1.0,
        ... )
        >>> MaxOrderSize(maximum=100.0).capacity(
        ...     quantity=250.0, bar=bar, spec=TradingSpec.equity("X")
        ... ).refused
        True
    """

    maximum: float

    def __post_init__(self) -> None:
        """Validate the threshold.

        Raises:
            ExecutionConfigurationError: If it is not positive and finite.
        """
        require_positive("maximum order size", self.maximum)

    def capacity(
        self, *, quantity: float, bar: BarSnapshot, spec: TradingSpec
    ) -> LiquidityDecision:
        """Refuse an order above the threshold.

        Args:
            quantity: Size still working, unsigned.
            bar: The bar. Unused.
            spec: The instrument. Unused.

        Returns:
            A refusal for an order above the threshold, and an unconstrained
            capacity otherwise.
        """
        del bar, spec
        if quantity > self.maximum:
            return LiquidityDecision.refuse(
                f"order of {quantity:g} exceeds the {self.maximum:g} venue threshold"
            )
        return LiquidityDecision.unlimited()

    def fingerprint(self) -> dict[str, Any]:
        """Return the model's identity for the run manifest."""
        return {"liquidity": "max_order_size", "maximum": self.maximum}


@dataclass(frozen=True, slots=True)
class CompositeLiquidity:
    """Several constraints at once: the tightest wins, and any refusal wins.

    Constraints compose by intersection because that is what constraints do. A
    refusal from any component refuses the order, and the note names the
    component that refused - so a run whose orders stopped filling says *which*
    limit stopped them rather than that some limit did.

    Attributes:
        models: The constraints, in declaration order. The order affects only
            which note a refusal carries, never the outcome.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.engine.specs import BarSnapshot, TradingSpec
        >>> bar = BarSnapshot(
        ...     symbol="ES",
        ...     index=0,
        ...     timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        ...     open=100.0,
        ...     high=100.0,
        ...     low=100.0,
        ...     close=100.0,
        ...     volume=1000.0,
        ... )
        >>> model = CompositeLiquidity(
        ...     (
        ...         ParticipationLimit(maximum_participation=0.5),
        ...         MaxQuantityPerBar(maximum=120.0),
        ...     )
        ... )
        >>> model.capacity(
        ...     quantity=900.0,
        ...     bar=bar,
        ...     spec=TradingSpec.futures("ES", tick_size=0.25, contract_size=50.0),
        ... ).quantity
        120.0
    """

    models: tuple[Any, ...] = ()

    def capacity(
        self, *, quantity: float, bar: BarSnapshot, spec: TradingSpec
    ) -> LiquidityDecision:
        """Return the tightest capacity across every component.

        Args:
            quantity: Size still working, unsigned.
            bar: The bar being traded.
            spec: The instrument.

        Returns:
            The smallest capacity any component allows, or the first refusal.
        """
        tightest = UNLIMITED
        note = ""
        for model in self.models:
            decision: LiquidityDecision = model.capacity(quantity=quantity, bar=bar, spec=spec)
            if decision.refused:
                return decision
            if decision.quantity < tightest:
                tightest, note = decision.quantity, decision.note
        return LiquidityDecision(quantity=tightest, note=note)

    def fingerprint(self) -> dict[str, Any]:
        """Return every component's identity for the run manifest."""
        return {
            "liquidity": "composite",
            "models": [fingerprint_of(model, "liquidity") for model in self.models],
        }


def _fallback(policy: LiquidityFallback, note: str) -> LiquidityDecision:
    """Return the decision a fallback policy calls for.

    Args:
        policy: What the caller declared.
        note: The circumstance, for the ledger.

    Returns:
        The decision.
    """
    if policy is LiquidityFallback.REFUSE:
        return LiquidityDecision.refuse(note)
    if policy is LiquidityFallback.NO_FILL:
        return LiquidityDecision.of(0.0, note)
    return LiquidityDecision.unlimited()
