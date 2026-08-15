"""The four contracts Module 014 adds, and the four it reuses.

**Reused, not redeclared.** :class:`~aqrp.engine.protocols.ExecutionModel`,
:class:`~aqrp.engine.protocols.SpreadModel`,
:class:`~aqrp.engine.protocols.SlippageModel` and
:class:`~aqrp.engine.protocols.CommissionModel` are declared by Module 013,
which consumes them (ADR-0018). Everything in this package that fills those
roles satisfies those protocols structurally; nothing here declares a competing
version of one. They are re-exported below so a reader of this module sees the
whole contract surface in one place, and a test asserts that the re-exported
objects *are* Module 013's rather than copies of them.

**Added, because nothing declares them yet.** Fees, market impact, liquidity and
latency have no protocol in Module 013 - the engine has never had a fee, and a
bar-based loop has never had a delay. They are declared here by the same rule
ADR-0018 applied to the engine: the module that *consumes* an abstraction owns
it, and Module 014 is what consumes these.

Each of the four is deliberately narrow, and the narrowness is the design:

* a **fee** knows the trade and nothing about the account, so it can be
  re-applied to a recorded fill years later;
* an **impact** model returns a price magnitude and never a direction, so it
  cannot improve a fill;
* a **liquidity** model returns a capacity and a reason, and never a price, so
  it cannot smuggle a cost in as a constraint;
* a **latency** model returns whole bars, because bar data cannot express less
  and a model that returned milliseconds would be inventing precision.

An implementation inherits nothing and imports nothing at runtime.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

from aqrp.engine.protocols import (
    CommissionModel,
    ExecutionModel,
    SlippageModel,
    SpreadModel,
)

if TYPE_CHECKING:
    from typing import Any

    from aqrp.domain.enums import Side
    from aqrp.engine.orders import WorkingOrder
    from aqrp.engine.specs import BarSnapshot, ExecutionContext, TradingSpec
    from aqrp.execution.liquidity import LiquidityDecision

__all__ = [
    "CommissionModel",
    "ExecutionModel",
    "FeeModel",
    "LatencyModel",
    "LiquidityModel",
    "MarketImpactModel",
    "SlippageModel",
    "SpreadModel",
]


@runtime_checkable
class FeeModel(Protocol):
    """Returns a charge levied on a fill by someone other than the broker.

    Separate from :class:`~aqrp.engine.protocols.CommissionModel` because the
    two are separately checkable: a commission is negotiated and a fee is
    published, and a researcher comparing a backtest against a broker's
    statement needs to see which line is which. A schedule that netted them
    would be unverifiable against either document.
    """

    @property
    def kind(self) -> Any:
        """Return the :class:`~aqrp.execution.enums.FeeKind` this charge is."""
        ...

    @property
    def name(self) -> str:
        """Return the charge's name, as the venue's schedule spells it."""
        ...

    def charge(
        self,
        *,
        price: float,
        quantity: float,
        contract_size: float,
        symbol: str = "",
        side: Side | None = None,
    ) -> float:
        """Return the fee for one fill, in quote currency.

        Args:
            price: Executed price.
            quantity: Size traded.
            contract_size: Units of the underlying per contract.
            symbol: The instrument, for a schedule that varies by it.
            side: The direction. Some regulatory fees are levied on sales only,
                which is not a rounding detail: it makes a round trip's cost
                asymmetric, and a model that ignored it would understate the
                cost of every short.

        Returns:
            A non-negative charge.
        """
        ...

    def fingerprint(self) -> dict[str, Any]:
        """Return the fee's identity and parameters, for the run manifest."""
        ...


@runtime_checkable
class MarketImpactModel(Protocol):
    """Returns how far an order's own size moves the price against it.

    Distinct from slippage, which is the drift between deciding and executing.
    Impact is what the order itself causes, it grows with size, and it is the
    reason a strategy that works at one lot does not work at a thousand. Keeping
    them apart is what lets a study answer "would this survive at scale" - a
    single blended number cannot, because only one of its two halves grows.

    The magnitude is always adverse. There is no direction argument and no way
    to return a favourable number.
    """

    def impact(
        self,
        *,
        price: float,
        quantity: float,
        bar: BarSnapshot | None = None,
        spec: TradingSpec | None = None,
        side: Side | None = None,
    ) -> float:
        """Return the adverse price move this order's size causes.

        Args:
            price: The reference price.
            quantity: Size traded.
            bar: The bar being traded, for a model that reads volume or range.
            spec: The instrument's trading terms.
            side: The direction. Supplied for symmetry checks; a model that
                returns a different magnitude for a buy and an otherwise
                identical sell is asserting an asymmetry it must be able to
                justify.

        Returns:
            A non-negative magnitude, in price units.
        """
        ...

    def fingerprint(self) -> dict[str, Any]:
        """Return the model's identity and parameters, for the run manifest."""
        ...


@runtime_checkable
class LiquidityModel(Protocol):
    """Returns how much of an order one bar can absorb.

    Returns a capacity and never a price. An execution layer in which the
    liquidity model could also adjust the fill price would have two components
    able to move it, and a cost that appeared in neither breakdown.
    """

    def capacity(
        self,
        *,
        quantity: float,
        bar: BarSnapshot,
        spec: TradingSpec,
    ) -> LiquidityDecision:
        """Return what this bar can absorb of an order.

        Args:
            quantity: How much is still working, unsigned.
            bar: The bar being traded.
            spec: The instrument's trading terms.

        Returns:
            The capacity, whether the order is refused outright, and why - the
            reason being what the order ledger records, so a run whose orders
            stopped filling says which constraint stopped them.
        """
        ...

    def fingerprint(self) -> dict[str, Any]:
        """Return the model's identity and parameters, for the run manifest."""
        ...


@runtime_checkable
class LatencyModel(Protocol):
    """Returns how many whole bars pass between an order and its execution.

    **Whole bars, and the unit is the point.** A daily series cannot express a
    forty-millisecond delay, and a model that accepted one would return a number
    the engine had to round anyway - after which a study would believe it had
    modelled latency at a resolution its data does not contain. This protocol
    makes the quantisation explicit at the boundary rather than hiding it inside
    an implementation; ``docs/EXECUTION.md`` states the limitation in full.
    """

    def bars_delayed(self, *, order: WorkingOrder, context: ExecutionContext) -> int:
        """Return how many bars after activation the order may first trade.

        Args:
            order: The working order.
            context: The bar and the policies in force.

        Returns:
            A non-negative whole number of bars. ``0`` means the order may trade
            on the first bar it is live for, which is Module 013's behaviour.
        """
        ...

    def fingerprint(self) -> dict[str, Any]:
        """Return the model's identity and parameters, for the run manifest."""
        ...
