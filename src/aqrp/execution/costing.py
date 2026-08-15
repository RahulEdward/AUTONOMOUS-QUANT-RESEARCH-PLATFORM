"""The full cost of one fill, decomposed, and the bundle that computes it.

The price path, written once:

.. code-block:: text

    reference price      what the order's terms implied
      ± half spread   →  executable price   (a buy crosses to the ask)
      ± slippage         }
      ± impact           } →  fill price     (what actually traded)
    then, separately:
      commission         }
      + fees             } →  charges        (cash, not price)

Five numbers in, nine out, and none of them netted. A study that can see only
"costs: 4,182.60" cannot tell a rule killed by the spread from one killed by
commission, and those need opposite fixes: the first wants fewer, larger trades
and the second wants a different broker.

**Why fees and impact ride existing channels.** Module 013's engine carries three
cost buckets - commission, spread, slippage - and its accounting identities are
asserted against them on every bar. Module 014 needs five. Rather than change the
engine's accounting, the two additions travel with their natural relatives:
market impact is a *price* effect and joins slippage through
:class:`~aqrp.execution.slippage.CompositeSlippage`; fees are a *charge* and join
commission through :class:`ChargeSchedule`. Nothing is lost, because both
composites are pure functions of the fill, so :meth:`TransactionCostModel.breakdown`
reconstructs all five components exactly - and a test asserts that the engine's
three buckets equal the breakdown's five, summed the same way. The decision and
the alternative (a fourth bucket, and the Module 013 accounting change it would
require) are recorded in
``docs/adr/0019-module-014-extends-two-module-013-seams.md``.

**Nothing here is repaired.** A cost that drives a fill price to zero or below
raises rather than clamping: the engine's own rule is to refuse such a fill, and
a re-costing that quietly produced a price of 0.01 would put a number in a report
that no market could have produced.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.engine.costs import (
    CostModel,
    NoCommission,
    NoSlippage,
    NoSpread,
    optional_commission_arguments,
)
from aqrp.execution.checks import require_finite, require_magnitude, require_non_negative
from aqrp.execution.commission import call_commission_model
from aqrp.execution.errors import ExecutionConfigurationError
from aqrp.execution.fees import FeeSchedule
from aqrp.execution.identity import digest_of, fingerprint_of
from aqrp.execution.impact import NoImpact
from aqrp.execution.models import ReferenceExecutionModel
from aqrp.execution.slippage import CompositeSlippage

if TYPE_CHECKING:
    from aqrp.domain.enums import Side
    from aqrp.engine.request import BacktestRequest
    from aqrp.engine.specs import BarSnapshot, TradingSpec
    from aqrp.execution.fees import FeeCharge

__all__ = [
    "ChargeSchedule",
    "CostBreakdown",
    "ExecutionProfile",
    "TransactionCostModel",
]


@dataclass(frozen=True, slots=True, kw_only=True)
class CostBreakdown:
    """Every cost of one fill, as separate lines.

    Attributes:
        symbol: The instrument.
        side: The direction traded.
        quantity: Size traded, unsigned.
        contract_size: Units of the underlying per contract.
        reference_price: What the order's terms implied, before any cost.
        executable_price: The reference price after crossing the spread - the
            best price the order could have got.
        fill_price: What actually traded, after slippage and impact.
        half_spread: Half the bid-ask spread, in price units.
        slippage_points: The execution-drift component, in price units.
        impact_points: The size-driven component, in price units.
        commission: The broker's charge, in quote currency.
        fees: Every other charge, named and categorised.

    Example:
        >>> from aqrp.domain.enums import Side
        >>> breakdown = CostBreakdown(
        ...     symbol="X",
        ...     side=Side.BUY,
        ...     quantity=2.0,
        ...     contract_size=1.0,
        ...     reference_price=100.0,
        ...     executable_price=100.05,
        ...     fill_price=100.08,
        ...     half_spread=0.05,
        ...     slippage_points=0.02,
        ...     impact_points=0.01,
        ...     commission=1.50,
        ... )
        >>> breakdown.spread_cost, breakdown.slippage_cost, breakdown.impact_cost
        (0.1, 0.04, 0.02)
        >>> round(breakdown.total_cost, 6)
        1.66
        >>> round(breakdown.net_execution_value, 6)
        -201.66
    """

    symbol: str
    side: Side
    quantity: float
    contract_size: float
    reference_price: float
    executable_price: float
    fill_price: float
    half_spread: float = 0.0
    slippage_points: float = 0.0
    impact_points: float = 0.0
    commission: float = 0.0
    fees: tuple[FeeCharge, ...] = ()

    @property
    def spread_cost(self) -> float:
        """Return the cost of crossing the spread, in quote currency."""
        return self.half_spread * self.quantity * self.contract_size

    @property
    def slippage_cost(self) -> float:
        """Return the cost of execution drift, in quote currency."""
        return self.slippage_points * self.quantity * self.contract_size

    @property
    def impact_cost(self) -> float:
        """Return the cost of the order's own size, in quote currency."""
        return self.impact_points * self.quantity * self.contract_size

    @property
    def fee_total(self) -> float:
        """Return every fee, summed."""
        return sum((charge.amount for charge in self.fees), 0.0)

    @property
    def gross_price_impact(self) -> float:
        """Return what the price moved against the order, in quote currency.

        Computed from the two *prices* rather than by summing the three
        components, so it is an independent check on them: the engine asserts
        that the two agree, and a discrepancy means a component was applied with
        the wrong sign - the one class of bug in a cost model that produces
        plausible numbers.
        """
        return (
            (self.fill_price - self.reference_price)
            * self.side.sign
            * self.quantity
            * (self.contract_size)
        )

    @property
    def price_cost(self) -> float:
        """Return the friction expressed in the price: spread, slippage, impact."""
        return self.spread_cost + self.slippage_cost + self.impact_cost

    @property
    def charges(self) -> float:
        """Return the cash charges: commission plus every fee."""
        return self.commission + self.fee_total

    @property
    def total_cost(self) -> float:
        """Return every cost of this fill, in quote currency."""
        return self.price_cost + self.charges

    @property
    def notional(self) -> float:
        """Return what was traded, valued at the fill price."""
        return self.fill_price * self.quantity * self.contract_size

    @property
    def net_execution_value(self) -> float:
        """Return the signed cash this fill moved.

        Negative for a buy - cash left the account - and positive for a sell,
        net of every charge. The one figure in the breakdown that can be
        reconciled directly against a broker's statement line.
        """
        return -self.side.sign * self.notional - self.charges

    def to_dict(self) -> dict[str, Any]:
        """Return every line as a JSON-serialisable mapping.

        Returns:
            The prices, the three price components, the charges and the totals.
            Deliberately exhaustive: this is what a re-costing report is made
            of, and a summary would put the reader back where they started.
        """
        return {
            "symbol": self.symbol,
            "side": str(self.side),
            "quantity": self.quantity,
            "contract_size": self.contract_size,
            "reference_price": self.reference_price,
            "executable_price": self.executable_price,
            "fill_price": self.fill_price,
            "half_spread": self.half_spread,
            "slippage_points": self.slippage_points,
            "impact_points": self.impact_points,
            "spread_cost": self.spread_cost,
            "slippage_cost": self.slippage_cost,
            "impact_cost": self.impact_cost,
            "gross_price_impact": self.gross_price_impact,
            "commission": self.commission,
            "fees": [charge.to_dict() for charge in self.fees],
            "fee_total": self.fee_total,
            "total_cost": self.total_cost,
            "net_execution_value": self.net_execution_value,
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class ChargeSchedule:
    """Commission and fees, summed into the one charge channel the engine has.

    Satisfies :class:`~aqrp.engine.protocols.CommissionModel`, so it drops into
    an unmodified :class:`~aqrp.engine.costs.CostModel`. The two components stay
    separately identifiable: the fingerprint names both, and
    :meth:`TransactionCostModel.breakdown` reports them as separate lines. This
    is one channel carrying two numbers, not one number.

    It declares ``symbol`` and ``side``, so the engine forwards both - which is
    what a per-instrument schedule and a sell-only regulatory fee need.

    Attributes:
        commission_model: The broker's charge.
        fees: Everything else, named and categorised.

    Example:
        >>> from aqrp.engine.costs import PerUnitCommission
        >>> from aqrp.execution.enums import FeeKind
        >>> from aqrp.execution.fees import FeeSchedule, PerUnitFee
        >>> schedule = ChargeSchedule(
        ...     commission_model=PerUnitCommission(amount=2.0),
        ...     fees=FeeSchedule((PerUnitFee(kind=FeeKind.EXCHANGE, name="exch", amount=0.5),)),
        ... )
        >>> schedule.commission(price=100.0, quantity=3.0, contract_size=1.0)
        7.5
    """

    commission_model: Any = field(default_factory=NoCommission)
    fees: FeeSchedule = field(default_factory=FeeSchedule)
    #: Which optional arguments the commission model accepts, resolved once at
    #: construction rather than per fill. Excluded from the schedule's identity
    #: and its equality: it is a property of a model already named in the
    #: fingerprint. See ADR-0019 on why the resolution happens exactly once.
    _accepted: tuple[str, ...] = field(default=(), init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        """Resolve which optional arguments the commission model accepts."""
        object.__setattr__(self, "_accepted", optional_commission_arguments(self.commission_model))

    def commission(
        self,
        *,
        price: float,
        quantity: float,
        contract_size: float,
        symbol: str = "",
        side: Side | None = None,
    ) -> float:
        """Return the broker's charge plus every fee.

        Args:
            price: Executed price.
            quantity: Size traded.
            contract_size: Units per contract.
            symbol: The instrument.
            side: The direction.

        Returns:
            The summed charge in quote currency.
        """
        broker, fees = self.split(
            price=price,
            quantity=quantity,
            contract_size=contract_size,
            symbol=symbol,
            side=side,
        )
        return broker + sum((charge.amount for charge in fees), 0.0)

    def split(
        self,
        *,
        price: float,
        quantity: float,
        contract_size: float,
        symbol: str = "",
        side: Side | None = None,
    ) -> tuple[float, tuple[FeeCharge, ...]]:
        """Return the commission and the fees separately.

        Args:
            price: Executed price.
            quantity: Size traded.
            contract_size: Units per contract.
            symbol: The instrument.
            side: The direction.

        Returns:
            ``(commission, fee charges)``. What
            :meth:`TransactionCostModel.breakdown` calls, and what makes the
            composition reversible: the engine sees one number and a reader sees
            every line that went into it.

        Raises:
            ExecutionConfigurationError: If the commission model returned a
                negative or non-finite charge.
        """
        broker = call_commission_model(
            self.commission_model,
            accepted=self._accepted,
            price=price,
            quantity=quantity,
            contract_size=contract_size,
            symbol=symbol,
            side=side,
        )
        require_non_negative("commission", broker)
        charges = self.fees.charges(
            price=price,
            quantity=quantity,
            contract_size=contract_size,
            symbol=symbol,
            side=side,
        )
        return broker, charges

    def fingerprint(self) -> dict[str, Any]:
        """Return both components' identities for the run manifest."""
        return {
            **fingerprint_of(self.commission_model, "commission"),
            **self.fees.fingerprint(),
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class TransactionCostModel:
    """The five cost components a fill attracts, as one composable value.

    Each component has exactly one responsibility and can be replaced without
    touching the others - which is what makes a study of "the same rule under a
    different spread assumption" a one-line change rather than a rewrite.

    Attributes:
        spread: How far the tradeable price sits from the reference.
        slippage: How much worse than that the fill drifted.
        impact: How much the order's own size moved the price.
        commission: What the broker charges.
        fees: What everyone else charges.

    Example:
        >>> from aqrp.domain.enums import Side
        >>> from aqrp.engine.costs import FixedSpread, PerUnitCommission
        >>> from aqrp.engine.specs import TradingSpec
        >>> costs = TransactionCostModel(
        ...     spread=FixedSpread(points=0.02), commission=PerUnitCommission(amount=1.0)
        ... )
        >>> breakdown = costs.breakdown(
        ...     reference_price=100.0,
        ...     quantity=2.0,
        ...     side=Side.BUY,
        ...     spec=TradingSpec.equity("X"),
        ... )
        >>> breakdown.fill_price
        100.01
        >>> round(breakdown.total_cost, 6)
        2.02
    """

    spread: Any = field(default_factory=NoSpread)
    slippage: Any = field(default_factory=NoSlippage)
    impact: Any = field(default_factory=NoImpact)
    commission: Any = field(default_factory=NoCommission)
    fees: FeeSchedule = field(default_factory=FeeSchedule)
    #: The charge channel, assembled once. Rebuilding it per fill would resolve
    #: the commission model's signature per fill, which is the cost ADR-0019
    #: chose to pay exactly once.
    _charges: ChargeSchedule = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        """Assemble the charge channel once, for the run rather than the fill."""
        object.__setattr__(
            self,
            "_charges",
            ChargeSchedule(commission_model=self.commission, fees=self.fees),
        )

    def breakdown(
        self,
        *,
        reference_price: float,
        quantity: float,
        side: Side,
        spec: TradingSpec,
        bar: BarSnapshot | None = None,
        sequence: int = 0,
    ) -> CostBreakdown:
        """Return every cost of one fill, decomposed.

        Args:
            reference_price: What the order's terms implied, before any cost.
            quantity: Size traded, unsigned.
            side: The direction. Costs are applied *against* it: a buy is filled
                higher and a sell lower, always.
            spec: The instrument's trading terms.
            bar: The bar traded against, for a model that reads volume or range.
            sequence: The fill's ordinal in the run, for a seeded model.

        Returns:
            The breakdown.

        Raises:
            ExecutionConfigurationError: If the reference price or the quantity
                is not usable, if a component returned a negative or non-finite
                magnitude, or if the costs drove the fill price to zero or
                below. The last matches the engine, which refuses such a fill
                rather than recording a negative price.
        """
        require_finite("reference price", reference_price)
        if not math.isfinite(quantity) or quantity <= 0:
            message = "a costed fill needs a positive, finite quantity"
            raise ExecutionConfigurationError(
                message, context={"symbol": spec.symbol, "quantity": repr(quantity)}
            )

        half_spread = require_magnitude(
            "spread", self.spread.half_spread(price=reference_price, bar=bar)
        )
        slippage_points = require_magnitude(
            "slippage",
            self.slippage.slippage(
                price=reference_price,
                quantity=quantity,
                bar=bar,
                spec=spec,
                side=side,
                sequence=sequence,
            ),
        )
        impact_points = require_magnitude(
            "impact",
            self.impact.impact(
                price=reference_price, quantity=quantity, bar=bar, spec=spec, side=side
            ),
        )

        executable_price = reference_price + side.sign * half_spread
        fill_price = executable_price + side.sign * (slippage_points + impact_points)
        if fill_price <= 0 or not math.isfinite(fill_price):
            message = "transaction costs drove the fill price to zero or below"
            raise ExecutionConfigurationError(
                message,
                context={
                    "symbol": spec.symbol,
                    "reference_price": reference_price,
                    "fill_price": fill_price,
                    "half_spread": half_spread,
                    "slippage_points": slippage_points,
                    "impact_points": impact_points,
                },
            )

        commission, fees = self._charges.split(
            price=fill_price,
            quantity=quantity,
            contract_size=spec.contract_size,
            symbol=spec.symbol,
            side=side,
        )
        return CostBreakdown(
            symbol=spec.symbol,
            side=side,
            quantity=quantity,
            contract_size=spec.contract_size,
            reference_price=reference_price,
            executable_price=executable_price,
            fill_price=fill_price,
            half_spread=half_spread,
            slippage_points=slippage_points,
            impact_points=impact_points,
            commission=commission,
            fees=fees,
        )

    def charges(self) -> ChargeSchedule:
        """Return the charge channel: commission and fees together.

        Returns:
            The schedule, which is also what
            :meth:`to_cost_model` installs as the engine's commission model.
            Assembled once at construction, so a caller holding the result and a
            fill priced by this model share one resolved signature rather than
            two.
        """
        return self._charges

    def to_cost_model(self) -> CostModel:
        """Return the Module 013 bundle that applies these five components.

        Returns:
            A :class:`~aqrp.engine.costs.CostModel` whose slippage is the
            slippage and impact composed, and whose commission is the commission
            and the fees composed. An unmodified engine runs it, and
            :meth:`breakdown` decomposes the result exactly - which is what makes
            a run's costs re-derivable from its recorded fills.
        """
        return CostModel(
            spread=self.spread,
            slippage=CompositeSlippage(slippage_model=self.slippage, impact_model=self.impact),
            commission=self._charges,
        )

    def fingerprint(self) -> dict[str, Any]:
        """Return every component's identity, for the run manifest.

        Returns:
            A JSON-serialisable mapping naming all five. Two runs whose cost
            fingerprints differ are not comparable, and this is what lets a
            reader see that at a glance rather than by diffing two configs.
        """
        return {
            **fingerprint_of(self.spread, "spread"),
            **fingerprint_of(self.slippage, "slippage"),
            **fingerprint_of(self.impact, "impact"),
            **fingerprint_of(self.commission, "commission"),
            **self.fees.fingerprint(),
        }

    def digest(self) -> str:
        """Return one identifier for the whole cost specification.

        Returns:
            A content-addressed identifier prefixed ``costs-``. Two cost models
            with the same digest charge identically; a re-costing report carries
            it so a comparison of two reports can name what differed.
        """
        return digest_of(self.fingerprint(), prefix="costs")

    @classmethod
    def frictionless(cls) -> TransactionCostModel:
        """Return a model that charges nothing.

        Returns:
            The zero-cost bundle. For reference fixtures whose arithmetic must
            be checkable by hand, and for isolating a rule's raw signal. Never
            appropriate for a result anyone acts on, and the engine warns when a
            run uses one.
        """
        return cls()


@dataclass(frozen=True, slots=True, kw_only=True)
class ExecutionProfile:
    """An execution model and a cost model, applied to a request together.

    The two are separable everywhere else in this package and travel together
    here, because a study is specified by both: "one-tenth participation with a
    two-pip spread" is one assumption, not two, and a manifest that recorded
    them independently would let half of it be changed without the identity
    moving.

    **No populated presets ship.** There is
    :meth:`frictionless` and nothing else - no ``retail_equity()``, no
    ``us_futures()``. Those rates differ by broker, by account and by year, and a
    shipped constant would carry the authority of a measurement while being a
    guess. A deployment builds its profile from its own broker's schedule.

    Attributes:
        execution: How orders are matched against bars.
        costs: What a fill costs.

    Example:
        >>> profile = ExecutionProfile.frictionless()
        >>> profile.digest().startswith("exec-")
        True
        >>> profile.execution.name
        'reference'
    """

    execution: Any = field(default_factory=ReferenceExecutionModel)
    costs: TransactionCostModel = field(default_factory=TransactionCostModel)

    def apply(self, request: BacktestRequest) -> BacktestRequest:
        """Return the request with this profile installed.

        Args:
            request: The backtest to configure.

        Returns:
            A new request - the original is frozen and is not modified. The
            engine still receives one strategy and one configuration; this
            changes what that configuration is, and never what is evaluated.
        """
        return request.with_(execution=self.execution, costs=self.costs.to_cost_model())

    def fingerprint(self) -> dict[str, Any]:
        """Return both models' identities, for the run manifest."""
        return {
            "execution": fingerprint_of(self.execution, "execution"),
            "costs": self.costs.fingerprint(),
        }

    def digest(self) -> str:
        """Return one identifier for the whole execution specification.

        Returns:
            A content-addressed identifier prefixed ``exec-``.
        """
        return digest_of(self.fingerprint(), prefix="exec")

    @classmethod
    def frictionless(cls) -> ExecutionProfile:
        """Return the zero-cost, unconstrained profile.

        Returns:
            The profile Module 013's defaults describe: immediate fills, no
            costs. Reproduces an unconfigured engine exactly, which is what
            makes it the right baseline for a reference fixture.
        """
        return cls(execution=ReferenceExecutionModel(), costs=TransactionCostModel.frictionless())
