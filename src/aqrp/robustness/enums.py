"""The closed vocabularies a robustness scenario is described with.

Every one of these is a :class:`enum.StrEnum`, which means a scenario record
serialises to strings a scheduler can branch on and a stored report can be queried
by, without a mapping table anybody has to keep in step.

Five axes are kept apart, because collapsing any two of them would lose a
distinction this module exists to preserve.

**What was perturbed** - :class:`PerturbationKind`. The mechanical operation: a
window was taken, a cost was scaled, a set of trades was withheld.

**Which question it answers** - :class:`CheckFamily`. Fifteen families, one per
robustness dimension. A cost multiplier and a spread multiplier are different
*kinds* and both belong to the cost-sensitivity *family*; a date-window subset and
a train/validation/test segment are the same kind and answer different questions.

**How the derived view was produced** - :class:`ExecutionPath`. Whether the
scenario is a slice of the source's own curve, a re-costing through Module 014, a
path reconstructed from trade records, or a completed result the caller supplied.
A reader who cannot tell those apart cannot tell how much of the number is
measurement and how much is reconstruction.

**Where the scenario came from** - :class:`Provenance`. Predefined, specified by a
caller, or chosen after somebody looked at the performance. The third is not
forbidden and is not silently permitted either: it is recorded, and a report that
carries it says plainly that the scenario is not independent evidence.

**What happened** - :class:`ScenarioStatus`. Evaluated, or refused for a stated
reason. A scenario that could not run has confirmed nothing, and "could not run"
must never read as "passed".

There is no enumeration here that ranks anything. There is no ``BETTER``, no
``WORSE`` and no ``BEST``: a direction of travel is reported as a signed number
next to the metric that produced it, and a type that supported sorting would be a
type this module's boundary forbids.
"""

from __future__ import annotations

import enum

__all__ = [
    "CheckFamily",
    "DegradationForm",
    "ExecutionPath",
    "MaskPolicy",
    "PerturbationKind",
    "Provenance",
    "ScenarioStatus",
    "ThresholdOperator",
    "TradeReconstruction",
    "TradeSelection",
]


class CheckFamily(enum.StrEnum):
    """Which robustness question a check asks.

    One member per robustness dimension the module implements. A family groups
    scenarios that are answering the same question by different means, which is
    what a fragility summary counts over and what ``aqrp robustness list``
    organises its output by.
    """

    SAMPLE_STABILITY = "sample_stability"
    """Does the result hold on the sub-samples the caller named?"""

    TEMPORAL_STABILITY = "temporal_stability"
    """Does it hold across the chronological segments the caller declared?"""

    COST_SENSITIVITY = "cost_sensitivity"
    """Does it survive the execution costs the caller specified?"""

    SLIPPAGE_SENSITIVITY = "slippage_sensitivity"
    """Does it survive the slippage multipliers the caller specified?"""

    SPREAD_SENSITIVITY = "spread_sensitivity"
    """Does it survive the spread multipliers the caller specified?"""

    COMMISSION_SENSITIVITY = "commission_sensitivity"
    """Does it survive the commission and fee multipliers the caller specified?"""

    TRADE_ORDER_SENSITIVITY = "trade_order_sensitivity"
    """Does an order-independent statistic stay put under a stated reordering?"""

    TRADE_INFLUENCE = "trade_influence"
    """How much of the result rests on the trades the caller named?"""

    REGIME_STABILITY = "regime_stability"
    """What did the result do inside each regime the caller labelled?"""

    PARAMETER_SENSITIVITY = "parameter_sensitivity"
    """What did the explicitly supplied parameter configurations produce?"""

    DATA_QUALITY_SENSITIVITY = "data_quality_sensitivity"
    """Does it survive excluding the observations a validation report flagged?"""

    MISSING_DATA_SENSITIVITY = "missing_data_sensitivity"
    """Does it survive the missing-data treatment the caller declared?"""

    DATE_WINDOW_SENSITIVITY = "date_window_sensitivity"
    """Does it survive moving the start or the end date as the caller specified?"""

    INSTRUMENT_SENSITIVITY = "instrument_sensitivity"
    """What did each instrument the caller named contribute?"""

    SIDE_STABILITY = "side_stability"
    """What did the long book and the short book do, taken apart?"""


class PerturbationKind(enum.StrEnum):
    """The mechanical operation a perturbation performs on the baseline view.

    Deliberately mechanical rather than interpretive: the *question* is
    :class:`CheckFamily`, and one kind serves several families. A date window and
    a train segment are both ``DATE_WINDOW``; they differ in what the caller is
    asking, not in what the engine does.
    """

    IDENTITY = "identity"
    """Nothing is changed. The baseline's own view, kept as a named scenario."""

    DATE_WINDOW = "date_window"
    """Keep the observations inside an explicit half-open instant range."""

    INDEX_WINDOW = "index_window"
    """Keep the observations inside an explicit half-open index range."""

    ROLLING_WINDOW = "rolling_window"
    """Keep one window of an explicitly sized, explicitly stepped rolling series."""

    LABEL_SUBSET = "label_subset"
    """Keep the observations carrying one of an explicit set of labels."""

    EXCLUDE_OBSERVATIONS = "exclude_observations"
    """Drop explicitly named observations, by index or by instant."""

    TRADE_SUBSET = "trade_subset"
    """Keep an explicitly selected subset of the completed trades."""

    TRADE_REORDER = "trade_reorder"
    """Re-sequence the completed trades under an explicitly named ordering."""

    COST_MULTIPLIER = "cost_multiplier"
    """Scale explicitly named recorded cost components by explicit factors."""

    COST_MODEL = "cost_model"
    """Re-cost the recorded order stream under a caller-supplied cost model."""

    SUPPLIED_RESULT = "supplied_result"
    """Measure a completed result the caller supplied and labelled."""


class ExecutionPath(enum.StrEnum):
    """How a scenario's derived view was produced.

    On every scenario record, because the four paths carry different amounts of
    reconstruction and a reader who cannot tell them apart cannot tell how much of
    a number was measured and how much was rebuilt.
    """

    BASELINE = "baseline"
    """The source's own observations, unaltered."""

    OBSERVATION_VIEW = "observation_view"
    """A subset of the source's own equity curve. Nothing is reconstructed."""

    TRADE_PATH = "trade_path"
    """A curve rebuilt from trade records; the intra-trade path is not in it."""

    RECOSTED = "recosted"
    """Module 014 re-priced the recorded order stream; the decisions are fixed."""

    COST_ADJUSTED = "cost_adjusted"
    """Recorded costs were scaled; the incremental charge moves the curve."""

    SUPPLIED = "supplied"
    """A completed result the caller produced and handed in, labelled."""


class Provenance(enum.StrEnum):
    """Where a scenario's configuration came from.

    The single most important field on a scenario record and the reason the module
    has one. A robustness test chosen after somebody looked at the performance is
    not independent evidence about that performance, and the only way a report can
    say so is if the caller was asked and the answer was written down.
    """

    PREDEFINED = "predefined"
    """Declared by the platform, before any result was seen."""

    USER_SPECIFIED = "user_specified"
    """Named by the caller, who asserts it was chosen without seeing the result."""

    DATA_DEPENDENT = "data_dependent"
    """Chosen after inspecting performance. Recorded; never counted as evidence."""

    UNDECLARED = "undeclared"
    """The caller did not say. Treated as unknown, never as ``PREDEFINED``."""


class ScenarioStatus(enum.StrEnum):
    """What became of one scenario.

    ``SKIPPED`` and ``UNDEFINED`` are separate for the reason Module 019 separates
    ``NOT_APPLICABLE`` from ``UNDEFINED``: an input the perturbation needed was
    never there, and the mathematics had no answer, are different facts and a
    reader has to be able to act on the difference.
    """

    EVALUATED = "evaluated"
    """The perturbation applied and the metrics were measured."""

    SKIPPED = "skipped"
    """An input the perturbation declares was not in the baseline."""

    UNDEFINED = "undefined"
    """It applied, and left too little to measure - an empty view, no trades."""

    FAILED = "failed"
    """The perturbation raised. The reason is recorded; the run continued."""


class DegradationForm(enum.StrEnum):
    """How a scenario's value is compared with its reference value.

    Three forms rather than one, because no single form is meaningful for every
    metric. A percentage change is nonsense across a sign change; a ratio is
    nonsense through zero; an absolute change of ``0.4`` means something different
    for a Sharpe ratio and for a maximum drawdown.
    """

    ABSOLUTE = "absolute"
    """``scenario - reference``. Always defined when both values are."""

    PERCENTAGE = "percentage"
    """``(scenario - reference) / |reference|``. Undefined at a zero reference."""

    RATIO = "ratio"
    """``scenario / reference``. Undefined at a zero reference or across a sign."""


class ThresholdOperator(enum.StrEnum):
    """The comparison an explicit threshold rule performs.

    A rule is ``metric OPERATOR bound``, evaluated per scenario, and a rule that
    cannot be evaluated is recorded as such rather than passed.
    """

    AT_LEAST = "at_least"
    """The observed value must be greater than or equal to the bound."""

    AT_MOST = "at_most"
    """The observed value must be less than or equal to the bound."""

    GREATER_THAN = "greater_than"
    """Strictly greater."""

    LESS_THAN = "less_than"
    """Strictly less."""


class MaskPolicy(enum.StrEnum):
    """What happens to the return that spans a gap in a masked view.

    A masked selection - a regime, a session, a set of excluded rows - generally
    leaves several disconnected blocks of observations. The return between the
    last observation of one block and the first of the next is a move that
    happened *outside* the selection, and there is no treatment of it that is
    right for every question. So there are two, both explicit, both recorded, and
    neither of them silent.

    There is deliberately no forward-fill and no interpolation. Both invent
    observations, and an invented observation in a robustness test is a number
    that survives the test because it was manufactured to.
    """

    DROP_SPANNING = "drop_spanning"
    """Keep the selected observations; the gap-crossing return contributes zero.

    The derived curve's returns are exactly the source's returns *inside* the
    selection. Calendar time is not compressed - the retained instants keep their
    own timestamps, so a gap remains a gap for anything that reads elapsed time,
    and the view carries a warning saying so.
    """

    HOLD_FLAT = "hold_flat"
    """Keep every observation; equity is held flat outside the selection.

    The same non-zero returns as :attr:`DROP_SPANNING`, on the full timeline, with
    the excluded intervals contributing zero returns that still count towards
    every sample size. The right choice when the timeline itself matters - a
    drawdown duration, a calendar breakdown - and the wrong one for a mean.
    """


class TradeSelection(enum.StrEnum):
    """Which trades an explicitly configured influence scenario withholds.

    Every member names a *rule*, and every rule needs a number the caller supplies.
    Nothing here searches for the number, and nothing chooses the rule from the
    outcome: "remove the top 5 winners" is a stress test somebody specified, and
    the module records which of the two it was told this is.
    """

    TOP_WINNERS = "top_winners"
    """Withhold the ``count`` most profitable trades by net P&L."""

    TOP_LOSERS = "top_losers"
    """Withhold the ``count`` least profitable trades by net P&L."""

    NAMED_TRADES = "named_trades"
    """Withhold exactly the trade identifiers the caller listed."""

    LEAVE_ONE_OUT = "leave_one_out"
    """Withhold exactly one trade, named by identifier."""

    PERIOD = "period"
    """Withhold every trade closing inside an explicit instant range."""

    SIDE = "side"
    """Keep only the trades on one side of the book."""

    SYMBOL = "symbol"
    """Keep only the trades in an explicitly named set of instruments."""


class TradeReconstruction(enum.StrEnum):
    """How a curve is rebuilt when a scenario changes which trades are counted.

    Withholding a trade invalidates the recorded equity curve: the curve is what
    happened, and what happened included the trade. Some path has to be
    constructed, and this says which - on the scenario record, in the warnings, and
    in the identity.
    """

    NET_PNL_PATH = "net_pnl_path"
    """Cumulative net P&L of the retained trades, at their exit instants.

    Starts at the source's initial equity. The intra-trade path, the unrealised
    excursion and every equity movement not attributable to a completed trade are
    absent from it, and every scenario built this way says so in a warning.
    """
