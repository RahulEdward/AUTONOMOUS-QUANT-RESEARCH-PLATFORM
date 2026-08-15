"""The reproducible preparation pipeline.

Everything else in this package is a component. This is the one call a study
makes, and - more importantly - the one *record* it keeps::

    spec = PreparationSpec(
        symbol="ACME",
        policy=AdjustmentPolicy(),
        actions_fingerprint=schedule.fingerprint(),
    )
    result = prepare_equity(chunk, schedule, spec)

    result.series  # the adjusted bars
    result.report.lines()  # what was done and what was skipped
    result.validation  # and the proof it was done correctly
    result.spec.fingerprint()  # the identity of this preparation

**A preparation is reproducible when its inputs are fingerprinted.** The spec
records the policy, the roll rule, the corporate-action schedule's digest and
the source series' digest. Two runs producing different numbers must differ in
something the spec records, and if they do not, the spec is what is wrong - which
is a bug with a location rather than a mystery.

**Every result carries its own validation.** Not as an optional extra step a
caller may forget: :func:`prepare_equity` and :func:`prepare_continuous` run the
checks and attach the outcome, and :attr:`PreparationResult.is_usable` is false
when anything fatal was found. A pipeline that returned an invalid series and
left the checking to the caller would be checked in development and not in
production, which is the wrong way round.

**Nothing here computes.** The pipeline chooses, orders and records; the
arithmetic is in :mod:`aqrp.instruments.adjustment`, the policy in
:mod:`aqrp.instruments.equities` and :mod:`aqrp.instruments.rolls`, and the
checks in :mod:`aqrp.instruments.validation`. This is the same division
:mod:`aqrp.bootstrap` makes between wiring and work, and for the same reason: a
component that both decides and computes cannot be tested for either.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import numpy as np

from aqrp.core.errors import ValidationError
from aqrp.instruments.actions import ActionSchedule
from aqrp.instruments.adjustment import AdjustedSeries, AdjustmentMethod, as_utc_timestamp
from aqrp.instruments.audit import AdjustmentAudit, AdjustmentRecord, AdjustmentReport
from aqrp.instruments.continuous import ContinuousSeries, build_continuous
from aqrp.instruments.equities import AdjustmentPolicy, adjust_for_actions
from aqrp.instruments.identity import IdentityTimeline
from aqrp.instruments.rolls import RollRule
from aqrp.instruments.validation import (
    AdjustmentValidation,
    validate_adjustment,
    validate_continuous,
)
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Sequence

    from aqrp.domain.chunks import BarChunk
    from aqrp.instruments.contracts import ContractQuotes
    from aqrp.sessions.calendars import TradingCalendar

__all__ = [
    "PreparationResult",
    "PreparationSpec",
    "prepare_continuous",
    "prepare_equity",
    "series_fingerprint",
]


def series_fingerprint(chunk: BarChunk) -> str:
    """Return a content digest of a bar series.

    Args:
        chunk: The bars.

    Returns:
        A hex digest over the raw bytes of every column, plus the row count.

    Digesting the bytes rather than a rendered form is deliberate: a float
        formatted to fifteen digits and re-parsed is not always the same float,
        so a text-based digest would report two identical series as different
        roughly once in every few million values - which is often enough to
        break a cache and never often enough to be diagnosed.

    Example:
        >>> import numpy as np
        >>> from aqrp.domain.chunks import BarChunk, empty_chunk
        >>> first = series_fingerprint(empty_chunk())
        >>> second = series_fingerprint(empty_chunk())
        >>> first == second
        True
    """
    return hash_value(
        {
            "rows": len(chunk),
            "columns": [
                np.ascontiguousarray(column).tobytes().hex() if len(chunk) else ""
                for column in chunk.columns()
            ],
        }
    )


@dataclass(frozen=True, slots=True)
class PreparationSpec:
    """Everything that determines what a preparation produces.

    The value a study records so that its dataset can be rebuilt. Two runs whose
    specs fingerprint identically and whose sources fingerprint identically must
    produce identical bars; if they do not, one of the two claims is false and
    the spec names which fields to look at.

    Attributes:
        symbol: The instrument, as the caller knows it.
        policy: The corporate-action policy, for an equity preparation.
        roll: The roll rule, for a continuous futures preparation.
        actions_fingerprint: Digest of the corporate-action schedule used.
        source_fingerprint: Digest of the input bars.
        adjust: Whether to adjust at all. ``False`` produces the printed prices
            with a full report saying nothing was done, which is a different and
            more useful thing than not running the pipeline.
        forward: Anchor the earliest bar rather than the latest. A
            back-adjusted series is rewritten in its entirety by every new roll,
            so a cached feature computed from one is stale everywhere; a
            forward-adjusted series is not.
        notes: Anything a reader would want and the fields do not carry.

    Example:
        >>> spec = PreparationSpec(symbol="ACME")
        >>> len(spec.fingerprint()) > 0
        True
        >>> spec.fingerprint() == PreparationSpec(symbol="ACME").fingerprint()
        True
        >>> spec.fingerprint() == PreparationSpec(symbol="OTHER").fingerprint()
        False
    """

    symbol: str
    policy: AdjustmentPolicy = field(default_factory=AdjustmentPolicy)
    roll: RollRule = field(default_factory=RollRule)
    actions_fingerprint: str = ""
    source_fingerprint: str = ""
    adjust: bool = True
    forward: bool = False
    notes: str = ""

    def __post_init__(self) -> None:
        """Validate the spec.

        Raises:
            ValidationError: If the symbol is empty. A preparation record with
                no instrument on it cannot be matched back to the data it
                describes, which is the one thing it exists to do.
        """
        if not self.symbol.strip():
            message = "a preparation spec needs a symbol"
            raise ValidationError(message, context={"notes": self.notes})

    def with_sources(
        self, *, source_fingerprint: str = "", actions_fingerprint: str = ""
    ) -> PreparationSpec:
        """Return a copy carrying the input digests.

        Args:
            source_fingerprint: Digest of the input bars.
            actions_fingerprint: Digest of the corporate-action schedule.

        Returns:
            A new spec. The pipeline calls this itself, so a caller who builds a
            spec by hand never has to compute a digest to get a complete record.
        """
        return PreparationSpec(
            symbol=self.symbol,
            policy=self.policy,
            roll=self.roll,
            actions_fingerprint=actions_fingerprint or self.actions_fingerprint,
            source_fingerprint=source_fingerprint or self.source_fingerprint,
            adjust=self.adjust,
            forward=self.forward,
            notes=self.notes,
        )

    def fingerprint(self) -> str:
        """Return a content digest of the whole spec.

        Returns:
            A hex digest over every field that changes the output. ``notes`` is
            included: a preparation described differently is a different record,
            even when the numbers match.
        """
        return hash_value(self.describe())

    def describe(self) -> dict[str, Any]:
        """Return the spec as a JSON-ready mapping.

        Returns:
            Every field, with the policy and rule expanded.
        """
        return {
            "symbol": self.symbol,
            "policy": self.policy.describe(),
            "roll": self.roll.describe(),
            "actions_fingerprint": self.actions_fingerprint,
            "source_fingerprint": self.source_fingerprint,
            "adjust": self.adjust,
            "forward": self.forward,
            "notes": self.notes,
        }


@dataclass(frozen=True, slots=True)
class PreparationResult:
    """A prepared dataset and the complete account of how it was made.

    Attributes:
        spec: The recorded inputs, with digests filled in.
        series: The adjusted bars and the record of what was applied.
        report: What was corrected and what was skipped.
        validation: The checks and their findings.
        continuous: The stitched futures series, for a futures preparation.
        identity: The instrument's name timeline, for an equity preparation with
            identity-changing actions in its schedule.

    Example:
        >>> from aqrp.domain.chunks import empty_chunk
        >>> result = PreparationResult(
        ...     spec=PreparationSpec("ACME"),
        ...     series=AdjustedSeries.raw(empty_chunk()),
        ...     report=AdjustmentReport("ACME"),
        ...     validation=AdjustmentValidation(findings=(), checks_run=8),
        ... )
        >>> result.is_usable
        True
        >>> result.chunk is result.series.chunk
        True
    """

    spec: PreparationSpec
    series: AdjustedSeries
    report: AdjustmentReport
    validation: AdjustmentValidation
    continuous: ContinuousSeries | None = None
    identity: IdentityTimeline | None = None

    @property
    def chunk(self) -> BarChunk:
        """Return the adjusted bars."""
        return self.series.chunk

    @property
    def is_usable(self) -> bool:
        """Return whether the result may be used.

        Returns:
            ``False`` when the validation found anything fatal, or when a
            correction the policy asked for was skipped. Both make a series that
            *looks* right and is not, which is the only failure mode this
            package can produce.
        """
        return self.validation.is_valid and self.report.is_complete

    def unadjusted(self) -> BarChunk:
        """Return the prices as they were printed.

        Returns:
            The input series, recovered by inverting every applied adjustment.
        """
        return self.series.unadjusted()

    def describe(self) -> dict[str, Any]:
        """Return the whole result as a JSON-ready mapping.

        Returns:
            The spec, the report, the validation and, where present, the roll
            calendar and identity timeline. What a run manifest embeds.
        """
        return {
            "spec": self.spec.describe(),
            "spec_fingerprint": self.spec.fingerprint(),
            "bars": len(self.chunk),
            "usable": self.is_usable,
            "adjustment": self.series.describe(),
            "report": self.report.describe(),
            "validation": self.validation.describe(),
            "continuous": None if self.continuous is None else self.continuous.describe(),
            "identity": None if self.identity is None else self.identity.describe(),
        }

    def lines(self) -> list[str]:
        """Return the whole result as human-readable lines.

        Returns:
            The report, then the validation. What ``aqrp instruments prepare``
            prints.
        """
        return [*self.report.lines(), *self.validation.lines()]


def prepare_equity(
    chunk: BarChunk,
    schedule: ActionSchedule | None = None,
    spec: PreparationSpec | None = None,
) -> PreparationResult:
    """Adjust an equity series for its corporate actions, end to end.

    Args:
        chunk: The printed bars.
        schedule: The corporate actions; an empty schedule when ``None``.
        spec: The recorded inputs. Its ``symbol`` defaults to the schedule's
            single symbol when there is exactly one, and the digests are filled
            in from the data.

    Returns:
        The prepared result, with the report, the validation and - where the
        schedule contains identity changes - the name timeline.

    Raises:
        ValidationError: If no spec is given and the schedule does not name
            exactly one symbol. Guessing which instrument a mixed schedule
            describes is how one company's splits get applied to another's
            prices.

    Example:
        >>> import numpy as np
        >>> from datetime import date
        >>> from aqrp.domain.chunks import BarChunk
        >>> from aqrp.instruments.actions import CorporateAction, CorporateActionType
        >>> stamps = np.array(["2026-05-29", "2026-06-01"], dtype="datetime64[ns]")
        >>> chunk = BarChunk.from_arrays(
        ...     stamps, [100.0, 50.0], [101.0, 51.0], [99.0, 49.0], [100.0, 50.0], [10.0, 20.0]
        ... )
        >>> schedule = ActionSchedule.of(
        ...     [
        ...         CorporateAction(
        ...             date(2026, 6, 1), CorporateActionType.STOCK_SPLIT, "ACME", terms_new=2.0
        ...         )
        ...     ]
        ... )
        >>> result = prepare_equity(chunk, schedule)
        >>> result.is_usable
        True
        >>> result.chunk.close.tolist()
        [50.0, 50.0]
        >>> result.unadjusted().close.tolist()
        [100.0, 50.0]
        >>> result.spec.symbol
        'ACME'
    """
    actions = ActionSchedule() if schedule is None else schedule
    recorded = _equity_spec(actions, spec).with_sources(
        source_fingerprint=series_fingerprint(chunk),
        actions_fingerprint=actions.fingerprint(),
    )

    if not recorded.adjust:
        return _unadjusted_result(chunk, recorded, actions)

    series, outcome = adjust_for_actions(chunk, actions, recorded.policy)
    if recorded.forward and outcome.series:
        series = AdjustedSeries.raw(chunk).apply(outcome.series.forward())

    return PreparationResult(
        spec=recorded,
        series=series,
        report=outcome.report(recorded.symbol, len(chunk)),
        validation=validate_adjustment(series, chunk),
        identity=_identity_for(actions, recorded.symbol),
    )


def prepare_continuous(
    quotes: Sequence[ContractQuotes],
    spec: PreparationSpec | None = None,
    *,
    calendar: TradingCalendar | None = None,
) -> PreparationResult:
    """Stitch and adjust a continuous futures series, end to end.

    Args:
        quotes: One entry per contract, in any order.
        spec: The recorded inputs. Its ``symbol`` defaults to the contracts'
            shared root, and the digests are filled in from the data.
        calendar: The trading calendar the roll arithmetic resolves against.

    Returns:
        The prepared result, carrying the continuous series, its roll calendar
        and the validation.

    Raises:
        ValidationError: If no spec is given and the quotes are empty, so there
            is no root to name the preparation after.

    Example:
        >>> import numpy as np
        >>> from aqrp.domain.chunks import BarChunk
        >>> from aqrp.instruments.contracts import ContractMonth, ContractQuotes, get_specification
        >>> from aqrp.instruments.rolls import RollRule, RollTrigger
        >>> es = get_specification("ES")
        >>> days = np.arange(
        ...     np.datetime64("2026-02-20", "ns"),
        ...     np.datetime64("2026-03-20", "ns"),
        ...     np.timedelta64(1, "D"),
        ... )
        >>> def bars(level, volume):
        ...     flat = np.full(len(days), float(level))
        ...     return BarChunk.from_arrays(days, flat, flat, flat, flat, volume)
        >>> lead = np.where(np.arange(len(days)) < 15, 900.0, 100.0)
        >>> lag = np.where(np.arange(len(days)) < 15, 100.0, 900.0)
        >>> result = prepare_continuous(
        ...     [
        ...         ContractQuotes(es.contract_for(ContractMonth(2026, 3)), bars(4000, lead)),
        ...         ContractQuotes(es.contract_for(ContractMonth(2026, 6)), bars(4020, lag)),
        ...     ],
        ...     PreparationSpec("ES", roll=RollRule(trigger=RollTrigger.VOLUME)),
        ... )
        >>> result.is_usable
        True
        >>> len(result.continuous)
        28
        >>> result.continuous.calendar.statistics().events
        1
    """
    recorded = _futures_spec(quotes, spec)
    series = build_continuous(quotes, recorded.roll, calendar=calendar)
    recorded = recorded.with_sources(source_fingerprint=series_fingerprint(series.unadjusted()))

    if not recorded.adjust:
        plain = build_continuous(
            quotes,
            RollRule(
                trigger=recorded.roll.trigger,
                depth=recorded.roll.depth,
                offset_days=recorded.roll.offset_days,
                confirmation_days=recorded.roll.confirmation_days,
                buffer_days=recorded.roll.buffer_days,
                method=AdjustmentMethod.NONE,
                calendar=recorded.roll.calendar,
            ),
            calendar=calendar,
        )
        return _continuous_result(plain, recorded)

    if recorded.forward:
        adjustment = series.calendar.adjustment().forward()
        series = ContinuousSeries(
            root=series.root,
            adjusted=AdjustedSeries.raw(series.unadjusted()).apply(adjustment),
            contract_index=series.contract_index,
            contracts=series.contracts,
            calendar=series.calendar,
        )
    return _continuous_result(series, recorded)


def _continuous_result(series: ContinuousSeries, spec: PreparationSpec) -> PreparationResult:
    """Assemble the result of a futures preparation.

    Args:
        series: The stitched series.
        spec: The recorded inputs.

    Returns:
        The result, with one audit record per roll.
    """
    records = [
        AdjustmentRecord.from_factor(
            factor,
            stage="roll",
            bars_affected=int(
                np.searchsorted(
                    series.chunk.timestamps, as_utc_timestamp(factor.effective), side="left"
                )
            ),
        )
        for adjustment in series.adjusted.applied
        for factor in adjustment
    ]
    report = AdjustmentReport(
        symbol=spec.symbol,
        audit=AdjustmentAudit(records=tuple(records)),
        skipped=(),
        bars=len(series),
        method=series.method.value,
    )
    return PreparationResult(
        spec=spec,
        series=series.adjusted,
        report=report,
        validation=validate_continuous(series),
        continuous=series,
    )


def _unadjusted_result(
    chunk: BarChunk, spec: PreparationSpec, schedule: ActionSchedule
) -> PreparationResult:
    """Assemble the result of a preparation that adjusts nothing.

    Args:
        chunk: The printed bars.
        spec: The recorded inputs.
        schedule: The corporate actions, for the identity timeline.

    Returns:
        The result. A full record saying nothing was done, which is a different
        and more useful artefact than the absence of a record.
    """
    series = AdjustedSeries.raw(chunk)
    return PreparationResult(
        spec=spec,
        series=series,
        report=AdjustmentReport(symbol=spec.symbol, bars=len(chunk), method="none"),
        validation=validate_adjustment(series, chunk),
        identity=_identity_for(schedule, spec.symbol),
    )


def _equity_spec(schedule: ActionSchedule, spec: PreparationSpec | None) -> PreparationSpec:
    """Resolve the spec for an equity preparation.

    Args:
        schedule: The corporate actions.
        spec: The caller's spec, or ``None``.

    Returns:
        The spec, with the symbol taken from the schedule when it names exactly
        one.

    Raises:
        ValidationError: If no spec is given and the schedule does not name
            exactly one symbol.
    """
    if spec is not None:
        return spec
    symbols = {action.symbol.strip().upper() for action in schedule}
    if len(symbols) != 1:
        message = "give a preparation spec, or a schedule naming exactly one symbol"
        raise ValidationError(message, context={"symbols": sorted(symbols)})
    return PreparationSpec(symbol=next(iter(symbols)))


def _futures_spec(
    quotes: Sequence[ContractQuotes], spec: PreparationSpec | None
) -> PreparationSpec:
    """Resolve the spec for a futures preparation.

    Args:
        quotes: The per-contract series.
        spec: The caller's spec, or ``None``.

    Returns:
        The spec, with the symbol taken from the contracts' shared root.

    Raises:
        ValidationError: If no spec is given and there are no quotes.
    """
    if spec is not None:
        return spec
    if not quotes:
        message = "give a preparation spec, or at least one contract to take the root from"
        raise ValidationError(message, context={})
    return PreparationSpec(symbol=quotes[0].contract.root)


def _identity_for(schedule: ActionSchedule, symbol: str) -> IdentityTimeline | None:
    """Build the name timeline for an instrument, when the schedule has one.

    Args:
        schedule: The corporate actions.
        symbol: The instrument.

    Returns:
        The timeline, or ``None`` when the schedule records no identity change
        or ending for it. ``None`` rather than a single-period timeline, so that
        "this instrument has one name and is not known to have ended" is
        distinguishable from "this instrument's history was researched".
    """
    if not schedule.identity_affecting():
        return None
    return IdentityTimeline.from_actions(schedule, symbol)
