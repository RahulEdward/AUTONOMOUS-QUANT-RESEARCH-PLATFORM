"""What a strategy is given, and the only thing it can do.

:class:`StrategyContext` is the whole of a strategy's world. It exposes what is
knowable at the current bar - prices through cursor-bounded views, indicator and
feature columns through the same, the account, the open positions - and one way
to act: submitting *intents*, which the engine drains after ``on_bar`` returns.

**The strategy never touches engine state.** It holds no reference to the order
book, the position book or the account. It appends intents to a list, the engine
reads that list, applies sizing and the risk controls, and decides what actually
becomes an order. A strategy therefore cannot bypass a risk limit, cannot fill
its own order, and cannot alter a position's cost basis - not because it is
asked not to, but because it is handed nothing that would let it.

**Intents are not orders.** An intent that fails sizing or a risk check is
recorded as a rejection rather than silently discarded, so a strategy whose
orders never survive looks different in the result from one that never signals.

**Reading beyond the current bar raises.** Every price and every indicator value
arrives through :class:`~aqrp.engine.view.SeriesView`, so the failure mode of a
rule that reaches forward is a
:class:`~aqrp.engine.errors.LookaheadError` naming the offset, not a plausible
number.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from aqrp.domain.enums import ExitReason, OrderType, Side, TimeInForce
from aqrp.domain.orders import OrderRequest
from aqrp.engine.errors import EngineConfigurationError

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime

    from aqrp.domain.positions import Position
    from aqrp.engine.accounting import AccountState
    from aqrp.engine.positions import TrailingStop
    from aqrp.engine.view import ColumnViews, MarketView, ReplayCursor

__all__ = ["CancelIntent", "LevelIntent", "OrderIntent", "StrategyContext"]


@dataclass(frozen=True, slots=True, kw_only=True)
class OrderIntent:
    """A strategy's request to trade, before sizing and risk are applied.

    Attributes:
        request: The order, with the quantity the strategy proposed - which the
            sizer may replace entirely.
        stop_loss: Protective level to attach to the resulting position.
        take_profit: Target to attach.
        trailing: Trailing stop to attach.
        purpose: Why the order exists, for the ledger.
        exit_reason: Recorded on the trade when this closes one.
        reduce_only: Whether it may only reduce exposure.
        use_suggested_quantity: Whether the strategy's quantity is a proposal
            the sizer should consider, or an instruction it must not override.
            Closing orders set this ``False``: a sizer that resized a close
            would leave a residue the strategy did not ask to keep.
        tag: Free-form label carried to the ledger.
    """

    request: OrderRequest
    stop_loss: float | None = None
    take_profit: float | None = None
    trailing: TrailingStop | None = None
    purpose: str = "entry"
    exit_reason: ExitReason | None = None
    reduce_only: bool = False
    use_suggested_quantity: bool = True
    tag: str = ""


@dataclass(frozen=True, slots=True, kw_only=True)
class CancelIntent:
    """A strategy's request to cancel working orders.

    Attributes:
        order_id: The order to cancel, or ``None`` to cancel every working order
            in ``symbol``.
        symbol: The instrument, when cancelling by symbol.
    """

    order_id: str | None = None
    symbol: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class LevelIntent:
    """A strategy's request to change a position's protective levels.

    Attributes:
        symbol: The instrument.
        stop_loss: New stop, or ``None`` to leave it.
        take_profit: New target, or ``None`` to leave it.
        trailing: New trailing configuration, or ``None`` to leave it.
        clear_stop: Remove the stop entirely.
        clear_target: Remove the target entirely.
    """

    symbol: str
    stop_loss: float | None = None
    take_profit: float | None = None
    trailing: TrailingStop | None = None
    clear_stop: bool = False
    clear_target: bool = False


class StrategyContext:
    """Everything a strategy may read, and everything it may ask for.

    Created once per run and re-read on every bar; the views inside it move with
    the cursor rather than being rebuilt, so calling ``on_bar`` costs no
    allocation.

    Example:
        >>> from datetime import UTC, datetime
        >>> import numpy as np
        >>> from aqrp.domain.chunks import BarChunk
        >>> from aqrp.engine.accounting import Account
        >>> from aqrp.engine.view import MarketView, ReplayCursor
        >>> chunk = BarChunk.from_arrays(
        ...     ["2026-01-01", "2026-01-02"],
        ...     [1.0, 2.0],
        ...     [1.5, 2.5],
        ...     [0.5, 1.5],
        ...     [1.2, 2.2],
        ...     [10.0, 20.0],
        ... )
        >>> cursor = ReplayCursor(length=2)
        >>> context = StrategyContext(
        ...     cursor=cursor,
        ...     markets={"EURUSD": MarketView("EURUSD", chunk, cursor)},
        ...     indicators={},
        ...     features={},
        ... )
        >>> _ = cursor.advance()
        >>> context.market.close.value
        1.2
        >>> context.buy(quantity=1.0)
        >>> len(context.drain_orders())
        1
        >>> len(context.drain_orders())
        0
    """

    __slots__ = (
        "_cancels",
        "_cursor",
        "_features",
        "_indicators",
        "_levels",
        "_markets",
        "_orders",
        "_positions",
        "_state",
        "_warnings",
    )

    def __init__(
        self,
        *,
        cursor: ReplayCursor,
        markets: Mapping[str, MarketView],
        indicators: Mapping[str, ColumnViews],
        features: Mapping[str, ColumnViews],
    ) -> None:
        """Build the context.

        Args:
            cursor: The replay cursor bounding every read.
            markets: One view per instrument.
            indicators: Indicator columns per instrument.
            features: Feature columns per instrument.
        """
        self._cursor = cursor
        self._markets = dict(markets)
        self._indicators = dict(indicators)
        self._features = dict(features)
        self._orders: list[OrderIntent] = []
        self._cancels: list[CancelIntent] = []
        self._levels: list[LevelIntent] = []
        self._positions: dict[str, Position] = {}
        self._state: AccountState | None = None
        self._warnings: list[str] = []

    # -- what is knowable ------------------------------------------------------

    @property
    def index(self) -> int:
        """Return the current replay index; ``-1`` before the first bar."""
        return self._cursor.index

    @property
    def bars_seen(self) -> int:
        """Return how many bars the replay has reached."""
        return self._cursor.visited

    @property
    def is_last_bar(self) -> bool:
        """Return whether this is the final instant of the replay.

        A rule that wants to be flat at the end reads this. Orders submitted on
        the last bar are never executed - there is no bar left to execute them
        on - and the result warns rather than dropping them silently.
        """
        return self._cursor.is_finished

    @property
    def now(self) -> datetime:
        """Return the current bar's opening instant, UTC.

        Raises:
            LookaheadError: Before the replay reaches its first bar.
        """
        return self.market.timestamp

    @property
    def symbols(self) -> tuple[str, ...]:
        """Return every instrument in the run, sorted."""
        return tuple(sorted(self._markets))

    @property
    def market(self) -> MarketView:
        """Return the only instrument's view.

        Returns:
            The view.

        Raises:
            EngineConfigurationError: If the run has more than one instrument,
                where "the" market is ambiguous and guessing would silently
                trade the wrong one.
        """
        if len(self._markets) != 1:
            message = "this run has several instruments; name one with market_for(symbol)"
            raise EngineConfigurationError(message, context={"symbols": list(self.symbols)})
        return next(iter(self._markets.values()))

    def market_for(self, symbol: str) -> MarketView:
        """Return one instrument's view.

        Args:
            symbol: The instrument.

        Returns:
            The view.

        Raises:
            EngineConfigurationError: If the run does not include the symbol,
                listing the ones it does.
        """
        view = self._markets.get(symbol)
        if view is None:
            message = "no market data for this symbol in this run"
            raise EngineConfigurationError(
                message, context={"symbol": symbol, "available": list(self.symbols)}
            )
        return view

    def indicators(self, symbol: str | None = None) -> ColumnViews:
        """Return the indicator columns computed for an instrument.

        Args:
            symbol: The instrument; omitted for a single-instrument run.

        Returns:
            The columns, each readable only up to the current bar.
        """
        return self._columns(self._indicators, symbol, "indicator")

    def features(self, symbol: str | None = None) -> ColumnViews:
        """Return the feature columns computed for an instrument.

        Args:
            symbol: The instrument; omitted for a single-instrument run.

        Returns:
            The columns, each readable only up to the current bar.
        """
        return self._columns(self._features, symbol, "feature")

    @property
    def account(self) -> AccountState:
        """Return the account as it stands at this bar.

        Raises:
            EngineConfigurationError: Before the first bar, where there is no
                marked state to report.
        """
        if self._state is None:
            message = "account state is not available until the replay reaches its first bar"
            raise EngineConfigurationError(message)
        return self._state

    @property
    def equity(self) -> float:
        """Return account equity at this bar."""
        return self.account.equity

    def position(self, symbol: str | None = None) -> Position | None:
        """Return the open position in an instrument.

        Args:
            symbol: The instrument; omitted for a single-instrument run.

        Returns:
            An immutable record of the exposure, or ``None`` when flat. A copy
            of the engine's state, not a handle on it: a strategy that mutated
            what it was handed here would be editing the run's accounting.
        """
        return self._positions.get(self._resolve(symbol))

    def has_position(self, symbol: str | None = None) -> bool:
        """Return whether any exposure is held in an instrument.

        Args:
            symbol: The instrument; omitted for a single-instrument run.

        Returns:
            Whether a position is open.
        """
        return self.position(symbol) is not None

    def quantity(self, symbol: str | None = None) -> float:
        """Return the signed size held in an instrument.

        Args:
            symbol: The instrument; omitted for a single-instrument run.

        Returns:
            Positive for long, negative for short, ``0.0`` when flat.
        """
        position = self.position(symbol)
        return position.signed_quantity if position is not None else 0.0

    def is_long(self, symbol: str | None = None) -> bool:
        """Return whether a long position is held.

        Args:
            symbol: The instrument; omitted for a single-instrument run.

        Returns:
            Whether the held size is positive.
        """
        return self.quantity(symbol) > 0

    def is_short(self, symbol: str | None = None) -> bool:
        """Return whether a short position is held.

        Args:
            symbol: The instrument; omitted for a single-instrument run.

        Returns:
            Whether the held size is negative.
        """
        return self.quantity(symbol) < 0

    # -- what may be asked for -------------------------------------------------

    def submit(self, intent: OrderIntent) -> None:
        """Queue an order intent.

        Args:
            intent: What the strategy wants. The engine applies sizing and the
                risk controls before anything becomes a working order.
        """
        self._orders.append(intent)

    def buy(  # noqa: PLR0913 - each argument is one independent order attribute
        self,
        symbol: str | None = None,
        quantity: float | None = None,
        *,
        order_type: OrderType = OrderType.MARKET,
        limit_price: float | None = None,
        stop_price: float | None = None,
        stop_loss: float | None = None,
        take_profit: float | None = None,
        trailing: TrailingStop | None = None,
        time_in_force: TimeInForce = TimeInForce.GTC,
        reduce_only: bool = False,
        tag: str = "",
    ) -> None:
        """Ask to buy.

        Args:
            symbol: The instrument; omitted for a single-instrument run.
            quantity: Proposed size. ``None`` leaves it entirely to the sizer,
                which is the usual case.
            order_type: How it should execute.
            limit_price: Required for a limit or stop-limit order.
            stop_price: Required for a stop or stop-limit order.
            stop_loss: Protective level for the resulting position.
            take_profit: Target for the resulting position.
            trailing: Trailing stop for the resulting position.
            time_in_force: How long it stays live.
            reduce_only: Whether it may only reduce exposure.
            tag: Free-form label carried to the ledger.
        """
        self._order(
            Side.BUY,
            symbol,
            quantity,
            order_type=order_type,
            limit_price=limit_price,
            stop_price=stop_price,
            stop_loss=stop_loss,
            take_profit=take_profit,
            trailing=trailing,
            time_in_force=time_in_force,
            reduce_only=reduce_only,
            tag=tag,
        )

    def sell(  # noqa: PLR0913 - each argument is one independent order attribute
        self,
        symbol: str | None = None,
        quantity: float | None = None,
        *,
        order_type: OrderType = OrderType.MARKET,
        limit_price: float | None = None,
        stop_price: float | None = None,
        stop_loss: float | None = None,
        take_profit: float | None = None,
        trailing: TrailingStop | None = None,
        time_in_force: TimeInForce = TimeInForce.GTC,
        reduce_only: bool = False,
        tag: str = "",
    ) -> None:
        """Ask to sell.

        Args:
            symbol: The instrument; omitted for a single-instrument run.
            quantity: Proposed size, or ``None`` to leave it to the sizer.
            order_type: How it should execute.
            limit_price: Required for a limit or stop-limit order.
            stop_price: Required for a stop or stop-limit order.
            stop_loss: Protective level for the resulting position.
            take_profit: Target for the resulting position.
            trailing: Trailing stop for the resulting position.
            time_in_force: How long it stays live.
            reduce_only: Whether it may only reduce exposure.
            tag: Free-form label carried to the ledger.
        """
        self._order(
            Side.SELL,
            symbol,
            quantity,
            order_type=order_type,
            limit_price=limit_price,
            stop_price=stop_price,
            stop_loss=stop_loss,
            take_profit=take_profit,
            trailing=trailing,
            time_in_force=time_in_force,
            reduce_only=reduce_only,
            tag=tag,
        )

    def close(
        self,
        symbol: str | None = None,
        *,
        fraction: float = 1.0,
        reason: ExitReason = ExitReason.SIGNAL,
        tag: str = "",
    ) -> None:
        """Ask to close all or part of a position.

        Args:
            symbol: The instrument; omitted for a single-instrument run.
            fraction: How much of the position to close, in ``(0, 1]``.
            reason: Why, recorded on the resulting trade.
            tag: Free-form label carried to the ledger.

        Raises:
            EngineConfigurationError: If the fraction is outside ``(0, 1]``.

        Does nothing when the instrument is flat: closing nothing is a no-op
        rather than an error, so a rule that closes unconditionally each bar is
        legal and cheap.
        """
        if not 0 < fraction <= 1:
            message = "close fraction must lie in (0, 1]"
            raise EngineConfigurationError(message, context={"fraction": fraction})

        resolved = self._resolve(symbol)
        position = self._positions.get(resolved)
        if position is None:
            return

        quantity = position.quantity * fraction
        self._orders.append(
            OrderIntent(
                request=OrderRequest(
                    symbol=resolved,
                    side=position.side.opposite,
                    quantity=quantity,
                    order_type=OrderType.MARKET,
                    reduce_only=True,
                ),
                purpose="exit",
                exit_reason=reason,
                reduce_only=True,
                use_suggested_quantity=False,
                tag=tag,
            )
        )

    def cancel(self, order_id: str) -> None:
        """Ask to cancel one working order.

        Args:
            order_id: The order's simulator identifier.
        """
        self._cancels.append(CancelIntent(order_id=order_id))

    def cancel_all(self, symbol: str | None = None) -> None:
        """Ask to cancel every working order in an instrument.

        Args:
            symbol: The instrument; omitted for a single-instrument run.
        """
        self._cancels.append(CancelIntent(symbol=self._resolve(symbol)))

    def set_stop(self, price: float | None, symbol: str | None = None) -> None:
        """Move or remove a position's protective stop.

        Args:
            price: The new level, or ``None`` to remove it.
            symbol: The instrument; omitted for a single-instrument run.
        """
        resolved = self._resolve(symbol)
        self._levels.append(LevelIntent(symbol=resolved, stop_loss=price, clear_stop=price is None))

    def set_target(self, price: float | None, symbol: str | None = None) -> None:
        """Move or remove a position's profit target.

        Args:
            price: The new level, or ``None`` to remove it.
            symbol: The instrument; omitted for a single-instrument run.
        """
        resolved = self._resolve(symbol)
        self._levels.append(
            LevelIntent(symbol=resolved, take_profit=price, clear_target=price is None)
        )

    def set_trailing(self, trailing: TrailingStop, symbol: str | None = None) -> None:
        """Attach or replace a position's trailing stop.

        Args:
            trailing: The trailing configuration.
            symbol: The instrument; omitted for a single-instrument run.
        """
        self._levels.append(LevelIntent(symbol=self._resolve(symbol), trailing=trailing))

    def warn(self, message: str) -> None:
        """Record a message on the run's result.

        Args:
            message: What the strategy wants a reader of the result to know.

        The engine has no logger to hand a strategy, and a rule that printed
        would be unusable inside a study running thousands of backtests. This is
        the supported channel, and the messages appear in
        :attr:`~aqrp.engine.result.BacktestResult.warnings`.
        """
        self._warnings.append(message)

    # -- engine-facing ---------------------------------------------------------

    def drain_orders(self) -> tuple[OrderIntent, ...]:
        """Take the queued order intents, emptying the queue.

        Returns:
            The intents in submission order.
        """
        drained = tuple(self._orders)
        self._orders.clear()
        return drained

    def drain_cancels(self) -> tuple[CancelIntent, ...]:
        """Take the queued cancellations, emptying the queue.

        Returns:
            The cancellations in submission order.
        """
        drained = tuple(self._cancels)
        self._cancels.clear()
        return drained

    def drain_levels(self) -> tuple[LevelIntent, ...]:
        """Take the queued protective-level changes, emptying the queue.

        Returns:
            The changes in submission order.
        """
        drained = tuple(self._levels)
        self._levels.clear()
        return drained

    def drain_warnings(self) -> tuple[str, ...]:
        """Take the queued strategy warnings, emptying the queue.

        Returns:
            The messages in the order they were recorded.
        """
        drained = tuple(self._warnings)
        self._warnings.clear()
        return drained

    def refresh(self, *, state: AccountState, positions: Mapping[str, Position]) -> None:
        """Update the account and position snapshots the strategy will read.

        Args:
            state: The account at this bar.
            positions: Immutable position records, keyed by symbol.

        Called by the engine immediately before ``on_bar``. Replacing the
        snapshots rather than handing over live objects is what stops a strategy
        from seeing the book change underneath it mid-decision.
        """
        self._state = state
        self._positions = dict(positions)

    def refresh_positions(self, positions: Mapping[str, Position]) -> None:
        """Update only the position snapshots, mid-bar, after a fill.

        Args:
            positions: Immutable position records, keyed by symbol.

        Called by the engine immediately before the ``on_fill`` hook, so that a
        strategy told about a leg sees the exposure that leg produced rather
        than the exposure it had at the start of the bar. The *account* snapshot
        is deliberately not re-taken: marking mid-bar would assert the
        accounting identities at an instant the loop does not otherwise
        recognise, and the equity a strategy reads inside ``on_fill`` is
        honestly the one from this bar's mark
        (`ADR-0022 <../../../docs/adr/0022-the-engine-calls-the-fill-hook-it-declares.md>`_).
        """
        self._positions = dict(positions)

    def has_pending(self) -> bool:
        """Return whether anything is queued for the engine to drain."""
        return bool(self._orders or self._cancels or self._levels)

    # -- internals -------------------------------------------------------------

    def _order(  # noqa: PLR0913 - the union of buy() and sell()'s keyword surface
        self,
        side: Side,
        symbol: str | None,
        quantity: float | None,
        *,
        order_type: OrderType,
        limit_price: float | None,
        stop_price: float | None,
        stop_loss: float | None,
        take_profit: float | None,
        trailing: TrailingStop | None,
        time_in_force: TimeInForce,
        reduce_only: bool,
        tag: str,
    ) -> None:
        """Queue an entry intent.

        Args:
            side: Direction.
            symbol: The instrument, or ``None`` for a single-instrument run.
            quantity: Proposed size, or ``None`` to leave it to the sizer.
            order_type: How it should execute.
            limit_price: Limit level.
            stop_price: Stop level.
            stop_loss: Protective level for the position.
            take_profit: Target for the position.
            trailing: Trailing stop for the position.
            time_in_force: How long it stays live.
            reduce_only: Whether it may only reduce exposure.
            tag: Label for the ledger.

        Raises:
            EngineConfigurationError: If the proposed quantity is not positive.
                A zero or negative size is a rule bug rather than a decision not
                to trade, which is expressed by not calling this at all.
        """
        if quantity is not None and quantity <= 0:
            message = "order quantity must be positive; direction is carried by the side"
            raise EngineConfigurationError(
                message, context={"quantity": quantity, "side": str(side)}
            )
        resolved = self._resolve(symbol)
        # The request carries a placeholder size when the strategy proposes
        # none: `OrderRequest` refuses a non-positive quantity, and the sizer
        # replaces it before the order reaches the book.
        self._orders.append(
            OrderIntent(
                request=OrderRequest(
                    symbol=resolved,
                    side=side,
                    quantity=quantity if quantity is not None else _PLACEHOLDER_QUANTITY,
                    order_type=order_type,
                    limit_price=limit_price,
                    stop_price=stop_price,
                    time_in_force=time_in_force,
                    reduce_only=reduce_only,
                    created_at=self._markets[resolved].timestamp,
                ),
                stop_loss=stop_loss,
                take_profit=take_profit,
                trailing=trailing,
                purpose="entry",
                reduce_only=reduce_only,
                use_suggested_quantity=quantity is not None,
                tag=tag,
            )
        )

    def _resolve(self, symbol: str | None) -> str:
        """Return the symbol an operation applies to.

        Args:
            symbol: The requested symbol, or ``None``.

        Returns:
            The symbol.

        Raises:
            EngineConfigurationError: If ``None`` was given in a run with more
                than one instrument, or the symbol is not in the run.
        """
        if symbol is None:
            return self.market.symbol
        if symbol not in self._markets:
            message = "no market data for this symbol in this run"
            raise EngineConfigurationError(
                message, context={"symbol": symbol, "available": list(self.symbols)}
            )
        return symbol

    def _columns(
        self,
        source: Mapping[str, ColumnViews],
        symbol: str | None,
        kind: str,
    ) -> ColumnViews:
        """Return one instrument's computed columns.

        Args:
            source: Indicator or feature columns keyed by symbol.
            symbol: The instrument, or ``None`` for a single-instrument run.
            kind: What sort of column, for the error message.

        Returns:
            The columns, empty when none were computed for the instrument.
        """
        from aqrp.engine.view import ColumnViews as _ColumnViews  # noqa: PLC0415 - avoids a cycle

        resolved = self._resolve(symbol)
        columns = source.get(resolved)
        if columns is None:
            del kind
            return _ColumnViews({})
        return columns

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return (
            f"StrategyContext(index={self.index}, symbols={list(self.symbols)}, "
            f"queued={len(self._orders)})"
        )


#: Placeholder size for an intent whose quantity the sizer will decide.
#: `OrderRequest` validates its quantity at construction, so the intent needs
#: *some* positive number; this one is replaced before the order is submitted,
#: and an intent that reached the book still carrying it would be a bug the
#: engine's own assertions catch rather than a plausible one-unit trade.
_PLACEHOLDER_QUANTITY = 1.0
