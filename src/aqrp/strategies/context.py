"""What a rule may read, and the only thing it may ask for.

This is the module's look-ahead boundary, and it is *structural* rather than
documented. A rule never receives a dataset, a frame, an array or a file. It
receives this object, and every price it can reach arrives through Module 013's
:class:`~aqrp.engine.view.SeriesView`, which reads through the replay cursor and
raises :class:`~aqrp.engine.errors.LookaheadError` on any positive offset. There
is no spelling for the next bar, so a rule that reaches forward gets an exception
naming the offset rather than a plausible number.

Three restrictions are added on top of Module 013's:

**The universe.** A rule may only reach an instrument it declared. Asking for
another raises :class:`~aqrp.strategies.errors.UniverseError` rather than
returning an empty view, because a rule trading a symbol its record does not name
produces a result whose attribution cannot be reconstructed.

**The dependencies.** A rule may only read an indicator or feature column it
declared. This is what makes the declaration honest: a rule that could read any
column the run happened to build would have a warm-up nobody could compute and a
dependency set nobody could reproduce.

**No engine state.** The engine context is held privately and is reachable
through no public member. A rule cannot submit an order, cannot fill one, cannot
touch the order book, the position book or the account, and cannot change a
protective level on a position it does not own. It emits *intents*, which the
runner drains, sizes and hands to Module 013 - where sizing, the venue's terms,
Module 013's risk controls and Module 015's portfolio limits all still apply.

**Portfolio state is readable and immutable.** The account snapshot is frozen and
positions are frozen domain records, so a rule inspecting its exposure cannot
edit the run's accounting through what it was handed.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from aqrp.domain.enums import PriceField
from aqrp.strategies.errors import (
    IntentError,
    StrategyDefinitionError,
    UniverseError,
    WarmupError,
)
from aqrp.strategies.signals import StrategySignal

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime

    from aqrp.domain.market_data import Bar
    from aqrp.domain.positions import Position
    from aqrp.engine.accounting import AccountState
    from aqrp.engine.context import StrategyContext
    from aqrp.engine.view import MarketView, SeriesView
    from aqrp.strategies.enums import Signal
    from aqrp.strategies.intents import OrderIntent
    from aqrp.strategies.parameters import StrategyParameters
    from aqrp.strategies.spec import StrategySpec
    from aqrp.strategies.state import StrategyState

__all__ = ["DecisionContext"]


class DecisionContext:
    """Everything a rule may read, and everything it may ask for.

    Created once per run and re-read on every bar. The views inside it move with
    the replay cursor rather than being rebuilt, so calling a rule costs no
    allocation.

    Attributes:
        spec: The strategy's declaration - universe, parameters, dependencies
            and warm-up.
        state: The rule's own mutable state, and the only place it may keep any.

    Example:
        >>> import numpy as np
        >>> from aqrp.domain.chunks import BarChunk
        >>> from aqrp.engine.context import StrategyContext
        >>> from aqrp.engine.view import MarketView, ReplayCursor
        >>> from aqrp.strategies.parameters import ParameterSchema
        >>> from aqrp.strategies.spec import StrategySpec
        >>> from aqrp.strategies.state import StrategyState
        >>> chunk = BarChunk.from_arrays(
        ...     ["2026-01-01", "2026-01-02"],
        ...     [1.0, 2.0],
        ...     [1.5, 2.5],
        ...     [0.5, 1.5],
        ...     [1.2, 2.2],
        ...     [10.0, 20.0],
        ... )
        >>> cursor = ReplayCursor(length=2)
        >>> engine = StrategyContext(
        ...     cursor=cursor,
        ...     markets={"X": MarketView("X", chunk, cursor)},
        ...     indicators={},
        ...     features={},
        ... )
        >>> spec = StrategySpec.of(
        ...     strategy_id="demo",
        ...     version="1.0.0",
        ...     universe=("X",),
        ...     schema=ParameterSchema(),
        ... )
        >>> context = DecisionContext(spec=spec, state=StrategyState(), engine=engine)
        >>> _ = cursor.advance()
        >>> context.price()
        1.2
        >>> context.market("Y")
        Traceback (most recent call last):
            ...
        aqrp.strategies.errors.UniverseError: this strategy did not declare that instrument ...
    """

    __slots__ = (
        "_emitted",
        "_engine",
        "_feature_columns",
        "_indicator_columns",
        "_seen_ids",
        "_session",
        "_signals",
        "spec",
        "state",
    )

    def __init__(
        self,
        *,
        spec: StrategySpec,
        state: StrategyState,
        engine: StrategyContext,
    ) -> None:
        """Bind a declaration, a state and one run's bounded market view.

        Args:
            spec: The strategy's declaration.
            state: The rule's state.
            engine: Module 013's context for this run. Held privately: it is the
                only object here that could submit an order, and no public
                member returns it.
        """
        self.spec = spec
        self.state = state
        self._engine = engine
        self._indicator_columns = frozenset(spec.dependencies.indicator_columns())
        self._feature_columns = frozenset(spec.dependencies.feature_columns())
        self._emitted: list[OrderIntent] = []
        self._signals: list[StrategySignal] = []
        self._seen_ids: set[str] = set()
        self._session = ""

    # -- where the replay has got to -------------------------------------------

    @property
    def index(self) -> int:
        """Return the current replay index; ``-1`` before the first bar."""
        return self._engine.index

    @property
    def bars_seen(self) -> int:
        """Return how many bars the replay has reached."""
        return self._engine.bars_seen

    @property
    def is_last_bar(self) -> bool:
        """Return whether this is the final instant of the replay."""
        return self._engine.is_last_bar

    @property
    def now(self) -> datetime:
        """Return the current replay instant, UTC.

        One instant for the whole context, not one per instrument: Module 013
        projects every instrument in a run onto a single timeline, so the bar
        being decided has one timestamp however many symbols were declared. An
        instrument that was not trading at this instant is *readable* and not
        tradeable, which :meth:`has_bar` reports.

        Raises:
            LookaheadError: Before the replay reaches its first bar.
        """
        return self._engine.market_for(self.spec.universe[0]).timestamp

    @property
    def warmup(self) -> int:
        """Return the first replay index at which the rule may decide."""
        return self.spec.warmup

    @property
    def is_warm(self) -> bool:
        """Return whether every declared dependency has reached a real value.

        The index test alone: at or beyond the composed warm-up bar. It is what
        the runner gates on, and it is deliberately cheap, because it is
        evaluated once per bar for the whole of a run.
        """
        return self._engine.index >= self.spec.warmup

    def is_ready(self, symbol: str | None = None) -> bool:
        """Return whether every declared column currently holds a real number.

        Args:
            symbol: The instrument; omitted for a single-instrument strategy.

        Returns:
            Whether the rule is warm *and* no declared column is ``nan`` at this
            bar. Stronger than :attr:`is_warm`, and the check a rule should make
            when its instrument may not have printed a bar at this instant - in
            a multi-instrument run the columns of an instrument that was not
            trading carry no new value.
        """
        if not self.is_warm:
            return False
        canonical = self.spec.require(symbol) if symbol is not None else self._only_symbol()
        indicators = self._engine.indicators(canonical)
        features = self._engine.features(canonical)
        return all(indicators[name].is_finite for name in sorted(self._indicator_columns)) and all(
            features[name].is_finite for name in sorted(self._feature_columns)
        )

    # -- the universe ----------------------------------------------------------

    @property
    def symbols(self) -> tuple[str, ...]:
        """Return the declared universe, sorted."""
        return self.spec.universe

    @property
    def is_single_instrument(self) -> bool:
        """Return whether the strategy declared exactly one instrument."""
        return not self.spec.is_multi_instrument

    # -- market data -----------------------------------------------------------

    def market(self, symbol: str | None = None) -> MarketView:
        """Return one instrument's cursor-bounded view.

        Args:
            symbol: The instrument; omitted for a single-instrument strategy.

        Returns:
            Module 013's :class:`~aqrp.engine.view.MarketView`: the five price
            columns and the current bar, each readable only up to the cursor and
            with no way to reach the underlying series.

        Raises:
            UniverseError: If the instrument is not in the declared universe, or
                the strategy declared several and named none.
        """
        canonical = self.spec.require(symbol) if symbol is not None else self._only_symbol()
        return self._engine.market_for(canonical)

    def bar(self, symbol: str | None = None) -> Bar:
        """Return the current bar as a validated domain object.

        Args:
            symbol: The instrument; omitted for a single-instrument strategy.

        Returns:
            The bar. Constructing one allocates and validates, so this is for a
            boundary where a domain object is genuinely wanted; a rolling
            comparison should read the column views instead.

        Raises:
            UniverseError: If the instrument is not declared.
            LookaheadError: If the replay has not started.
        """
        return self.market(symbol).bar()

    def price(self, symbol: str | None = None, field: PriceField = PriceField.CLOSE) -> float:
        """Return one of the current bar's prices.

        Args:
            symbol: The instrument; omitted for a single-instrument strategy.
            field: Which price to read. Every field but the open is unknown
                while a bar is forming, which is why a decision taken from one
                cannot execute until the next bar.

        Returns:
            The price.

        Raises:
            UniverseError: If the instrument is not declared.
            LookaheadError: If the replay has not started.
        """
        return self.market(symbol).price(field)

    def closes(self, symbol: str | None = None) -> SeriesView:
        """Return the closing-price column, readable only up to now.

        Args:
            symbol: The instrument; omitted for a single-instrument strategy.

        Returns:
            The bounded view. ``view.value`` is this bar, ``view[-1]`` the one
            before, ``view.window(20)`` the last twenty; there is no offset that
            returns a later bar.

        Raises:
            UniverseError: If the instrument is not declared.
        """
        return self.market(symbol).close

    def has_bar(self, symbol: str | None = None) -> bool:
        """Return whether an instrument printed a bar at this instant.

        Args:
            symbol: The instrument; omitted for a single-instrument strategy.

        Returns:
            Whether this instrument was trading. ``False`` for a symbol on
            holiday while another in the universe was open: the engine will not
            fill an order against a bar that did not happen, and a rule should
            not read one as if it had.

        Raises:
            UniverseError: If the instrument is not declared.
        """
        return self.market(symbol).has_bar

    # -- declared columns ------------------------------------------------------

    def indicator(self, name: str, symbol: str | None = None) -> SeriesView:
        """Return a declared indicator column, readable only up to now.

        Args:
            name: The column name, as
                :meth:`~aqrp.indicators.contract.BoundIndicator.column_names`
                produces it.
            symbol: The instrument; omitted for a single-instrument strategy.

        Returns:
            The bounded view.

        Raises:
            UniverseError: If the instrument is not declared.
            StrategyDefinitionError: If the strategy did not declare the column,
                naming the ones it did. Refused rather than served: a rule
                reading a column it never declared has a warm-up nobody
                computed.
        """
        canonical = self.spec.require(symbol) if symbol is not None else self._only_symbol()
        self._require_column(name, declared=self._indicator_columns, kind="indicator")
        return self._engine.indicators(canonical)[name]

    def feature(self, name: str, symbol: str | None = None) -> SeriesView:
        """Return a declared feature column, readable only up to now.

        Args:
            name: The column name, as
                :attr:`~aqrp.features.spec.FeatureSpec.name` produces it.
            symbol: The instrument; omitted for a single-instrument strategy.

        Returns:
            The bounded view.

        Raises:
            UniverseError: If the instrument is not declared.
            StrategyDefinitionError: If the strategy did not declare the column.
        """
        canonical = self.spec.require(symbol) if symbol is not None else self._only_symbol()
        self._require_column(name, declared=self._feature_columns, kind="feature")
        return self._engine.features(canonical)[name]

    def indicator_value(self, name: str, symbol: str | None = None) -> float:
        """Return a declared indicator's value at this bar.

        Args:
            name: The column name.
            symbol: The instrument; omitted for a single-instrument strategy.

        Returns:
            The value, which is ``nan`` during the indicator's warm-up.

        Raises:
            UniverseError: If the instrument is not declared.
            StrategyDefinitionError: If the column is not declared.
            LookaheadError: If the replay has not started.
        """
        return self.indicator(name, symbol).value

    def feature_value(self, name: str, symbol: str | None = None) -> float:
        """Return a declared feature's value at this bar.

        Args:
            name: The column name.
            symbol: The instrument; omitted for a single-instrument strategy.

        Returns:
            The value, which is ``nan`` during the feature's warm-up.

        Raises:
            UniverseError: If the instrument is not declared.
            StrategyDefinitionError: If the column is not declared.
            LookaheadError: If the replay has not started.
        """
        return self.feature(name, symbol).value

    # -- portfolio state, read-only --------------------------------------------

    @property
    def account(self) -> AccountState:
        """Return the frozen account snapshot at this bar.

        Raises:
            EngineConfigurationError: Before the replay reaches its first bar,
                where there is no marked state to report.
        """
        return self._engine.account

    @property
    def equity(self) -> float:
        """Return account equity at this bar."""
        return self._engine.equity

    @property
    def balance(self) -> float:
        """Return settled cash at this bar."""
        return self.account.balance

    @property
    def free_margin(self) -> float:
        """Return the margin available at this bar.

        This is the "available capital" a rule may size against. It is
        *readable*; what is actually deployed is Module 015's decision.
        """
        return self.account.free_margin

    @property
    def realised_pnl(self) -> float:
        """Return profit crystallised since inception, gross of commission."""
        return self.account.realised_pnl

    @property
    def unrealised_pnl(self) -> float:
        """Return open profit across the book at the marking prices."""
        return self.account.unrealised_pnl

    @property
    def gross_exposure(self) -> float:
        """Return the total absolute notional held."""
        return self.account.gross_exposure

    @property
    def net_exposure(self) -> float:
        """Return the signed notional held."""
        return self.account.net_exposure

    @property
    def drawdown(self) -> float:
        """Return how far below its peak the account is, as a fraction."""
        return self.account.drawdown

    def position(self, symbol: str | None = None) -> Position | None:
        """Return the open position in an instrument.

        Args:
            symbol: The instrument; omitted for a single-instrument strategy.

        Returns:
            A frozen domain record of the exposure, or ``None`` when flat. A
            copy of the engine's state rather than a handle on it: a rule that
            mutated what it was handed here would be editing the run's
            accounting.

        Raises:
            UniverseError: If the instrument is not declared.
        """
        canonical = self.spec.require(symbol) if symbol is not None else self._only_symbol()
        return self._engine.position(canonical)

    def quantity(self, symbol: str | None = None) -> float:
        """Return the signed size held in an instrument.

        Args:
            symbol: The instrument; omitted for a single-instrument strategy.

        Returns:
            Positive for long, negative for short, ``0.0`` when flat.

        Raises:
            UniverseError: If the instrument is not declared.
        """
        position = self.position(symbol)
        return position.signed_quantity if position is not None else 0.0

    def average_entry(self, symbol: str | None = None) -> float | None:
        """Return the volume-weighted entry price of an open position.

        Args:
            symbol: The instrument; omitted for a single-instrument strategy.

        Returns:
            The price, or ``None`` when flat.

        Raises:
            UniverseError: If the instrument is not declared.
        """
        position = self.position(symbol)
        return position.average_entry_price if position is not None else None

    def is_long(self, symbol: str | None = None) -> bool:
        """Return whether a long position is held.

        Args:
            symbol: The instrument; omitted for a single-instrument strategy.

        Returns:
            Whether the held size is positive.

        Raises:
            UniverseError: If the instrument is not declared.
        """
        return self.quantity(symbol) > 0

    def is_short(self, symbol: str | None = None) -> bool:
        """Return whether a short position is held.

        Args:
            symbol: The instrument; omitted for a single-instrument strategy.

        Returns:
            Whether the held size is negative.

        Raises:
            UniverseError: If the instrument is not declared.
        """
        return self.quantity(symbol) < 0

    def is_flat(self, symbol: str | None = None) -> bool:
        """Return whether no exposure is held.

        Args:
            symbol: The instrument; omitted for a single-instrument strategy.

        Returns:
            Whether the held size is zero.

        Raises:
            UniverseError: If the instrument is not declared.
        """
        return self.quantity(symbol) == 0

    # -- sessions --------------------------------------------------------------

    @property
    def session(self) -> str:
        """Return the Module 008 session label at this bar.

        Returns:
            The label, or ``""`` when the strategy declared no session calendar.
            The label comes from :class:`~aqrp.sessions.engine.SessionEngine`;
            this module owns no calendar of its own.
        """
        return self._session

    @property
    def parameters(self) -> StrategyParameters:
        """Return the bound, validated parameterisation."""
        return self.spec.parameters

    # -- what may be asked for -------------------------------------------------

    def emit(self, intent: OrderIntent) -> None:
        """Queue an order intent for the runner to submit.

        Args:
            intent: The request. It is *queued*, not submitted: the runner
                resolves its sizing instruction through Module 015 and hands the
                result to Module 013, where the venue's terms, the risk controls
                and any portfolio limits all still apply.

        Raises:
            UniverseError: If the intent names an instrument outside the
                declared universe.
            WarmupError: If the replay has not reached the strategy's warm-up
                bar. Raised rather than declined: before warm-up a declared
                dependency is still ``nan``, so an intent taken from one is a
                rule bug, and the runner's gate means a rule can only reach this
                by emitting from a hook that fires early.
            IntentError: If the intent is attributed to a different strategy, is
                stamped with a different instant from the bar being decided, or
                repeats an identifier already emitted in this run.
        """
        self.spec.require(intent.instrument)
        if not self.is_warm:
            message = "an order intent was emitted before the strategy's warm-up bar"
            raise WarmupError(
                message,
                context={
                    "strategy_id": self.spec.strategy_id,
                    "index": self.index,
                    "warmup": self.spec.warmup,
                    "intent_id": intent.intent_id,
                },
            )
        if intent.strategy_id != self.spec.strategy_id:
            message = "an intent was emitted under a different strategy's identity"
            raise IntentError(
                message,
                context={"emitted_by": self.spec.strategy_id, "intent": intent.strategy_id},
            )
        if intent.timestamp != self.now:
            message = "an intent is stamped with a different instant from the bar being decided"
            raise IntentError(
                message,
                context={
                    "intent_id": intent.intent_id,
                    "intent_timestamp": intent.timestamp.isoformat(),
                    "bar_timestamp": self.now.isoformat(),
                },
            )
        if intent.intent_id in self._seen_ids:
            message = "an intent identifier was used twice in one run"
            raise IntentError(
                message,
                context={
                    "intent_id": intent.intent_id,
                    "hint": "pass a distinct sequence to OrderIntent.create for a second intent "
                    "on the same bar, side and purpose",
                },
            )
        self._seen_ids.add(intent.intent_id)
        self._emitted.append(intent)

    def signal(
        self,
        signal: Signal,
        symbol: str | None = None,
        *,
        reason: str = "",
        metadata: Mapping[str, str] | None = None,
        sequence: int = 0,
    ) -> StrategySignal:
        """Build a signal stamped with this bar, this rule and this instrument.

        Args:
            signal: The conclusion.
            symbol: The instrument; omitted for a single-instrument strategy.
            reason: One short phrase saying why.
            metadata: Free-form annotations.
            sequence: Distinguishes two conclusions about one instrument at one
                instant.

        Returns:
            The signal, which is also queued for the journal. Building one asks
            for nothing - a conclusion is not an order - but every conclusion
            drawn through this method is recorded, so a rule that signals five
            hundred times and emits four intents looks different in the record
            from one that never signalled.

        Raises:
            UniverseError: If the instrument is not declared.
            LookaheadError: If the replay has not started.
        """
        canonical = self.spec.require(symbol) if symbol is not None else self._only_symbol()
        drawn = StrategySignal.create(
            strategy_id=self.spec.strategy_id,
            strategy_version=self.spec.version,
            timestamp=self.now,
            instrument=canonical,
            signal=signal,
            reference_price=self.price(canonical),
            reason=reason,
            metadata=metadata,
            sequence=sequence,
        )
        self._signals.append(drawn)
        return drawn

    def warn(self, message: str) -> None:
        """Record a message on the run's result.

        Args:
            message: What the rule wants a reader of the result to know. The
                supported channel: a rule that printed would be unusable inside
                a study running thousands of backtests.
        """
        self._engine.warn(message)

    # -- runner-facing ---------------------------------------------------------

    def drain_intents(self) -> tuple[OrderIntent, ...]:
        """Take the queued intents, emptying the queue.

        Returns:
            The intents in emission order.
        """
        drained = tuple(self._emitted)
        self._emitted.clear()
        return drained

    def drain_signals(self) -> tuple[StrategySignal, ...]:
        """Take the conclusions drawn since the last drain, emptying the queue.

        Returns:
            The conclusions in the order they were drawn.
        """
        drained = tuple(self._signals)
        self._signals.clear()
        return drained

    def set_session(self, label: str) -> None:
        """Record the Module 008 session label for this bar.

        Args:
            label: The label, or ``""`` when the strategy is not session-aware.
        """
        self._session = label

    # -- internals -------------------------------------------------------------

    def _only_symbol(self) -> str:
        """Return the sole declared instrument.

        Returns:
            The symbol.

        Raises:
            UniverseError: If the strategy declared more than one, where "the"
                instrument is ambiguous and guessing would trade the wrong one.
        """
        if len(self.spec.universe) != 1:
            message = "this strategy declares several instruments; name one"
            raise UniverseError(
                message,
                context={
                    "strategy_id": self.spec.strategy_id,
                    "universe": list(self.spec.universe),
                },
            )
        return self.spec.universe[0]

    def _require_column(self, name: str, *, declared: frozenset[str], kind: str) -> None:
        """Refuse a column the strategy did not declare.

        Args:
            name: The column name.
            declared: The names the strategy declared.
            kind: ``indicator`` or ``feature``, for the message.

        Raises:
            StrategyDefinitionError: If the column is not declared.
        """
        if name not in declared:
            message = f"this strategy did not declare that {kind} column"
            raise StrategyDefinitionError(
                message,
                context={
                    "strategy_id": self.spec.strategy_id,
                    "column": name,
                    "declared": sorted(declared),
                },
            )

    def describe(self) -> dict[str, Any]:
        """Return where the context stands, for diagnostics.

        Returns:
            The replay position, the warm-up state and how many intents are
            queued. Never the market data: this is for a log line, and a log
            line carrying a price column is a log nobody reads.
        """
        return {
            "index": self.index,
            "bars_seen": self.bars_seen,
            "warmup": self.warmup,
            "is_warm": self.is_warm,
            "queued_intents": len(self._emitted),
            "session": self._session,
        }

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return (
            f"DecisionContext(strategy={self.spec.strategy_id!r}, index={self.index}, "
            f"universe={list(self.spec.universe)}, queued={len(self._emitted)})"
        )
