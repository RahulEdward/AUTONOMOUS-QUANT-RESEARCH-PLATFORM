"""The closed vocabularies a performance statistic is described with.

Thirteen enumerations, and every one of them exists because the alternative is a
free string in a report that a scheduler has to pattern-match on. A metric whose
unit is ``"pct"`` and whose status is ``"n/a"`` cannot be rendered, cannot be
compared and cannot be aggregated.

Three of them carry the decisions this package exists to make explicit.

:class:`MetricStatus` separates *the number does not exist* from *the number was
not asked for*. A Sharpe ratio over a flat equity curve is undefined - the
denominator is zero - while a win rate over a result with no trade records is not
applicable, because the input was never there. Both are reported as themselves
rather than as ``0.0``, which is the single most misleading value a performance
report can contain.

:class:`AnnualisationBasis` starts at :attr:`~AnnualisationBasis.UNDECLARED` and
stays there until a caller names a convention. There is no default of 252, 365 or
24/7 anywhere in this package: a Sharpe ratio computed on hourly bars and
annualised at 252 is off by a factor of five, and nothing in the number says so.

:class:`UndefinedPolicy` is the one place the platform decides what a zero
denominator produces. The default is a status, not an infinity - a profit factor
of ``inf`` sorts to the top of every table ever built from it, and the strategy
that produced it simply never lost.
"""

from __future__ import annotations

import enum

__all__ = [
    "AnnualisationBasis",
    "Compounding",
    "CostComponent",
    "EquityPolicy",
    "MetricCategory",
    "MetricInput",
    "MetricStatus",
    "MetricUnit",
    "NonFinitePolicy",
    "PeriodGrain",
    "RateQuote",
    "RiskFreeBasis",
    "TradeGroupBy",
    "TradeSide",
    "UndefinedPolicy",
]


class MetricCategory(enum.StrEnum):
    """What family a metric belongs to.

    A separate axis from the metric's identifier namespace. The identifier is
    stable and never renamed - a stored row, a report column and a caller's
    selection all name it - whereas the category is how a reader groups a report,
    and grouping is a presentation decision that may change without invalidating
    anything.
    """

    RETURN = "return"
    """What the equity curve did: cumulative, annualised, per-period."""

    RISK = "risk"
    """Dispersion and loss: volatility, downside deviation, tail measures."""

    DRAWDOWN = "drawdown"
    """The peak-to-trough path: depth, duration, recovery, Ulcer."""

    RISK_ADJUSTED = "risk_adjusted"
    """Return per unit of something: Sharpe, Sortino, Calmar, Omega."""

    TRADE = "trade"
    """Read from trade records and from nothing else."""

    DISTRIBUTION = "distribution"
    """Shape of a sample: moments, quantiles, extremes."""

    EXPOSURE = "exposure"
    """How much was held, for how long, and how concentrated."""

    COST = "cost"
    """What trading cost, as recorded rather than as re-modelled."""

    BENCHMARK = "benchmark"
    """Relative to a benchmark the caller supplied explicitly."""


class CostComponent(enum.StrEnum):
    """One line of recorded execution economics.

    A component is either *recorded by the source* or it is not, and this package
    never fills the gap. A backtest result carries commission, spread and
    slippage on every fill; market impact and venue fees exist in Module 014's
    :class:`~aqrp.execution.costing.CostBreakdown` and reach a result only when a
    caller supplies the re-costed stream. A cost report that showed zero impact
    because impact was never recorded would be indistinguishable from one over a
    strategy small enough not to move the market.
    """

    COMMISSION = "commission"
    """The broker's charge."""

    SPREAD = "spread"
    """The cost of crossing the bid-ask spread."""

    SLIPPAGE = "slippage"
    """Execution drift away from the tradeable price."""

    IMPACT = "impact"
    """What the order's own size did to the price."""

    FEES = "fees"
    """Every charge that is not the broker's - exchange, clearing, regulatory."""

    NOTIONAL = "notional"
    """Not a cost: the traded notional the cost ratios are expressed against."""


class MetricStatus(enum.StrEnum):
    """Whether a metric has a value, and if not, why not.

    The distinction between the two negative states is the whole reason this
    enumeration exists. Collapsing them - or worse, collapsing either into
    ``0.0`` - produces a report in which a strategy that never lost and a
    strategy nobody measured are the same row.
    """

    DEFINED = "defined"
    """The metric was computed and carries a value."""

    UNDEFINED = "undefined"
    """Every input was present and the mathematics has no answer: a zero
    denominator, a variance of zero, fewer observations than the estimator
    needs. The value is ``None`` and the reason says which."""

    NOT_APPLICABLE = "not_applicable"
    """An input the metric requires was not in the source at all: no trade
    records, no benchmark, no recorded impact cost. Not a failure - a result
    without trades is a perfectly ordinary result - and not a zero."""

    @property
    def has_value(self) -> bool:
        """Return whether a value accompanies the status.

        Returns:
            ``True`` only for :attr:`DEFINED`.
        """
        return self is MetricStatus.DEFINED


class MetricUnit(enum.StrEnum):
    """What a metric's number is measured in.

    Carried on every metric rather than implied by its name, because "return" is
    a fraction, "drawdown duration" is a count of observations and "net profit"
    is money, and a renderer that guessed would eventually print a currency
    amount as a percentage.
    """

    FRACTION = "fraction"
    """A dimensionless proportion where ``0.05`` means five per cent."""

    RATIO = "ratio"
    """A quotient of two like quantities; ``1.0`` is parity."""

    CURRENCY = "currency"
    """An amount in the result's quote currency."""

    COUNT = "count"
    """A whole number of things."""

    OBSERVATIONS = "observations"
    """A number of observations - bars, marks, points on the equity curve."""

    SECONDS = "seconds"
    """A duration in seconds."""

    DAYS = "days"
    """A duration in days."""

    YEARS = "years"
    """A duration in years, under the declared annualisation convention."""

    DIMENSIONLESS = "dimensionless"
    """A pure number that is neither a fraction nor a ratio - a moment, for
    instance, whose units are those of the sample raised to a power."""


class MetricInput(enum.StrEnum):
    """What a metric reads, declared so a caller can tell what it needs.

    A metric that declares :attr:`TRADES` and is asked to compute over a result
    with no trade records reports :attr:`MetricStatus.NOT_APPLICABLE` without
    running, which is both faster and more honest than a computation that
    produces zero from an empty array.
    """

    TIMESTAMPS = "timestamps"
    """The observation instants."""

    EQUITY = "equity"
    """The equity curve."""

    RETURNS = "returns"
    """The bar-to-bar return series derived from the equity curve."""

    TRADES = "trades"
    """Completed round-trip records."""

    COSTS = "costs"
    """Recorded execution economics."""

    EXPOSURE = "exposure"
    """The per-observation exposure column."""

    BENCHMARK = "benchmark"
    """A benchmark series the caller supplied."""

    ANNUALISATION = "annualisation"
    """A declared annualisation convention."""

    RISK_FREE = "risk_free"
    """A declared risk-free rate."""


class Compounding(enum.StrEnum):
    """How per-period returns are combined into a longer-horizon return."""

    GEOMETRIC = "geometric"
    """Returns multiply: the horizon return is ``prod(1 + r) - 1`` and the
    annualised return is the geometric mean raised to the period count. What an
    account actually experiences, and the default."""

    ARITHMETIC = "arithmetic"
    """Returns add: the horizon return is ``sum(r)`` and the annualised return is
    the mean times the periods per year. Never what an account experiences, and
    offered only because some risk decompositions are stated in these terms."""


class AnnualisationBasis(enum.StrEnum):
    """How a per-period statistic is scaled to a year.

    There is no default convention. A statistic annualised under the wrong basis
    is wrong by a factor nothing in the number reveals, so the basis begins
    :attr:`UNDECLARED` and every annualised metric reports
    :attr:`MetricStatus.UNDEFINED` until a caller names one.
    """

    UNDECLARED = "undeclared"
    """No convention was declared. Every annualised metric is undefined, and the
    reason says so. This is a deliberate refusal, not a gap."""

    PERIODS_PER_YEAR = "periods_per_year"
    """The caller stated how many observations make a year - 252, 365, 8760,
    whatever the sampling actually is. Scaling is by that count."""

    CALENDAR_TIME = "calendar_time"
    """The elapsed wall-clock span between the first and last observation is the
    horizon, and the observation count over that span implies the frequency. The
    caller still states how many days make a year, because 365 and 365.25 are
    both defensible and neither is universal."""


class RiskFreeBasis(enum.StrEnum):
    """Where the risk-free rate in an excess return comes from."""

    ZERO = "zero"
    """No risk-free rate. The excess return is the return, and the report says
    so - which is the point: a Sharpe ratio quoted without its rate is a Sharpe
    ratio nobody can reproduce."""

    CONSTANT = "constant"
    """One rate for the whole horizon, supplied by the caller."""

    SERIES = "series"
    """A rate per observation, supplied by the caller and aligned one-to-one with
    the return series."""


class RateQuote(enum.StrEnum):
    """The horizon a supplied rate is quoted over."""

    ANNUAL = "annual"
    """Quoted per year; de-annualised with the declared convention before use.
    Requires a declared annualisation basis, because de-annualising needs the
    same number annualising does."""

    PER_PERIOD = "per_period"
    """Already quoted per observation; used as supplied."""


class UndefinedPolicy(enum.StrEnum):
    """What a metric produces when its denominator is zero."""

    UNDEFINED = "undefined"
    """Report :attr:`MetricStatus.UNDEFINED` with the reason. The default, and
    the only setting under which a report can be sorted safely."""

    INFINITE = "infinite"
    """Report a signed infinity, or ``nan`` for ``0/0``. Available because some
    external formats require it, never chosen for the platform's own reports: an
    infinite profit factor sorts above every finite one, and the strategy that
    produced it merely never lost."""


class NonFinitePolicy(enum.StrEnum):
    """What happens when an observation is ``nan`` or infinite."""

    UNDEFINED = "undefined"
    """Every metric reading the affected series is undefined, and a warning names
    how many observations were bad. The default: a mean computed after silently
    dropping the interesting observations is a mean of the boring ones."""

    EXCLUDE = "exclude"
    """Drop the non-finite observations, record how many were dropped in a
    warning, and compute on the rest. Chronological order is preserved; nothing
    is interpolated and nothing is filled."""

    RAISE = "raise"
    """Refuse to compute at all."""


class EquityPolicy(enum.StrEnum):
    """What happens when equity reaches zero or goes negative."""

    TRUNCATE = "truncate"
    """The return series ends at the last observation with positive equity, and a
    warning records where and why. The default, because an account that reached
    zero has no return afterwards - not a zero return, no return."""

    UNDEFINED = "undefined"
    """Every return-derived metric is undefined. For a caller who would rather
    have nothing than have a statistic over a prefix of the run."""


class PeriodGrain(enum.StrEnum):
    """A calendar bucket a time breakdown groups observations into.

    Every grain except :attr:`SESSION` is derived from the UTC instant alone, so
    the bucketing is a pure function of the timestamps and reproduces exactly.
    """

    HOUR = "hour"
    """The UTC hour."""

    DAY = "day"
    """The UTC calendar day."""

    WEEK = "week"
    """The ISO week, Monday to Sunday."""

    MONTH = "month"
    """The UTC calendar month."""

    QUARTER = "quarter"
    """The UTC calendar quarter."""

    YEAR = "year"
    """The UTC calendar year."""

    SESSION = "session"
    """A trading session, identified by labels the caller supplied with the
    observations. Not derived here: a session boundary is a property of a venue's
    calendar, which this package does not own and will not invent."""


class TradeGroupBy(enum.StrEnum):
    """A trade attribute a caller may group statistics by.

    A closed set of *recorded attributes* rather than an arbitrary callable, so
    that a grouping is a value that fingerprints, serialises and reproduces. The
    groups are emitted in sorted key order and are never ranked.
    """

    SYMBOL = "symbol"
    """The instrument traded."""

    SIDE = "side"
    """Long or short."""

    STRATEGY = "strategy"
    """The strategy identifier recorded on the trade."""

    EXIT_REASON = "exit_reason"
    """Why the position closed."""

    TAG = "tag"
    """Each free-form label on the trade; a trade with three tags appears in
    three groups."""


class TradeSide(enum.StrEnum):
    """Which side of the book a trade breakdown covers."""

    ALL = "all"
    """Every trade."""

    LONG = "long"
    """Trades whose position was long."""

    SHORT = "short"
    """Trades whose position was short."""
