"""The replay loop.

One bar at a time, in a fixed order that is the whole of the engine's semantics:

1. **Advance.** The cursor moves; the :class:`~aqrp.core.clock.SimulationClock`
   ticks to this bar's opening instant. Everything that asks for "now" now sees
   the bar being processed rather than the machine's clock.
2. **Expire.** Orders whose time in force has run out are cancelled before they
   can be matched.
3. **Match.** Working orders are matched against this bar. They were submitted
   on an earlier bar, so filling them inside this one is legitimate.
4. **Protect.** Stops, targets and trailing stops are evaluated against this
   bar's range. A bar that reached both is resolved by the request's intrabar
   policy - not by whichever produced the better number.
5. **Observe.** Trailing stops take this bar's extreme *after* the exits were
   tested against them. A trail that moved to this bar's high and was then
   tested against this bar's low would be reading a path the bar does not
   contain, always in the favourable direction.
6. **Mark.** The account is marked at this bar's close and the accounting
   identities are checked.
7. **Decide.** The strategy is called with a context bounded by the cursor. It
   has now seen this bar's close, so anything it asks for becomes live on the
   *next* bar - which is what makes the default timing honest.
8. **Queue.** Its intents are sized, risk-checked and submitted, or recorded as
   rejections.

The ordering is not adjustable. Every alternative that has ever been proposed -
strategy before fills, trailing before exits, marking before protective exits -
moves the result in the same direction, and it is not the conservative one.
"""

from __future__ import annotations

import math
import time
from dataclasses import replace
from typing import TYPE_CHECKING, Any

import numpy as np

from aqrp.core.clock import SimulationClock
from aqrp.domain.enums import ExitReason, OrderStatus, OrderType, Side, TimeInForce
from aqrp.domain.orders import OrderResult
from aqrp.engine.accounting import Account
from aqrp.engine.columns import ColumnEngine
from aqrp.engine.context import StrategyContext
from aqrp.engine.enums import EndOfDataPolicy, IndicatorMode, RejectionReason
from aqrp.engine.errors import (
    EngineConfigurationError,
    MarketDataError,
    StrategyExecutionError,
)
from aqrp.engine.execution import resolve_intrabar, touch_price
from aqrp.engine.ledger import EquityCurve, FillLedger, OrderLedger, OrderRecord, TradeLedger
from aqrp.engine.metrics import compute_metrics, compute_trade_statistics
from aqrp.engine.orders import Fill, OrderBook, OrderPurpose
from aqrp.engine.positions import FLAT_EPSILON, PositionBook
from aqrp.engine.protocols import describe_strategy, validate_strategy
from aqrp.engine.reproducibility import ENGINE_VERSION, RunManifest, hash_dataset
from aqrp.engine.result import BacktestResult
from aqrp.engine.specs import BarSnapshot, ExecutionContext, RiskContext, SizingContext
from aqrp.engine.view import MarketView, ReplayCursor

if TYPE_CHECKING:
    from datetime import datetime

    from aqrp.engine.orders import WorkingOrder
    from aqrp.engine.positions import EnginePosition
    from aqrp.engine.request import AlignedDataset, BacktestRequest
    from aqrp.engine.specs import MatchResult, TradingSpec

__all__ = ["BacktestEngine", "run_backtest"]


def run_backtest(request: BacktestRequest) -> BacktestResult:
    """Execute one backtest.

    Args:
        request: The strategy, the data and every policy in force.

    Returns:
        The result, with the manifest that identifies it.

    Raises:
        StrategyContractError: If the strategy does not satisfy the protocol.
        MarketDataError: If the series cannot be replayed.
        EngineConfigurationError: If the request is unrunnable.

    Example:
        >>> from aqrp.domain.chunks import BarChunk
        >>> from aqrp.engine.request import BacktestRequest
        >>> class BuyAndHold:
        ...     strategy_id = "buy_and_hold"
        ...     version = "1.0.0"
        ...
        ...     def on_bar(self, context):
        ...         if not context.has_position():
        ...             context.buy(quantity=1.0)
        >>> chunk = BarChunk.from_arrays(
        ...     ["2026-01-01", "2026-01-02", "2026-01-03"],
        ...     [100.0, 101.0, 102.0],
        ...     [100.0, 101.0, 103.0],
        ...     [100.0, 101.0, 102.0],
        ...     [100.0, 101.0, 102.5],
        ...     [1.0, 1.0, 1.0],
        ... )
        >>> result = run_backtest(BacktestRequest(data={"X": chunk}, strategy=BuyAndHold()))
        >>> result.bars_processed
        3
        >>> round(result.net_pnl, 2)
        1.5
    """
    return BacktestEngine(request).run()


class BacktestEngine:
    """Executes exactly the strategy and configuration it is given.

    One engine per request. It holds every piece of mutable run state - the
    order book, the position book, the account, the ledgers - and hands none of
    it to the strategy.

    Nothing in this class generates, mutates, ranks, selects or optimises a
    strategy, and nothing in it varies a parameter. It has one public method and
    that method returns one result. That is the whole of ADR-0017 in code.
    """

    __slots__ = (
        "_account",
        "_aligned",
        "_book",
        "_columns",
        "_context",
        "_cursor",
        "_curve",
        "_days",
        "_exposure_periods",
        "_fill_observers",
        "_fills",
        "_hooks",
        "_insolvent_at",
        "_last_prices",
        "_mark_observers",
        "_orders_ledger",
        "_pending_levels",
        "_position_records",
        "_positions",
        "_records_stale",
        "_request",
        "_sequence",
        "_specs",
        "_timestamps",
        "_trades",
        "_views",
        "_warnings",
    )

    def __init__(self, request: BacktestRequest) -> None:
        """Prepare a run.

        Args:
            request: The backtest to execute.

        Raises:
            StrategyContractError: If the strategy does not satisfy the
                protocol. Checked here, before any work, so an unrunnable
                request fails in the first millisecond.
            MarketDataError: If a series cannot be replayed.
        """
        validate_strategy(request.strategy)
        self._request = request
        self._aligned: AlignedDataset = request.align()
        self._cursor = ReplayCursor(length=len(self._aligned))
        self._specs: dict[str, TradingSpec] = {
            symbol: request.spec_for(symbol) for symbol in self._aligned.symbols
        }
        self._warnings: list[str] = []
        self._columns = ColumnEngine(
            aligned=self._aligned,
            cursor=self._cursor,
            indicators=request.indicators,
            features=request.features,
            mode=request.indicator_mode,
        )
        self._warnings.extend(self._columns.warnings)
        self._views = {
            symbol: MarketView(
                symbol,
                self._aligned.chunks[symbol],
                self._cursor,
                alive=self._aligned.alive[symbol],
            )
            for symbol in self._aligned.symbols
        }
        self._context = StrategyContext(
            cursor=self._cursor,
            markets=self._views,
            indicators=self._columns.indicator_views(),
            features=self._columns.feature_views(),
        )
        self._account = Account(initial_balance=request.initial_balance)
        self._positions = PositionBook()
        self._book = OrderBook()
        self._orders_ledger = OrderLedger()
        self._fills = FillLedger()
        self._trades = TradeLedger()
        self._curve = EquityCurve(capacity=len(self._aligned))
        self._sequence = 0
        self._exposure_periods = 0
        self._pending_levels: dict[str, tuple[float | None, float | None, Any]] = {}
        self._position_records: dict[str, Any] = {}
        self._records_stale = True
        self._insolvent_at: int | None = None
        self._last_prices: dict[str, float] = {}
        self._timestamps = self._aligned.timeline
        self._days: Any = None
        self._hooks = describe_strategy(request.strategy)["hooks"]
        # Told, never asked. Split by hook at construction so the per-fill and
        # per-bar paths do not pay a `getattr` each: a run with no observers
        # iterates two empty tuples, which is the cost of the feature for every
        # caller who does not use it.
        self._fill_observers = tuple(
            observer
            for observer in request.observers
            if callable(getattr(observer, "on_fill", None))
        )
        self._mark_observers = tuple(
            observer
            for observer in request.observers
            if callable(getattr(observer, "on_mark", None))
        )

    def run(self) -> BacktestResult:
        """Replay the whole series and return the result.

        Returns:
            The result, including the manifest built before the first bar.

        Raises:
            StrategyExecutionError: If the strategy raised, wrapped with the bar
                index and timestamp - "which bar" being the first question
                anyone asks and the one a bare traceback does not answer.
            AccountingError: If an accounting identity stopped holding.
            IntrabarAmbiguityError: Under the rejecting intrabar policy.
        """
        started = time.monotonic()
        manifest = self._build_manifest()
        self._pre_run_warnings()

        if not len(self._aligned):  # pragma: no cover - align_dataset refuses this first
            message = "a backtest needs at least one bar"
            raise EngineConfigurationError(message, context={"run": manifest.fingerprint()})

        clock = SimulationClock(self._moment(0))
        self._call_hook("on_start")

        for index in range(len(self._aligned)):
            self._cursor.advance()
            moment = self._moment(index)
            clock.tick(moment)
            bars = self._snapshot_bars(index, moment)
            self._columns.advance(index, bars)

            self._expire_orders(index)
            self._match_orders(index, bars)
            self._apply_protective_exits(bars)
            self._observe(bars)

            state = self._mark(index, moment, bars)
            if self._positions:
                self._exposure_periods += 1

            self._context.refresh(state=state, positions=self._domain_positions())
            self._call_strategy(index, moment)
            self._drain_intents(index, bars)

            if self._request.fill_timing.permits_same_bar:
                # Under same-bar timing an order submitted from this bar's close
                # is live on this bar, so it needs a second matching pass - the
                # first ran before the strategy had been called. The pass is a
                # no-op for every resting order, which has already been offered
                # this bar's range and declined it.
                self._match_orders(index, bars)
                state = self._mark(index, moment, bars)

            if index == len(self._aligned) - 1:
                self._call_hook("on_finish")
                self._settle(index, moment, bars)
                self._discard_pending()
                state = self._mark(index, moment, bars)

            self._curve.record_state(state)

        return self._finish(manifest, started, state)

    # -- per-bar steps ---------------------------------------------------------

    def _snapshot_bars(self, index: int, moment: datetime) -> dict[str, BarSnapshot]:
        """Return each instrument's bar at this instant.

        Args:
            index: The replay index.
            moment: The instant, UTC.

        Returns:
            One snapshot per instrument that printed a bar. An instrument that
            did not trade is absent, so nothing downstream can fill against a
            bar that never existed.
        """
        bars: dict[str, BarSnapshot] = {}
        for symbol in self._aligned.symbols:
            chunk = self._aligned.chunks[symbol]
            close = float(chunk.close[index])
            self._last_prices[symbol] = close
            if not self._aligned.alive[symbol][index]:
                continue
            bars[symbol] = BarSnapshot(
                symbol=symbol,
                index=index,
                timestamp=moment,
                open=float(chunk.open[index]),
                high=float(chunk.high[index]),
                low=float(chunk.low[index]),
                close=close,
                volume=float(chunk.volume[index]),
            )
        return bars

    def _expire_orders(self, index: int) -> None:
        """Cancel every working order whose time in force has run out.

        Args:
            index: The replay index.
        """
        for order in self._book.outstanding():
            if order.has_expired(index):
                self._book.cancel(order.order_id, RejectionReason.EXPIRED)
                self._record_settled(order, index, RejectionReason.EXPIRED)

    def _match_orders(self, index: int, bars: dict[str, BarSnapshot]) -> None:
        """Match every live order against this bar.

        Args:
            index: The replay index.
            bars: The bar per instrument.

        Orders are taken in submission sequence, which is what makes two runs of
        the same request fill in the same order.
        """
        for order in self._book.live(index):
            bar = bars.get(order.symbol)
            if bar is None:
                # The instrument is not trading at this instant. A market order
                # is deferred rather than cancelled - it was submitted against
                # the next bar this instrument prints, and that is the next one
                # it may fill on.
                if order.order_type is OrderType.MARKET and order.is_first_bar(index):
                    self._book.replace(replace(order, activation_index=index + 1))
                continue

            spec = self._specs[order.symbol]
            context = ExecutionContext(
                bar=bar,
                spec=spec,
                intrabar=self._request.intrabar,
                is_first_bar=order.is_first_bar(index),
                permits_same_bar=self._request.fill_timing.permits_same_bar,
                previous_close=self._previous_close(order.symbol, index),
            )
            outcome: MatchResult = self._request.execution.match(order, context)

            if outcome.rejection is not None:
                self._book.cancel(order.order_id, outcome.rejection)
                self._record_settled(order, index, outcome.rejection, note=outcome.note)
                continue
            if not outcome.filled or outcome.reference_price is None:
                continue

            self._execute(
                order=order,
                quantity=outcome.quantity,
                reference_price=outcome.reference_price,
                bar=bar,
                spec=spec,
                note=outcome.note,
            )

    def _apply_protective_exits(self, bars: dict[str, BarSnapshot]) -> None:
        """Evaluate every position's stop, target and trailing stop.

        Args:
            bars: The bar per instrument. The bar carries its own replay
                index, so the step needs nothing else to place a fill.

        Raises:
            IntrabarAmbiguityError: Under the rejecting intrabar policy, when a
                bar reached both levels.
        """
        for position in self._positions.open_positions():
            bar = bars.get(position.symbol)
            if bar is None:
                continue

            stop = position.effective_stop()
            target = position.take_profit
            exit_side = position.side.opposite

            stop_fill = (
                touch_price(bar, stop, side=exit_side, is_stop=True) if stop is not None else None
            )
            target_fill = (
                touch_price(bar, target, side=exit_side, is_stop=False)
                if target is not None
                else None
            )
            if stop_fill is None and target_fill is None:
                continue

            note = ""
            if stop_fill is not None and target_fill is not None:
                stop_first, note = resolve_intrabar(
                    bar,
                    stop_price=stop if stop is not None else 0.0,
                    target_price=target if target is not None else 0.0,
                    side=position.side,
                    policy=self._request.intrabar,
                )
                use_stop = stop_first
            else:
                use_stop = stop_fill is not None

            price = stop_fill if use_stop else target_fill
            if price is None:  # pragma: no cover - both branches guarded above
                continue
            reason = self._stop_reason(position) if use_stop else ExitReason.TAKE_PROFIT
            self._forced_exit(
                position=position,
                quantity=position.quantity,
                reference_price=price,
                bar=bar,
                reason=reason,
                purpose=OrderPurpose.PROTECTIVE,
                note=note,
            )

    def _observe(self, bars: dict[str, BarSnapshot]) -> None:
        """Update every position's running extreme and holding period.

        Args:
            bars: The bar per instrument.
        """
        for position in self._positions.open_positions():
            bar = bars.get(position.symbol)
            if bar is not None:
                position.observe(bar)
                if position.trailing is not None:
                    # The effective stop moves with the extreme, so the record a
                    # strategy reads has changed even though nothing traded.
                    self._records_stale = True
            position.bars_held += 1

    def _mark(self, index: int, moment: datetime, bars: dict[str, BarSnapshot]) -> Any:
        """Mark the account at this bar's close and check the identities.

        Args:
            index: The replay index.
            moment: The instant, UTC.
            bars: The bar per instrument.

        Returns:
            The account snapshot.

        Raises:
            AccountingError: If an identity no longer holds.

        Portfolio observers are told at the end, after the identities have been
        asserted - an observer must never see a state the engine itself would
        have refused.
        """
        del bars
        prices = dict(self._last_prices)
        for position in self._positions.open_positions():
            price = prices.get(position.symbol)
            if price is None or not math.isfinite(price):
                # Caught here rather than three steps later as "equity is not a
                # finite number": a non-finite marking price names the bar and
                # the instrument, and an accounting error names neither.
                message = "cannot mark an open position against a non-finite price"
                raise MarketDataError(
                    message,
                    context={
                        "symbol": position.symbol,
                        "index": index,
                        "timestamp": moment.isoformat(),
                        "price": repr(price),
                    },
                )
        unrealised = self._positions.unrealised(prices=prices)
        gross, net = self._positions.exposure(prices=prices)
        state = self._account.snapshot(
            timestamp=moment,
            index=index,
            unrealised=unrealised,
            used_margin=self._positions.used_margin(prices=prices),
            gross_exposure=gross,
            net_exposure=net,
            open_positions=len(self._positions),
        )
        if self._insolvent_at is None and not state.is_solvent:
            self._insolvent_at = index
            self._warnings.append(
                f"account equity reached zero or below at bar {index} "
                f"({moment.isoformat()}); the run continued so the rest of the "
                "series remains visible, but nothing after that instant is tradeable in reality"
            )
        for observer in self._mark_observers:
            observer.on_mark(state, prices)
        return state

    def _call_strategy(self, index: int, moment: datetime) -> None:
        """Call the strategy for this bar.

        Args:
            index: The replay index.
            moment: The instant, UTC.

        Raises:
            StrategyExecutionError: If the strategy raised.
        """
        try:
            self._request.strategy.on_bar(self._context)
        except Exception as exc:
            message = "the strategy raised while processing a bar"
            raise StrategyExecutionError(
                message,
                context={
                    "index": index,
                    "timestamp": moment.isoformat(),
                    "strategy_id": str(getattr(self._request.strategy, "strategy_id", "")),
                    "error": f"{type(exc).__name__}: {exc}",
                },
                cause=exc,
            ) from exc
        self._warnings.extend(self._context.drain_warnings())

    def _drain_intents(self, index: int, bars: dict[str, BarSnapshot]) -> None:
        """Apply everything the strategy asked for on this bar.

        Args:
            index: The replay index.
            bars: The bar per instrument.

        Cancellations and level changes are applied before new orders, so a rule
        that replaces its bracket in one bar does not briefly hold two.
        """
        self._apply_cancels(index)
        self._apply_levels()
        for intent in self._context.drain_orders():
            self._submit(intent, index, bars)

    def _apply_cancels(self, index: int) -> None:
        """Cancel the working orders the strategy asked to cancel.

        Args:
            index: The replay index.
        """
        for cancel in self._context.drain_cancels():
            if cancel.order_id is not None:
                order_ids: tuple[str, ...] = (
                    (cancel.order_id,)
                    if self._book.cancel(cancel.order_id, RejectionReason.CANCELLED)
                    else ()
                )
            elif cancel.symbol is not None:
                order_ids = self._book.cancel_for_symbol(cancel.symbol, RejectionReason.CANCELLED)
            else:  # pragma: no cover - a cancel intent always names one or the other
                order_ids = ()
            for order_id in order_ids:
                order = self._book.get(order_id)
                if order is not None:
                    self._record_settled(order, index, RejectionReason.CANCELLED)

    def _apply_levels(self) -> None:
        """Move the protective levels the strategy asked to move.

        A level change on an instrument that is flat is silently ignored: a rule
        that manages its stop every bar should not have to check first, and
        there is nothing to attach the level to.
        """
        for level in self._context.drain_levels():
            position = self._positions.get(level.symbol)
            if position is None:
                continue
            if level.clear_stop:
                position.stop_loss = None
            elif level.stop_loss is not None:
                position.stop_loss = level.stop_loss
            if level.clear_target:
                position.take_profit = None
            elif level.take_profit is not None:
                position.take_profit = level.take_profit
            if level.trailing is not None:
                position.trailing = level.trailing
            self._records_stale = True

    # -- order admission -------------------------------------------------------

    def _submit(  # noqa: PLR0911 - each return is one named refusal, recorded as such
        self, intent: Any, index: int, bars: dict[str, BarSnapshot]
    ) -> None:
        """Size, risk-check and submit one intent.

        Args:
            intent: What the strategy asked for.
            index: The replay index.
            bars: The bar per instrument.

        A refusal at any stage is recorded as a rejected order rather than
        dropped: a strategy whose orders never survive must look different in
        the result from one that never signals.
        """
        symbol = intent.request.symbol
        spec = self._specs[symbol]
        bar = bars.get(symbol)
        if bar is None:
            self._record_rejection(intent, index, RejectionReason.NO_MARKET_DATA)
            return

        # The minimum is checked against the size that was asked for, before
        # the grid rounds it: a request for 0.4 lots where the venue's minimum
        # is 1.0 was refused for being too small, not for rounding to nothing,
        # and the ledger must say which.
        requested = self._size(intent, spec, bar)
        refusal = spec.is_tradeable(requested)
        if refusal is not None:
            self._record_rejection(intent, index, refusal, quantity=requested)
            return
        quantity = spec.round_quantity(requested)
        refusal = spec.is_tradeable(quantity)
        if refusal is not None:
            self._record_rejection(intent, index, refusal, quantity=quantity)
            return

        held = self._positions.signed_quantity(symbol)
        signed = quantity * intent.request.side.sign
        increases = held == 0 or (signed > 0) == (held > 0)
        if intent.reduce_only and increases:
            self._record_rejection(intent, index, RejectionReason.REDUCE_ONLY_WOULD_INCREASE)
            return
        if intent.reduce_only and abs(signed) > abs(held) + FLAT_EPSILON:
            quantity = abs(held)
            if spec.is_tradeable(quantity) is not None:
                self._record_rejection(intent, index, RejectionReason.NO_POSITION)
                return
        if not spec.short_selling and held - quantity < 0 and intent.request.side is Side.SELL:
            self._record_rejection(intent, index, RejectionReason.RISK_LIMIT)
            return

        # Orders already submitted on this bar have not filled yet, and a risk
        # check that ignored them would let a strategy open five positions in
        # one bar past a limit of one. A broker reserves margin for a working
        # order; so does this.
        pending_margin, pending_quantity, pending_symbols = self._pending_exposure(bars)
        gross, net = self._positions.exposure(prices=self._last_prices)
        state = self._account.snapshot(
            timestamp=bar.timestamp,
            index=index,
            unrealised=self._positions.unrealised(prices=self._last_prices),
            used_margin=self._positions.used_margin(prices=self._last_prices) + pending_margin,
            gross_exposure=gross,
            net_exposure=net,
            open_positions=len(set(self._positions.symbols()) | pending_symbols),
        )
        reason = self._request.risk.check(
            RiskContext(
                symbol=symbol,
                side=intent.request.side,
                quantity=quantity,
                price=bar.close,
                spec=spec,
                equity=state.equity,
                balance=state.balance,
                free_margin=state.free_margin,
                used_margin=state.used_margin,
                open_positions=state.open_positions,
                current_quantity=held + pending_quantity.get(symbol, 0.0),
                gross_exposure=state.gross_exposure,
                drawdown=state.drawdown,
            )
        )
        if reason is not None:
            self._record_rejection(intent, index, reason, quantity=quantity)
            return

        activation = index if self._request.fill_timing.permits_same_bar else index + 1
        if activation >= len(self._aligned):
            self._record_rejection(
                intent, index, RejectionReason.ENGINE_SHUTDOWN, quantity=quantity
            )
            return

        order = self._book.submit(
            replace(intent.request, quantity=quantity, client_order_id=""),
            submitted_index=index,
            activation_index=activation,
            purpose=intent.purpose,
            exit_reason=intent.exit_reason,
            expires_after_index=self._last_index_of_day(index)
            if intent.request.time_in_force is TimeInForce.DAY
            else None,
        )
        self._book.replace(replace(order, reduce_only=intent.reduce_only))
        self._attach_levels(order.order_id, intent)

    def _pending_exposure(
        self, bars: dict[str, BarSnapshot]
    ) -> tuple[float, dict[str, float], set[str]]:
        """Return what the working orders would commit if they all filled.

        Args:
            bars: The bar per instrument, for pricing a market order.

        Returns:
            ``(reserved_margin, signed_quantity_by_symbol, symbols)``. Only
            orders that would *increase* exposure are counted: reserving margin
            against a close is how an account becomes unable to exit.
        """
        reserved = 0.0
        quantities: dict[str, float] = {}
        symbols: set[str] = set()
        for order in self._book.outstanding():
            if order.purpose != OrderPurpose.ENTRY or order.reduce_only:
                continue
            spec = self._specs[order.symbol]
            bar = bars.get(order.symbol)
            price = (
                order.request.limit_price
                or order.request.stop_price
                or (bar.close if bar is not None else self._last_prices.get(order.symbol, 0.0))
            )
            reserved += spec.margin_required(order.remaining_quantity, price)
            quantities[order.symbol] = quantities.get(order.symbol, 0.0) + (
                order.remaining_quantity * order.side.sign
            )
            symbols.add(order.symbol)
        return reserved, quantities, symbols

    def _size(self, intent: Any, spec: TradingSpec, bar: BarSnapshot) -> float:
        """Return the quantity an intent should trade.

        Args:
            intent: What the strategy asked for.
            spec: The instrument's trading terms.
            bar: The bar the strategy has just seen.

        Returns:
            The quantity. A size the strategy stated explicitly wins over the
            sizer: a rule that says "two contracts" means two, and a study that
            wants the sizer to decide instead says so on the request. Closing
            orders are never resized - a sizer that shrank a close would leave a
            residue the strategy did not ask to keep.

        The price used is this bar's close, which is what the strategy saw. The
        actual fill is the next bar's open, so a sizer's output is an estimate
        made from the latest knowable price rather than from the fill price -
        which is exactly the position a live trader is in.
        """
        if intent.purpose != OrderPurpose.ENTRY or intent.use_suggested_quantity:
            return float(intent.request.quantity)
        return float(
            self._request.sizer.size(
                SizingContext(
                    symbol=intent.request.symbol,
                    side=intent.request.side,
                    price=bar.close,
                    spec=spec,
                    equity=self._account.equity(
                        unrealised=self._positions.unrealised(prices=self._last_prices)
                    ),
                    free_margin=self._free_margin(),
                    suggested_quantity=None,
                    stop_loss=intent.stop_loss,
                    current_quantity=self._positions.signed_quantity(intent.request.symbol),
                )
            )
        )

    def _attach_levels(self, order_id: str, intent: Any) -> None:
        """Remember the protective levels an order's fill should attach.

        Args:
            order_id: The order.
            intent: The intent carrying the levels.
        """
        self._pending_levels[order_id] = (intent.stop_loss, intent.take_profit, intent.trailing)

    # -- execution -------------------------------------------------------------

    def _execute(
        self,
        *,
        order: WorkingOrder,
        quantity: float,
        reference_price: float,
        bar: BarSnapshot,
        spec: TradingSpec,
        note: str,
    ) -> None:
        """Apply costs to a matched order and move the position.

        Args:
            order: The order that matched.
            quantity: How much traded.
            reference_price: The price the order's terms implied.
            bar: The bar it traded on.
            spec: The instrument's trading terms.
            note: The execution model's explanation, for the ledger.
        """
        if order.reduce_only:
            # Re-checked here and not only at submission. A resting exit order
            # whose position was closed by a stop three bars ago would otherwise
            # fill into an empty book and *open* a position in the exit's
            # direction - a short where the strategy asked to flatten a long.
            held = self._positions.get(order.symbol)
            opposing = held.quantity if held is not None and held.side is not order.side else 0.0
            if opposing <= FLAT_EPSILON:
                self._book.cancel(order.order_id, RejectionReason.NO_POSITION)
                self._record_settled(
                    order,
                    bar.index,
                    RejectionReason.NO_POSITION,
                    note="the position this order would have reduced is already closed",
                )
                return
            quantity = min(quantity, opposing)

        self._sequence += 1
        side = order.side
        half_spread = self._request.costs.half_spread(price=reference_price, bar=bar)
        slip = self._request.costs.slip(
            price=reference_price,
            quantity=quantity,
            bar=bar,
            spec=spec,
            side=side,
            sequence=self._sequence,
        )
        price = reference_price + side.sign * (half_spread + slip)
        if price <= 0:
            self._book.cancel(order.order_id, RejectionReason.UNTRADEABLE_BAR)
            self._record_settled(
                order,
                bar.index,
                RejectionReason.UNTRADEABLE_BAR,
                note="costs pushed the fill price to zero or below",
            )
            return

        commission = self._request.costs.charge(
            price=price,
            quantity=quantity,
            contract_size=spec.contract_size,
            symbol=order.symbol,
            side=side,
        )
        spread_cost = half_spread * quantity * spec.contract_size
        slippage_cost = slip * quantity * spec.contract_size

        filled = order.with_fill(quantity, price)
        self._book.replace(filled)

        fill = Fill(
            order_id=order.order_id,
            symbol=order.symbol,
            side=side,
            quantity=quantity,
            reference_price=reference_price,
            price=price,
            timestamp=bar.timestamp,
            index=bar.index,
            commission=commission,
            spread_cost=spread_cost,
            slippage_cost=slippage_cost,
            is_exit=order.purpose
            in {OrderPurpose.EXIT, OrderPurpose.PROTECTIVE, OrderPurpose.LIQUIDATION},
            exit_reason=order.exit_reason,
            note=note,
        )
        self._settle_fill(fill, spec, order)

        if filled.status is OrderStatus.FILLED:
            self._record_settled(filled, bar.index, None, note=note)

    def _settle_fill(self, fill: Fill, spec: TradingSpec, order: WorkingOrder) -> None:
        """Move the position book and the account for one executed leg.

        Args:
            fill: The leg.
            spec: The instrument's trading terms.
            order: The order it belongs to.

        A leg that meets an opposing position closes it first and opens the
        remainder in the new direction, producing a completed trade for the
        closed part. The leg's costs are split between the two by quantity, so
        nothing is dropped and nothing is charged twice.

        Portfolio observers are told *after* the book and the account have
        moved, so an observer that maintains its own book applies the same leg
        to the same prior state the engine did.

        The strategy's ``on_fill`` hook is called last, after the observers, so
        a portfolio-level risk control has already seen the leg before the rule
        that produced it can react to it. Its position snapshots are refreshed
        first; the account snapshot is this bar's mark, taken before the fill.
        A strategy without the hook pays one set-membership test per leg
        (`ADR-0022 <../../../docs/adr/0022-the-engine-calls-the-fill-hook-it-declares.md>`_).
        """
        self._settle_fill_into_book(fill, spec, order)
        for observer in self._fill_observers:
            observer.on_fill(fill, spec)
        if "on_fill" in self._hooks:
            self._context.refresh_positions(self._domain_positions())
            self._call_hook("on_fill", fill)

    def _settle_fill_into_book(self, fill: Fill, spec: TradingSpec, order: WorkingOrder) -> None:
        """Move the position book and the account, without notifying anyone.

        Args:
            fill: The leg.
            spec: The instrument's trading terms.
            order: The order it belongs to.
        """
        self._account.charge_commission(fill.commission)
        self._account.record_price_costs(spread=fill.spread_cost, slippage=fill.slippage_cost)
        self._fills.record(fill)
        self._records_stale = True

        held = self._positions.get(fill.symbol)
        levels = self._pending_levels.pop(order.order_id, (None, None, None))

        if held is None or held.side is fill.side:
            self._positions.open(
                symbol=fill.symbol,
                side=fill.side,
                quantity=fill.quantity,
                price=fill.price,
                reference_price=fill.reference_price,
                commission=fill.commission,
                spread=fill.spread_cost,
                slippage=fill.slippage_cost,
                timestamp=fill.timestamp,
                index=fill.index,
                spec=spec,
                stop_loss=levels[0],
                take_profit=levels[1],
                trailing=levels[2],
                strategy_id=str(getattr(self._request.strategy, "strategy_id", "")),
            )
            return

        closing = min(fill.quantity, held.quantity)
        share = closing / fill.quantity
        closed = self._positions.close(
            symbol=fill.symbol,
            quantity=closing,
            price=fill.price,
            reference_price=fill.reference_price,
            commission=fill.commission * share,
            spread=fill.spread_cost * share,
            slippage=fill.slippage_cost * share,
            timestamp=fill.timestamp,
            exit_reason=order.exit_reason or ExitReason.SIGNAL,
        )
        self._account.realise(closed.realised_cash)
        self._trades.record(closed.trade)
        self._call_hook("on_trade", closed.trade)

        remainder = fill.quantity - closing
        if remainder > FLAT_EPSILON:
            self._positions.open(
                symbol=fill.symbol,
                side=fill.side,
                quantity=remainder,
                price=fill.price,
                reference_price=fill.reference_price,
                commission=fill.commission * (1.0 - share),
                spread=fill.spread_cost * (1.0 - share),
                slippage=fill.slippage_cost * (1.0 - share),
                timestamp=fill.timestamp,
                index=fill.index,
                spec=spec,
                stop_loss=levels[0],
                take_profit=levels[1],
                trailing=levels[2],
                strategy_id=str(getattr(self._request.strategy, "strategy_id", "")),
            )

    def _forced_exit(
        self,
        *,
        position: EnginePosition,
        quantity: float,
        reference_price: float,
        bar: BarSnapshot,
        reason: ExitReason,
        purpose: str,
        note: str = "",
    ) -> None:
        """Close a position the engine decided to close.

        Args:
            position: The position.
            quantity: How much to close.
            reference_price: The level the exit trades at, before costs.
            bar: The bar it happens on.
            reason: Why.
            purpose: Whether it was protective or a liquidation, for the ledger.
            note: Explanation, for example how an ambiguous bar was resolved.

        Protective exits and end-of-data liquidations are not orders the
        strategy submitted, and they are still recorded as orders - so the
        ledger accounts for every fill, and a reader can see that a position was
        closed by a stop rather than by a decision.
        """
        from aqrp.domain.orders import OrderRequest  # noqa: PLC0415 - domain import at the boundary

        exit_side = position.side.opposite
        order = self._book.submit(
            OrderRequest(
                symbol=position.symbol,
                side=exit_side,
                quantity=quantity,
                order_type=OrderType.MARKET,
                reduce_only=True,
                created_at=bar.timestamp,
            ),
            submitted_index=bar.index,
            activation_index=bar.index,
            purpose=purpose,
            exit_reason=reason,
        )
        self._execute(
            order=order,
            quantity=quantity,
            reference_price=reference_price,
            bar=bar,
            spec=position.spec,
            note=note,
        )

    def _settle(self, index: int, moment: datetime, bars: dict[str, BarSnapshot]) -> None:
        """Close out the run.

        Args:
            index: The final replay index.
            moment: The final instant, UTC.
            bars: The bar per instrument at that instant.

        Outstanding orders are cancelled and recorded. Open positions are closed
        at the final close under the default policy, marked
        :attr:`~aqrp.domain.enums.ExitReason.BACKTEST_END` so a study can
        exclude them: a position closed because the file ended is not a strategy
        decision, and counting it as one flatters a rule that holds its losers.
        """
        for order in self._book.outstanding():
            self._book.cancel(order.order_id, RejectionReason.ENGINE_SHUTDOWN)
            self._record_settled(order, index, RejectionReason.ENGINE_SHUTDOWN)

        if self._request.end_of_data is not EndOfDataPolicy.CLOSE:
            if not self._positions.is_flat:
                self._warnings.append(
                    f"{len(self._positions)} position(s) were still open when the series "
                    "ended and were left open by request; the trade statistics describe "
                    "closed round trips only"
                )
            return

        for position in self._positions.open_positions():
            bar = bars.get(position.symbol)
            price = bar.close if bar is not None else self._last_prices[position.symbol]
            snapshot = bar or BarSnapshot(
                symbol=position.symbol,
                index=index,
                timestamp=moment,
                open=price,
                high=price,
                low=price,
                close=price,
                volume=0.0,
            )
            self._forced_exit(
                position=position,
                quantity=position.quantity,
                reference_price=price,
                bar=snapshot,
                reason=ExitReason.BACKTEST_END,
                purpose=OrderPurpose.LIQUIDATION,
                note="closed because the series ended",
            )

    def _discard_pending(self) -> None:
        """Warn about anything still queued once the run has been closed out.

        A strategy may queue an order from ``on_finish``, or from ``on_fill``
        during the end-of-data liquidation. Both happen after the loop's last
        drain, so neither can be executed - there is no bar left. The queue is
        emptied and the count is reported, because a request that vanished
        without trace is the one thing worse than a request that was refused.
        """
        if not self._context.has_pending():
            return
        pending = (
            len(self._context.drain_orders())
            + len(self._context.drain_cancels())
            + len(self._context.drain_levels())
        )
        self._warnings.append(
            f"{pending} strategy request(s) were still queued after the run was closed out "
            "and were discarded; no bar remained to execute them against"
        )

    # -- recording -------------------------------------------------------------

    def _record_settled(
        self,
        order: WorkingOrder,
        index: int,
        rejection: RejectionReason | None,
        *,
        note: str = "",
    ) -> None:
        """Record an order's terminal state in the ledger.

        Args:
            order: The order.
            index: The replay index it settled on.
            rejection: Why it was refused, when it was.
            note: Explanation for the ledger.
        """
        current = self._book.get(order.order_id) or order
        legs = self._fills.for_order(order.order_id)
        status = current.status
        if rejection is not None and current.filled_quantity <= 0:
            status = (
                OrderStatus.EXPIRED
                if rejection is RejectionReason.EXPIRED
                else OrderStatus.CANCELLED
            )
        result = OrderResult(
            order_id=order.order_id,
            client_order_id=order.request.client_order_id,
            symbol=order.symbol,
            side=order.side,
            status=status if status.is_terminal else OrderStatus.CANCELLED,
            requested_quantity=order.request.quantity,
            filled_quantity=current.filled_quantity,
            average_price=current.average_fill_price,
            reference_price=legs[0].reference_price if legs else None,
            commission=sum((leg.commission for leg in legs), 0.0),
            slippage=sum((leg.price_cost for leg in legs), 0.0),
            submitted_at=order.request.created_at,
            completed_at=legs[-1].timestamp if legs else None,
            rejection_reason=str(rejection) if rejection is not None else "",
        )
        self._orders_ledger.record(
            OrderRecord(
                result=result,
                purpose=order.purpose,
                submitted_index=order.submitted_index,
                settled_index=index,
                spread_cost=sum((leg.spread_cost for leg in legs), 0.0),
                slippage_cost=sum((leg.slippage_cost for leg in legs), 0.0),
                rejection=rejection,
                note=note,
            )
        )

    def _record_rejection(
        self,
        intent: Any,
        index: int,
        reason: RejectionReason,
        *,
        quantity: float | None = None,
    ) -> None:
        """Record an intent that never became a working order.

        Args:
            intent: What the strategy asked for.
            index: The replay index.
            reason: Why it was refused.
            quantity: The size it had reached when it was refused.
        """
        size = quantity if quantity and quantity > 0 else intent.request.quantity
        self._orders_ledger.record(
            OrderRecord(
                result=OrderResult.rejected(
                    order_id=f"rej-{len(self._orders_ledger) + 1:06d}",
                    symbol=intent.request.symbol,
                    side=intent.request.side,
                    quantity=max(size, _MINIMUM_RECORDED_QUANTITY),
                    reason=str(reason),
                ),
                purpose=intent.purpose,
                submitted_index=index,
                settled_index=index,
                rejection=reason,
            )
        )

    # -- assembly --------------------------------------------------------------

    def _build_manifest(self) -> RunManifest:
        """Return the run's manifest, built before any bar is processed.

        Returns:
            The manifest.
        """
        return RunManifest(
            engine_version=ENGINE_VERSION,
            dataset_hashes=hash_dataset(self._request.data),
            dataset_rows={
                symbol: len(chunk) for symbol, chunk in sorted(self._request.data.items())
            },
            dataset_span=self._aligned.span,
            strategy=describe_strategy(self._request.strategy),
            configuration={
                **self._request.configuration(),
                "columns": self._columns.fingerprints(),
            },
            execution_model=_fingerprint(self._request.execution, "execution"),
            cost_model=self._request.costs.fingerprint(),
            sizer=_fingerprint(self._request.sizer, "sizer"),
            risk_controls=self._request.risk.fingerprint(),
            instruments={
                symbol: spec.fingerprint() for symbol, spec in sorted(self._specs.items())
            },
            seed=self._request.seed,
        )

    def _pre_run_warnings(self) -> None:
        """Record what the engine had to assume, before it assumes it."""
        costs = self._request.costs.fingerprint()
        if (
            costs.get("spread") == "none"
            and costs.get("slippage") == "none"
            and costs.get("commission") == "none"
        ):
            self._warnings.append(
                "no transaction costs were modelled: this result is an upper bound "
                "on what the rule could have achieved, not an estimate of it"
            )
        defaulted = self._request.defaulted_specs()
        if defaulted:
            self._warnings.append(
                f"no trading terms were supplied for {list(defaulted)}; a generic "
                "specification was used - contract size 1, leverage 1, no minimum size"
            )
        if self._request.fill_timing.permits_same_bar:
            self._warnings.append(
                "same-bar fills were permitted: an order issued from a bar's close "
                "executed at that same close, which is look-ahead unless the order "
                "was genuinely routed before the auction"
            )
        if self._request.indicator_mode is IndicatorMode.STREAMED:
            self._warnings.append(
                "indicators were computed bar by bar from a bounded buffer; "
                "convergent and anchored indicators do not reproduce their "
                "whole-series values exactly"
            )

    def _finish(self, manifest: RunManifest, started: float, state: Any) -> BacktestResult:
        """Assemble the result and reconcile the cost totals.

        Args:
            manifest: The run's manifest.
            started: Monotonic time the run began.
            state: The final account snapshot.

        Returns:
            The result.

        Raises:
            AccountingError: If the fills' cost totals disagree with the
                account's. The two are accumulated independently - one per leg,
                one per charge - so agreement is evidence rather than tautology.
        """
        from aqrp.engine.accounting import _assert_close  # noqa: PLC0415 - internal reconciliation

        totals = self._fills.totals()
        for name, ledger_total, account_total in (
            ("commission", totals["commission"], self._account.commission_paid),
            ("spread", totals["spread"], self._account.spread_paid),
            ("slippage", totals["slippage"], self._account.slippage_paid),
        ):
            _assert_close(f"{name} ledger != account", ledger_total, account_total, state)

        equity = self._curve.freeze()
        trades = self._trades.trades()
        positions, _ = self._positions.to_domain(prices=self._last_prices)
        return BacktestResult(
            manifest=manifest,
            equity=equity,
            orders=self._orders_ledger,
            fills=self._fills,
            trades=self._trades,
            metrics=compute_metrics(
                equity,
                trades,
                periods_per_year=self._request.periods_per_year,
                risk_free_rate=self._request.risk_free_rate,
                exposure_periods=self._exposure_periods,
                currency=self._request.currency,
                start=self._moment(0) if len(self._aligned) else None,
                end=self._moment(len(self._aligned) - 1) if len(self._aligned) else None,
            ),
            trade_statistics=compute_trade_statistics(trades, currency=self._request.currency),
            final_state=state,
            open_positions=positions,
            warnings=tuple(self._warnings),
            bars_processed=len(self._aligned),
            exposure_periods=self._exposure_periods,
            elapsed_seconds=time.monotonic() - started,
            name=self._request.name,
            metadata=dict(self._request.metadata),
        )

    # -- helpers ---------------------------------------------------------------

    def _moment(self, index: int) -> datetime:
        """Return the replay instant at an index, as an aware UTC datetime.

        Args:
            index: The replay index.

        Returns:
            The instant.
        """
        from aqrp.engine.view import _to_datetime  # noqa: PLC0415 - shared conversion

        return _to_datetime(self._timestamps[index])

    def _last_index_of_day(self, index: int) -> int:
        """Return the last replay index sharing a calendar day with ``index``.

        Args:
            index: The bar the order was submitted on.

        Returns:
            The index after which a day order expires.

        The day is the **UTC** calendar day. A venue's trading day is a session
        concept and Module 008 owns it; adopting one here would make a day
        order's lifetime depend on which calendar a caller happened to attach,
        which is a decision that belongs on the request rather than in the loop.
        The limitation is stated in ``docs/BACKTEST.md`` rather than hidden.
        """
        if self._days is None:
            self._days = self._timestamps.astype("datetime64[D]")
        day = self._days[index]
        return int(np.searchsorted(self._days, day, side="right")) - 1

    def _previous_close(self, symbol: str, index: int) -> float | None:
        """Return an instrument's previous close, for gap detection.

        Args:
            symbol: The instrument.
            index: The current replay index.

        Returns:
            The prior close, or ``None`` on the first bar.
        """
        if index == 0:
            return None
        return float(self._aligned.chunks[symbol].close[index - 1])

    def _free_margin(self) -> float:
        """Return margin available at the latest marking prices."""
        unrealised = self._positions.unrealised(prices=self._last_prices)
        return self._account.equity(unrealised=unrealised) - self._positions.used_margin(
            prices=self._last_prices
        )

    def _stop_reason(self, position: EnginePosition) -> ExitReason:
        """Return whether a stop exit came from the trail or the fixed level.

        Args:
            position: The position being closed.

        Returns:
            The exit reason. The distinction is diagnostic: a rule whose exits
            are mostly trailing stops behaves very differently from one whose
            exits are mostly its original stop, at identical returns.
        """
        if position.trailing is None:
            return ExitReason.STOP_LOSS
        effective = position.effective_stop()
        if position.stop_loss is not None and effective == position.stop_loss:
            return ExitReason.STOP_LOSS
        return ExitReason.TRAILING_STOP

    def _domain_positions(self) -> dict[str, Any]:
        """Return immutable records of the open positions, keyed by symbol.

        Rebuilt only when something changed. Constructing a validated domain
        model per position per bar is one of the loop's largest costs, and on
        the overwhelming majority of bars nothing about the positions has moved
        - so the records are cached and the cache is invalidated by the three
        places that can change them: a fill, a level change, and a trailing stop
        ratcheting on a new extreme.
        """
        if self._records_stale:
            self._position_records = {
                position.symbol: position.to_domain()
                for position in self._positions.open_positions()
            }
            self._records_stale = False
        return self._position_records

    def _call_hook(self, name: str, *args: Any) -> None:
        """Call an optional strategy hook if the strategy implements it.

        Args:
            name: The hook's name.
            *args: Arguments after the context.

        Raises:
            StrategyExecutionError: If the hook raised.
        """
        if name not in self._hooks:
            return
        hook = getattr(self._request.strategy, name)
        try:
            hook(self._context, *args)
        except Exception as exc:
            message = f"the strategy raised in {name}"
            raise StrategyExecutionError(
                message,
                context={
                    "hook": name,
                    "index": self._cursor.index,
                    "strategy_id": str(getattr(self._request.strategy, "strategy_id", "")),
                    "error": f"{type(exc).__name__}: {exc}",
                },
                cause=exc,
            ) from exc
        self._warnings.extend(self._context.drain_warnings())


def _fingerprint(model: Any, kind: str) -> dict[str, Any]:
    """Return a component's fingerprint, falling back to its class name.

    Args:
        model: The component.
        kind: What sort it is, for the fallback key.

    Returns:
        Its ``fingerprint()``, or a mapping naming its class - so a third-party
        component still leaves a trace in the manifest rather than vanishing.
    """
    fingerprint = getattr(model, "fingerprint", None)
    if callable(fingerprint):
        result = fingerprint()
        if isinstance(result, dict):
            return dict(result)
    return {kind: type(model).__name__}


#: `OrderResult` refuses a non-positive requested quantity, so a rejection
#: recorded for a sizer that produced zero still needs a positive number to
#: carry. The rejection reason is what a reader acts on; this is bookkeeping.
_MINIMUM_RECORDED_QUANTITY = 1e-9
