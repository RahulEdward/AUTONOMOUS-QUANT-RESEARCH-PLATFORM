"""Closed vocabularies of the trading and research domain.

Every enum here is a *closed* set: adding a member is a domain decision that
ripples into execution, accounting, validation and reporting, so it is made
deliberately rather than by passing a new string. All are :class:`enum.StrEnum`
so they serialise to readable values in configuration, JSON records and reports
without a conversion step, and so a YAML file can say ``side: buy`` rather than
``side: Side.BUY``.

The vocabulary is split into four groups:

===============  ============================================================
Market           What is traded and when: asset class, session, regime, trend.
Execution        How intent becomes a fill: side, order type, status, exit.
Research         How a study is expressed and judged: signal, strategy,
                 validation, optimisation, experiment, risk.
Presentation     How results leave the platform: report and chart kinds.
===============  ============================================================
"""

from __future__ import annotations

import enum

__all__ = [
    "AssetClass",
    "ChartType",
    "ExitReason",
    "ExperimentStatus",
    "MarketRegime",
    "OptimizationMethod",
    "OrderSide",
    "OrderStatus",
    "OrderType",
    "PositionStatus",
    "PriceField",
    "ReportFormat",
    "RiskLevel",
    "SessionType",
    "Side",
    "SignalType",
    "StrategyType",
    "TimeInForce",
    "TrendDirection",
    "ValidationStatus",
]


# ==============================================================================
# Market
# ==============================================================================
class AssetClass(enum.StrEnum):
    """The instrument family, which determines contract and settlement rules.

    The distinction matters well beyond labelling: it selects the position
    sizing formula, the financing model and the calendar. A spot FX pair
    accrues swap overnight; a futures contract expires and rolls; an equity
    pays dividends.
    """

    FX = "fx"
    """Spot foreign exchange."""

    EQUITY = "equity"
    """Single-name cash equity."""

    INDEX = "index"
    """Index, traded via a derivative or CFD."""

    FUTURE = "future"
    """Exchange-traded futures contract with an expiry."""

    OPTION = "option"
    """Exchange-traded option."""

    COMMODITY = "commodity"
    """Physical commodity exposure."""

    CRYPTO = "crypto"
    """Digital asset traded on a 24/7 venue."""

    RATE = "rate"
    """Interest-rate instrument."""

    @property
    def has_expiry(self) -> bool:
        """Return whether instruments of this class expire and must be rolled.

        Continuous series for expiring instruments are stitched from
        consecutive contracts, and the stitching method changes the returns -
        so code that builds a series must know which classes need it.
        """
        return self in {AssetClass.FUTURE, AssetClass.OPTION}

    @property
    def trades_continuously(self) -> bool:
        """Return whether the venue has no daily session boundary.

        A 24/7 market has no overnight gap, so gap-detection and session-based
        features must not be applied to it.
        """
        return self is AssetClass.CRYPTO


class SessionType(enum.StrEnum):
    """A named part of a venue's trading day.

    Sessions are not cosmetic: liquidity, spread and volatility differ enough
    between them that a rule profitable in one is frequently unprofitable in
    another, and a study that ignores the distinction averages them together.
    """

    PRE_MARKET = "pre_market"
    """Before the primary session opens; thin and wide."""

    REGULAR = "regular"
    """The venue's primary continuous session."""

    POST_MARKET = "post_market"
    """After the primary session closes."""

    OVERNIGHT = "overnight"
    """The electronic session spanning the close-to-open gap."""

    AUCTION = "auction"
    """Opening or closing auction; price forms discretely, not continuously."""

    CLOSED = "closed"
    """The venue is not trading."""

    @property
    def is_tradable(self) -> bool:
        """Return whether orders can be worked in this session."""
        return self is not SessionType.CLOSED

    @property
    def is_liquid(self) -> bool:
        """Return whether this session is normally deep enough to trade size.

        Used by execution models to widen assumed spread outside the primary
        session rather than applying one average cost to the whole day.
        """
        return self is SessionType.REGULAR


class MarketRegime(enum.StrEnum):
    """The prevailing behaviour of a market over a window.

    Regime is the single most common reason a strategy that validated well
    stops working: the rule did not break, the market changed. Tagging results
    by regime is what makes that visible instead of mysterious.
    """

    TRENDING = "trending"
    """Directional, with persistent autocorrelation of returns."""

    RANGING = "ranging"
    """Mean-reverting inside a band."""

    VOLATILE = "volatile"
    """High realised volatility without a persistent direction."""

    QUIET = "quiet"
    """Low realised volatility; many rules do not trigger at all."""

    CRISIS = "crisis"
    """Correlations converge and liquidity withdraws. Cost models built in
    normal conditions understate execution cost badly here."""

    UNKNOWN = "unknown"
    """Not yet classified. The honest default - never assume `TRENDING`."""


class TrendDirection(enum.StrEnum):
    """Direction of the prevailing move."""

    UP = "up"
    DOWN = "down"
    SIDEWAYS = "sideways"
    UNDEFINED = "undefined"
    """Insufficient data to judge - typically inside an indicator's warm-up."""

    @property
    def sign(self) -> int:
        """Return ``+1`` up, ``-1`` down, ``0`` otherwise.

        Lets direction arithmetic be written once rather than branching at
        every call site, which is where sign errors enter.
        """
        if self is TrendDirection.UP:
            return 1
        if self is TrendDirection.DOWN:
            return -1
        return 0


# ==============================================================================
# Execution
# ==============================================================================
class Side(enum.StrEnum):
    """Direction of an order or a position."""

    BUY = "buy"
    """Long: profits when the price rises."""

    SELL = "sell"
    """Short: profits when the price falls."""

    @property
    def sign(self) -> int:
        """Return ``+1`` for a buy and ``-1`` for a sell.

        Position arithmetic is written once in terms of this sign rather than
        branching on the side at every call site, which is where sign errors
        creep into P&L calculations.
        """
        return 1 if self is Side.BUY else -1

    @property
    def opposite(self) -> Side:
        """Return the side that closes a position of this side."""
        return Side.SELL if self is Side.BUY else Side.BUY


#: The requested spelling of :class:`Side`. Provided because "order side" is the
#: term most vendor APIs use; it is the same object, not a parallel type, so no
#: conversion is ever needed between them.
OrderSide = Side


class OrderType(enum.StrEnum):
    """How an order is to be executed."""

    MARKET = "market"
    """Execute immediately at the prevailing price; fill certain, price is not."""

    LIMIT = "limit"
    """Execute at the limit price or better; price certain, fill is not."""

    STOP = "stop"
    """Become a market order once the stop price trades."""

    STOP_LIMIT = "stop_limit"
    """Become a limit order once the stop price trades."""

    @property
    def requires_limit_price(self) -> bool:
        """Return whether a limit price must be supplied."""
        return self in {OrderType.LIMIT, OrderType.STOP_LIMIT}

    @property
    def requires_stop_price(self) -> bool:
        """Return whether a stop price must be supplied."""
        return self in {OrderType.STOP, OrderType.STOP_LIMIT}


class TimeInForce(enum.StrEnum):
    """How long an unfilled order remains live."""

    GTC = "gtc"
    """Good till cancelled."""

    DAY = "day"
    """Expires at the end of the trading session."""

    IOC = "ioc"
    """Immediate or cancel: fill what is available now, cancel the rest."""

    FOK = "fok"
    """Fill or kill: fill entirely and immediately, or cancel."""


class OrderStatus(enum.StrEnum):
    """Where an order is in its lifecycle."""

    PENDING = "pending"
    """Created but not yet acknowledged by the venue."""

    ACCEPTED = "accepted"
    """Live and working."""

    PARTIALLY_FILLED = "partially_filled"
    """Some quantity has traded; the remainder is still working."""

    FILLED = "filled"
    """Fully executed."""

    CANCELLED = "cancelled"
    """Withdrawn before completion."""

    REJECTED = "rejected"
    """Refused by the venue or by a risk check."""

    EXPIRED = "expired"
    """Time in force elapsed."""

    @property
    def is_terminal(self) -> bool:
        """Return whether no further transition is possible.

        A terminal order can be archived; a non-terminal one still consumes
        margin and must survive a restart.
        """
        return self in {
            OrderStatus.FILLED,
            OrderStatus.CANCELLED,
            OrderStatus.REJECTED,
            OrderStatus.EXPIRED,
        }

    @property
    def is_working(self) -> bool:
        """Return whether the order can still trade."""
        return self in {OrderStatus.ACCEPTED, OrderStatus.PARTIALLY_FILLED}


class PositionStatus(enum.StrEnum):
    """Whether a position is still exposed to the market."""

    OPEN = "open"
    CLOSED = "closed"
    REDUCED = "reduced"
    """Partially closed; some exposure remains."""


class ExitReason(enum.StrEnum):
    """Why a position was closed.

    Recorded on every trade because the mix of exit reasons is diagnostic in a
    way aggregate performance is not: a strategy whose winners come from
    take-profit and whose losers come from margin calls is a different animal
    from one whose exits are all signal-driven, even at identical returns.
    """

    SIGNAL = "signal"
    """The strategy's own exit rule fired."""

    TAKE_PROFIT = "take_profit"
    """A profit target was reached."""

    STOP_LOSS = "stop_loss"
    """A protective stop was hit."""

    TRAILING_STOP = "trailing_stop"
    """A trailing stop was hit."""

    TIME_STOP = "time_stop"
    """A maximum holding period elapsed."""

    SESSION_END = "session_end"
    """Closed at the session boundary by policy."""

    RISK_LIMIT = "risk_limit"
    """A portfolio risk limit forced the exit."""

    MARGIN_CALL = "margin_call"
    """The venue liquidated the position."""

    EXPIRY = "expiry"
    """The contract expired."""

    BACKTEST_END = "backtest_end"
    """The simulation ended while the position was open. These trades are
    marked so that statistics can exclude or flag them; treating a forced
    end-of-sample exit as a real one biases the result."""

    @property
    def is_strategy_driven(self) -> bool:
        """Return whether the strategy chose the exit."""
        return self in {
            ExitReason.SIGNAL,
            ExitReason.TAKE_PROFIT,
            ExitReason.STOP_LOSS,
            ExitReason.TRAILING_STOP,
            ExitReason.TIME_STOP,
        }


# ==============================================================================
# Research
# ==============================================================================
class SignalType(enum.StrEnum):
    """What a signal instructs.

    Entry and exit are separate members rather than a direction plus a flag,
    because the validation layer applies different rules to each: an entry rule
    must be executable in real time, while an exit rule may legitimately
    reference a level established at entry.
    """

    ENTRY_LONG = "entry_long"
    ENTRY_SHORT = "entry_short"
    EXIT_LONG = "exit_long"
    EXIT_SHORT = "exit_short"
    SCALE_IN = "scale_in"
    """Add to an existing position."""

    SCALE_OUT = "scale_out"
    """Reduce an existing position without closing it."""

    REVERSE = "reverse"
    """Close and open the opposite side in one action."""

    FLAT = "flat"
    """Close everything and stand aside."""

    @property
    def is_entry(self) -> bool:
        """Return whether this signal opens or increases exposure."""
        return self in {SignalType.ENTRY_LONG, SignalType.ENTRY_SHORT, SignalType.SCALE_IN}

    @property
    def is_exit(self) -> bool:
        """Return whether this signal closes or reduces exposure."""
        return self in {
            SignalType.EXIT_LONG,
            SignalType.EXIT_SHORT,
            SignalType.SCALE_OUT,
            SignalType.FLAT,
        }

    @property
    def side(self) -> Side | None:
        """Return the side this signal implies, when it implies one.

        Returns:
            The order side, or ``None`` for signals whose side depends on the
            current position (``REVERSE``, ``FLAT``, ``SCALE_OUT``).
        """
        mapping = {
            SignalType.ENTRY_LONG: Side.BUY,
            SignalType.ENTRY_SHORT: Side.SELL,
            SignalType.EXIT_LONG: Side.SELL,
            SignalType.EXIT_SHORT: Side.BUY,
        }
        return mapping.get(self)


class StrategyType(enum.StrEnum):
    """The family a strategy belongs to.

    Family membership drives which validation gates apply and which regimes a
    result should be checked against: a mean-reversion rule that only validated
    in a quiet regime has not been validated.
    """

    TREND_FOLLOWING = "trend_following"
    MEAN_REVERSION = "mean_reversion"
    BREAKOUT = "breakout"
    MOMENTUM = "momentum"
    CARRY = "carry"
    STATISTICAL_ARBITRAGE = "statistical_arbitrage"
    MARKET_MAKING = "market_making"
    MACHINE_LEARNING = "machine_learning"
    """Rules learned from data rather than specified. Subject to the strictest
    overfitting controls, because the search space is effectively unbounded."""

    HYBRID = "hybrid"
    """Combines families; must satisfy the gates of each it draws on."""


class OptimizationMethod(enum.StrEnum):
    """How a parameter space is searched.

    The method is recorded with every result because it determines the
    effective number of trials, which is the input to the multiple-testing
    correction that decides whether the winner means anything.
    """

    GRID = "grid"
    """Exhaustive. Trial count is known exactly in advance."""

    RANDOM = "random"
    """Uniform sampling. Better than grid in high dimensions."""

    BAYESIAN = "bayesian"
    """Model-guided. Fewer evaluations, but the effective trial count is larger
    than the evaluation count because the surrogate reuses information."""

    EVOLUTIONARY = "evolutionary"
    """Population-based mutation and crossover."""

    PARTICLE_SWARM = "particle_swarm"
    SIMULATED_ANNEALING = "simulated_annealing"
    HYPERBAND = "hyperband"
    """Successive halving under a fixed compute budget."""

    MANUAL = "manual"
    """Parameters chosen by a person. Still recorded - an unrecorded manual
    search is the least accountable kind."""


class ValidationStatus(enum.StrEnum):
    """The verdict of a validation gate."""

    PASSED = "passed"
    """Survived the gate."""

    FAILED = "failed"
    """Rejected. The default posture of the validation layer."""

    WARNING = "warning"
    """Passed with a caveat that a reader must see."""

    INCONCLUSIVE = "inconclusive"
    """The gate could not decide - usually too little data. Distinct from
    ``PASSED``, because "we could not reject it" is not "it works"."""

    NOT_RUN = "not_run"
    """The gate was not executed. Never treated as a pass."""

    @property
    def is_acceptable(self) -> bool:
        """Return whether a result may proceed past this gate."""
        return self in {ValidationStatus.PASSED, ValidationStatus.WARNING}


class ExperimentStatus(enum.StrEnum):
    """Where an experiment or one of its runs stands."""

    CREATED = "created"
    """Recorded but not started."""

    QUEUED = "queued"
    """Waiting for compute."""

    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    ABANDONED = "abandoned"
    """Deliberately stopped and not to be resumed - recorded rather than
    deleted, because an abandoned line of enquiry is itself a finding."""

    @property
    def is_terminal(self) -> bool:
        """Return whether the experiment will not progress further."""
        return self in {
            ExperimentStatus.COMPLETED,
            ExperimentStatus.FAILED,
            ExperimentStatus.CANCELLED,
            ExperimentStatus.ABANDONED,
        }

    @property
    def is_successful(self) -> bool:
        """Return whether the experiment produced a usable result."""
        return self is ExperimentStatus.COMPLETED


class RiskLevel(enum.StrEnum):
    """Graded risk assessment, used by limits and by report emphasis."""

    MINIMAL = "minimal"
    LOW = "low"
    MODERATE = "moderate"
    HIGH = "high"
    SEVERE = "severe"
    """Breaches a hard limit. Trading is halted rather than sized down."""

    @property
    def rank(self) -> int:
        """Return an ordinal for comparison, ``0`` minimal to ``4`` severe.

        Provided because :class:`enum.StrEnum` orders lexically, which would
        put ``high`` below ``low``.
        """
        return _RISK_ORDER[self]

    @property
    def blocks_trading(self) -> bool:
        """Return whether this level halts trading outright."""
        return self is RiskLevel.SEVERE


_RISK_ORDER: dict[RiskLevel, int] = {
    RiskLevel.MINIMAL: 0,
    RiskLevel.LOW: 1,
    RiskLevel.MODERATE: 2,
    RiskLevel.HIGH: 3,
    RiskLevel.SEVERE: 4,
}


class PriceField(enum.StrEnum):
    """Which price of a bar a calculation reads.

    Indicators and signals must state this explicitly. A rule that evaluates on
    the high of the current bar is not tradable in real time; making the field
    part of the specification is what allows the validation layer to detect
    that automatically instead of leaving it to review.
    """

    OPEN = "open"
    HIGH = "high"
    LOW = "low"
    CLOSE = "close"
    TYPICAL = "typical"
    """``(high + low + close) / 3`` - the standard volume-weighted proxy."""

    MEDIAN = "median"
    """``(high + low) / 2``."""

    WEIGHTED = "weighted"
    """``(high + low + 2 * close) / 4``."""

    @property
    def is_known_only_at_close(self) -> bool:
        """Return whether the value is unavailable until the bar completes.

        Every field except the open is unknown while the bar is forming, so a
        rule reading one and acting within the same bar is not executable. This
        is the property the validation layer checks.
        """
        return self is not PriceField.OPEN


# ==============================================================================
# Presentation
# ==============================================================================
class ReportFormat(enum.StrEnum):
    """The rendering a report artefact was produced in."""

    MARKDOWN = "markdown"
    HTML = "html"
    PDF = "pdf"
    JSON = "json"
    """Machine-readable; the form another system consumes."""


class ChartType(enum.StrEnum):
    """The kind of chart an artefact holds."""

    EQUITY_CURVE = "equity_curve"
    DRAWDOWN = "drawdown"
    RETURN_DISTRIBUTION = "return_distribution"
    PRICE = "price"
    HEATMAP = "heatmap"
    """Two-parameter performance surface; the standard overfitting tell is a
    lone bright cell surrounded by dark ones."""

    SCATTER = "scatter"
    BAR = "bar"
    LINE = "line"
    WALK_FORWARD = "walk_forward"
    """In-sample and out-of-sample windows on one timeline."""
