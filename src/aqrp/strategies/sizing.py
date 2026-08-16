"""Turning a rule's sizing *request* into a proposed quantity, through Module 015.

A strategy states the basis it was specified in - two lots, ten thousand of
notional, two percent of equity, one percent at risk to its stop. Turning that
into a number needs the account's figures and the instrument's contract size, and
Module 015 already owns that arithmetic in four sizers behind one
:class:`~aqrp.portfolio.sizing.PortfolioSizer` protocol.

This module is the seam and nothing more. It maps a
:class:`~aqrp.strategies.intents.SizingInstruction` onto the Module 015 sizer
that implements it, builds the request that sizer expects, and returns its
:class:`~aqrp.portfolio.sizing.SizingResult` unchanged. **There is no sizing
arithmetic here at all**, which an architecture test asserts by reading the
source: a second implementation of percent-of-equity would eventually disagree
with the first, and the disagreement would show up as a position size nobody
could reproduce.

Three properties follow from the placement, and each is load-bearing:

**The result is a proposal.** Module 013's venue checks, Module 013's risk
controls and Module 015's thirteen portfolio limits all still apply to it
afterwards, and any of them may refuse or the run may reject it outright. A rule
cannot size its way past a limit.

**An unavailable size is an answer.** Module 015 returns "no size, and here is
why" rather than falling back to a rule that risks an unknown amount. The runner
records that as a decline in the journal; it does not substitute a size.

**Nothing here can see history.** :class:`~aqrp.portfolio.sizing.SizingRequest`
carries no trades, no returns and no drawdown, so a sizer that wanted to grow
after a loss could not find out that there had been one. That is Module 015's
guarantee, inherited by construction rather than restated.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from aqrp.portfolio.sizing import (
    FixedNotionalSizing,
    FixedQuantitySizing,
    PercentEquitySizing,
    RiskPerTradeSizing,
    SizingRequest,
)
from aqrp.strategies.enums import SizingMethod

if TYPE_CHECKING:
    from aqrp.domain.enums import Side
    from aqrp.engine.specs import TradingSpec
    from aqrp.portfolio.sizing import PortfolioSizer, SizingResult
    from aqrp.strategies.intents import SizingInstruction

__all__ = ["resolve_sizing", "sizer_for"]


def sizer_for(instruction: SizingInstruction) -> PortfolioSizer | None:
    """Return the Module 015 sizer that implements a rule's requested basis.

    Args:
        instruction: What the rule asked for.

    Returns:
        The sizer, or ``None`` for
        :attr:`~aqrp.strategies.enums.SizingMethod.DEFERRED` - which is not a
        basis at all but a statement that the run's own configured sizer
        decides. Returning ``None`` rather than a default sizer is the point:
        the single largest determinant of a backtest's headline return must not
        be a framework default nobody chose.

    Example:
        >>> from aqrp.strategies.intents import SizingInstruction
        >>> sizer_for(SizingInstruction.percent_equity(0.05)).name
        'percent_equity'
        >>> sizer_for(SizingInstruction.deferred()) is None
        True
    """
    method = instruction.method
    if method is SizingMethod.FIXED_QUANTITY:
        return FixedQuantitySizing(instruction.value)
    if method is SizingMethod.FIXED_NOTIONAL:
        return FixedNotionalSizing(instruction.value)
    if method is SizingMethod.PERCENT_EQUITY:
        return PercentEquitySizing(instruction.value)
    if method is SizingMethod.RISK_PER_TRADE:
        return RiskPerTradeSizing(instruction.value)
    return None


def resolve_sizing(  # noqa: PLR0913 - each argument is one input the Module 015 request needs
    instruction: SizingInstruction,
    *,
    symbol: str,
    side: Side,
    price: float,
    spec: TradingSpec,
    equity: float,
    free_margin: float,
    stop_loss: float | None = None,
    current_quantity: float = 0.0,
) -> SizingResult:
    """Ask Module 015 for the quantity a rule's instruction implies.

    Args:
        instruction: What the rule asked for.
        symbol: The instrument.
        side: The direction.
        price: The price the rule saw - this bar's close under Module 013's
            default timing. The fill happens at the next bar's open, so this is
            an estimate from the latest knowable price, which is exactly the
            position a live trader is in.
        spec: The instrument's trading terms, for the contract size and the
            venue's size grid.
        equity: Account worth now.
        free_margin: Margin available now.
        stop_loss: The protective level, when the rule declared one.
        current_quantity: Signed size already held in this instrument.

    Returns:
        Module 015's result, snapped to the venue's size grid. Unavailable when
        the basis had nothing to work with - no equity, a contract worth
        nothing, a size below the venue's minimum - each with its own stated
        reason.

    Raises:
        ValueError: If the instruction is deferred. A deferred instruction has
            no basis to resolve, and resolving it to *something* would be the
            silent default this module exists to avoid; the runner checks
            :attr:`~aqrp.strategies.intents.OrderIntent.defers_sizing` first.

    Example:
        >>> from aqrp.domain.enums import Side
        >>> from aqrp.engine.specs import TradingSpec
        >>> from aqrp.strategies.intents import SizingInstruction
        >>> resolve_sizing(
        ...     SizingInstruction.percent_equity(0.5),
        ...     symbol="AAPL",
        ...     side=Side.BUY,
        ...     price=200.0,
        ...     spec=TradingSpec.equity("AAPL"),
        ...     equity=100_000.0,
        ...     free_margin=100_000.0,
        ... ).quantity
        250.0
    """
    sizer = sizer_for(instruction)
    if sizer is None:
        message = "a deferred sizing instruction has no basis to resolve"
        raise ValueError(message)
    result = sizer.size(
        SizingRequest(
            symbol=symbol,
            side=side,
            price=price,
            spec=spec,
            equity=equity,
            free_margin=free_margin,
            stop_loss=stop_loss,
            current_quantity=current_quantity,
        )
    )
    return result.to_venue_grid(spec)
