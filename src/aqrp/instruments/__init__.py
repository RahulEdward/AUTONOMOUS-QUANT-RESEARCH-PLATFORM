"""Module 010 - Contract roll and corporate actions engine.

An instrument's identity **over time**: which contracts a continuous futures
series is stitched from, what a split does to a price history, and what a series
is called after the company changes its name.

This is the package that decides what "the price of ES in March 2019" means. It
has no single right answer, and that is the point: a front-month series and a
back-month series disagree; a volume roll and a five-day roll disagree; a
back-adjusted series and a ratio-adjusted series disagree materially over a
multi-year window. So every answer here states which question it answered::

    from aqrp.instruments import PreparationSpec, RollRule, RollTrigger, prepare_continuous

    result = prepare_continuous(
        quotes,
        PreparationSpec(
            "ES",
            roll=RollRule(
                trigger=RollTrigger.OPEN_INTEREST,
                confirmation_days=3,
            ),
        ),
    )
    result.chunk  # the bars a study reads
    result.continuous.symbols()  # which contract each one came from
    result.unadjusted()  # what was actually printed
    result.report.lines()  # every correction, and everything skipped
    result.validation.summary()  # and the proof it round-trips
    result.spec.fingerprint()  # the identity of this dataset

Four properties hold everywhere in the package.

**Adjustment is invertible.** Every correction is
``adjusted = raw · ratio + offset`` with a strictly positive ratio, so
``unadjusted()`` recovers the traded prices exactly. A series that cannot be
reconciled against a broker statement is a series nobody will act on.

**Adjustment is idempotent by refusal, not by luck.**
:class:`~aqrp.instruments.adjustment.AdjustedSeries` carries the fingerprint of
everything applied to it and raises rather than applying it twice. A split
applied twice halves the history again and produces a chart that looks entirely
ordinary.

**What was skipped is as visible as what was done.** An action the engine cannot
correct - a dividend with no prior bar, a rights issue with no subscription
price - is recorded as a
:class:`~aqrp.instruments.audit.SkippedAction`, and
:attr:`~aqrp.instruments.pipeline.PreparationResult.is_usable` is false while
any remain. A pipeline that silently corrected nine dividends out of ten
produces a series with one uncorrected step and a report that says nine.

**A roll is a record, not a computation performed on the way past.** The roll
calendar, its trigger, its margin to the delivery notice and the gap it closed
are stored on the series, so a study is reproducible from what was written down.

Boundary
    Layer: **application**. Depends on the kernel, utilities, the domain,
    configuration, observability and :mod:`aqrp.sessions` - the last for the
    trading calendars that expiration and roll arithmetic are expressed against.
    It consumes and produces :class:`~aqrp.domain.chunks.BarChunk` values and
    knows nothing about where they came from. The *store* those series live in
    is Module 034's subject, split out by
    `ADR-0013 <../../../docs/adr/0013-split-the-instrument-lifecycle-module.md>`_.

Submodules:
    actions: The twelve corporate-action kinds, and schedules of them.
    adjustment: The one arithmetic every correction reduces to.
    audit: What was done to a series, and what was not.
    continuous: Stitching contracts into one series with per-bar provenance.
    contracts: Futures contract identity and the expiration calendar.
    equities: Turning corporate actions into adjustment factors.
    identity: Ticker changes, mergers, delistings - identity over time.
    pipeline: The reproducible preparation, and its recorded spec.
    rolls: When a continuous series stops using one contract.
    validation: Checking an adjusted series against the one that produced it.
"""

from __future__ import annotations

from aqrp.instruments.actions import (
    ActionSchedule,
    CorporateAction,
    CorporateActionType,
)
from aqrp.instruments.adjustment import (
    AdjustedSeries,
    AdjustmentFactor,
    AdjustmentMethod,
    AdjustmentSeries,
    adjust_prices,
    as_utc_timestamp,
    difference_factor,
    ratio_factor,
)
from aqrp.instruments.audit import (
    AdjustmentAudit,
    AdjustmentRecord,
    AdjustmentReport,
    SkippedAction,
)
from aqrp.instruments.continuous import (
    NO_CONTRACT,
    ContinuousSeries,
    build_continuous,
    stitch,
)
from aqrp.instruments.contracts import (
    MONTH_CODES,
    QUARTERLY_MONTHS,
    ContractMonth,
    ContractQuotes,
    ContractSeries,
    ContractSpecification,
    DayOfMonthExpiry,
    DeliveryCycle,
    ExpirationRule,
    ExplicitExpiry,
    FuturesContract,
    NthWeekdayExpiry,
    builtin_specifications,
    expiration_calendar,
    get_specification,
    parse_contract_symbol,
    register_specification,
    supported_roots,
)
from aqrp.instruments.equities import (
    AdjustmentPolicy,
    EquityAdjustment,
    adjust_for_actions,
    factors_from_actions,
)
from aqrp.instruments.identity import IdentityTimeline, SymbolPeriod, Termination
from aqrp.instruments.pipeline import (
    PreparationResult,
    PreparationSpec,
    prepare_continuous,
    prepare_equity,
    series_fingerprint,
)
from aqrp.instruments.rolls import (
    RollCalendar,
    RollEvent,
    RollRule,
    RollStatistics,
    RollTrigger,
    detect_rolls,
)
from aqrp.instruments.validation import (
    RECONSTRUCTION_TOLERANCE,
    AdjustmentValidation,
    ValidationFinding,
    ValidationSeverity,
    validate_adjustment,
    validate_continuous,
)

__all__ = [
    "MONTH_CODES",
    "NO_CONTRACT",
    "QUARTERLY_MONTHS",
    "RECONSTRUCTION_TOLERANCE",
    "ActionSchedule",
    "AdjustedSeries",
    "AdjustmentAudit",
    "AdjustmentFactor",
    "AdjustmentMethod",
    "AdjustmentPolicy",
    "AdjustmentRecord",
    "AdjustmentReport",
    "AdjustmentSeries",
    "AdjustmentValidation",
    "ContinuousSeries",
    "ContractMonth",
    "ContractQuotes",
    "ContractSeries",
    "ContractSpecification",
    "CorporateAction",
    "CorporateActionType",
    "DayOfMonthExpiry",
    "DeliveryCycle",
    "EquityAdjustment",
    "ExpirationRule",
    "ExplicitExpiry",
    "FuturesContract",
    "IdentityTimeline",
    "NthWeekdayExpiry",
    "PreparationResult",
    "PreparationSpec",
    "RollCalendar",
    "RollEvent",
    "RollRule",
    "RollStatistics",
    "RollTrigger",
    "SkippedAction",
    "SymbolPeriod",
    "Termination",
    "ValidationFinding",
    "ValidationSeverity",
    "adjust_for_actions",
    "adjust_prices",
    "as_utc_timestamp",
    "build_continuous",
    "builtin_specifications",
    "detect_rolls",
    "difference_factor",
    "expiration_calendar",
    "factors_from_actions",
    "get_specification",
    "parse_contract_symbol",
    "prepare_continuous",
    "prepare_equity",
    "ratio_factor",
    "register_specification",
    "series_fingerprint",
    "stitch",
    "supported_roots",
    "validate_adjustment",
    "validate_continuous",
]
