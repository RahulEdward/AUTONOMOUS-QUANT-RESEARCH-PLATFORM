"""The audit trail: what was done to a price series, and what was not.

Adjustment is destructive in the only sense that matters - the numbers a study
reads are not the numbers that were printed. That is legitimate and necessary,
and it is only defensible if the difference is enumerable. So every correction
this package applies leaves a record, and every correction it *declined* to
apply leaves one too.

The second half is the part that is usually missing. A pipeline that adjusts
nine dividends and silently skips the tenth - because the vendor gave no
reference price, or the series has no bar before the ex-date - produces a series
with one uncorrected step in it and a report that says nine dividends were
handled. :class:`SkippedAction` exists so that the tenth is visible, and
:attr:`AdjustmentReport.is_complete` is the single boolean a caller can gate on.

This mirrors :mod:`aqrp.quality`'s ``AuditLog`` deliberately. A researcher who
has read one cleaning report can read an adjustment report, and both answer the
same question in the same shape: *what did you change, on how many bars, and
why*.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator
    from datetime import date, datetime

    from aqrp.instruments.adjustment import AdjustmentFactor

__all__ = [
    "AdjustmentAudit",
    "AdjustmentRecord",
    "AdjustmentReport",
    "SkippedAction",
]

#: A ratio this close to one, or an offset this close to zero, is rendered as
#: "no change" rather than as a number with fifteen zeros in it.
_NEGLIGIBLE: Final[float] = 1e-15


@dataclass(frozen=True, slots=True)
class AdjustmentRecord:
    """One correction, as it will be read six months later.

    Attributes:
        stage: Which part of the pipeline produced it - ``"roll"``,
            ``"corporate_action"``, ``"manual"``. A series can be corrected by
            more than one, and a reader needs to know which.
        event: What justified it, in a few words.
        effective: The instant from which the new basis applies.
        price_ratio: The multiplier applied to earlier prices.
        price_offset: The addend applied to earlier prices.
        volume_ratio: The multiplier applied to earlier volumes.
        bars_affected: How many bars the correction actually touched. Zero is a
            real and important answer: a split whose ex-date precedes every bar
            in the series changes nothing, and a report that showed it as
            applied would be claiming a correction that did not happen.
        source: The identifier of the record that justified it - a contract
            symbol, a corporate-action digest.
        detail: Anything kind-specific worth keeping, such as the reference
            price a dividend ratio was computed against.

    Example:
        >>> from datetime import UTC, datetime
        >>> record = AdjustmentRecord(
        ...     stage="corporate_action",
        ...     event="2-for-1 split",
        ...     effective=datetime(2026, 6, 1, tzinfo=UTC),
        ...     price_ratio=0.5,
        ...     volume_ratio=2.0,
        ...     bars_affected=120,
        ... )
        >>> record.line()
        '2026-06-01 corporate_action 2-for-1 split: x0.5 vol x2 on 120 bar(s)'
    """

    stage: str
    event: str
    effective: datetime
    price_ratio: float = 1.0
    price_offset: float = 0.0
    volume_ratio: float = 1.0
    bars_affected: int = 0
    source: str = ""
    detail: tuple[tuple[str, str], ...] = ()

    @classmethod
    def from_factor(
        cls,
        factor: AdjustmentFactor,
        *,
        stage: str,
        bars_affected: int,
        detail: Iterable[tuple[str, str]] = (),
    ) -> AdjustmentRecord:
        """Build a record from an adjustment factor.

        Args:
            factor: The factor that was applied.
            stage: Which part of the pipeline produced it.
            bars_affected: How many bars it touched.
            detail: Extra key-value pairs worth keeping.

        Returns:
            The record.
        """
        return cls(
            stage=stage,
            event=factor.reason or "unstated",
            effective=factor.effective,
            price_ratio=factor.price_ratio,
            price_offset=factor.price_offset,
            volume_ratio=factor.volume_ratio,
            bars_affected=bars_affected,
            source=factor.source,
            detail=tuple(detail),
        )

    @property
    def changes_prices(self) -> bool:
        """Return whether the record moved any price."""
        return (
            abs(self.price_ratio - 1.0) > _NEGLIGIBLE or abs(self.price_offset) > _NEGLIGIBLE
        ) and self.bars_affected > 0

    def line(self) -> str:
        """Return the record as one human-readable line.

        Returns:
            The line an audit prints.
        """
        parts: list[str] = []
        if abs(self.price_ratio - 1.0) > _NEGLIGIBLE:
            parts.append(f"x{self.price_ratio:.6g}")
        if abs(self.price_offset) > _NEGLIGIBLE:
            parts.append(f"{self.price_offset:+.6g}")
        if abs(self.volume_ratio - 1.0) > _NEGLIGIBLE:
            parts.append(f"vol x{self.volume_ratio:.6g}")
        change = " ".join(parts) or "no change"
        return (
            f"{self.effective.date().isoformat()} {self.stage} {self.event}: "
            f"{change} on {self.bars_affected} bar(s)"
        )

    def describe(self) -> dict[str, Any]:
        """Return the record as a JSON-ready mapping.

        Returns:
            Every field, with the detail pairs as a mapping.
        """
        return {
            "stage": self.stage,
            "event": self.event,
            "effective": self.effective.isoformat(),
            "price_ratio": self.price_ratio,
            "price_offset": self.price_offset,
            "volume_ratio": self.volume_ratio,
            "bars_affected": self.bars_affected,
            "source": self.source,
            "detail": dict(self.detail),
        }


@dataclass(frozen=True, slots=True)
class SkippedAction:
    """A correction the pipeline declined to make, and why.

    Attributes:
        action_id: The corporate action's content digest, or the contract symbol
            for a roll.
        kind: What the event was.
        ex_date: When it would have taken effect.
        symbol: The instrument.
        reason: Why nothing was done, in a sentence a researcher can act on.

    Example:
        >>> from datetime import date
        >>> skipped = SkippedAction(
        ...     action_id="abc123",
        ...     kind="cash_dividend",
        ...     ex_date=date(2026, 3, 5),
        ...     symbol="ACME",
        ...     reason="no bar before the ex-date to measure the dividend against",
        ... )
        >>> skipped.line()
        '2026-03-05 ACME cash_dividend SKIPPED: no bar before the ex-date to measure ...'
    """

    action_id: str
    kind: str
    ex_date: date
    symbol: str
    reason: str

    def line(self) -> str:
        """Return the skip as one human-readable line.

        Returns:
            The line a report prints.
        """
        return f"{self.ex_date.isoformat()} {self.symbol} {self.kind} SKIPPED: {self.reason}"

    def describe(self) -> dict[str, Any]:
        """Return the skip as a JSON-ready mapping.

        Returns:
            Every field.
        """
        return {
            "action_id": self.action_id,
            "kind": self.kind,
            "ex_date": self.ex_date.isoformat(),
            "symbol": self.symbol,
            "reason": self.reason,
        }


@dataclass(frozen=True, slots=True)
class AdjustmentAudit:
    """An append-only log of what a pipeline did to a series.

    Attributes:
        records: The corrections, in the order they were made.

    Example:
        >>> from datetime import UTC, datetime
        >>> audit = AdjustmentAudit().with_record(
        ...     AdjustmentRecord(
        ...         stage="roll",
        ...         event="ESH26 to ESM26",
        ...         effective=datetime(2026, 3, 13, tzinfo=UTC),
        ...         price_offset=20.0,
        ...         bars_affected=16,
        ...     )
        ... )
        >>> len(audit)
        1
        >>> audit.bars_affected
        16
    """

    records: tuple[AdjustmentRecord, ...] = ()

    def __len__(self) -> int:
        """Return how many corrections were made."""
        return len(self.records)

    def __bool__(self) -> bool:
        """Return whether anything was done."""
        return bool(self.records)

    def __iter__(self) -> Iterator[AdjustmentRecord]:
        """Iterate the corrections in the order they were made."""
        return iter(self.records)

    def with_record(self, record: AdjustmentRecord) -> AdjustmentAudit:
        """Return a new audit with one more record.

        Args:
            record: The correction.

        Returns:
            A new audit. Frozen and copied rather than appended in place, for
            the same reason the domain model is frozen: a log that can be edited
            after the fact is not evidence.
        """
        return AdjustmentAudit(records=(*self.records, record))

    def extended(self, records: Iterable[AdjustmentRecord]) -> AdjustmentAudit:
        """Return a new audit with several more records.

        Args:
            records: The corrections, in order.

        Returns:
            A new audit.
        """
        return AdjustmentAudit(records=(*self.records, *records))

    @property
    def bars_affected(self) -> int:
        """Return the largest number of bars any single correction touched.

        Returns:
            The maximum rather than the sum: corrections overlap - every factor
            in a back-adjusted series touches every bar before it - so summing
            would report more bars than the series has and read as a bug.
        """
        return max((record.bars_affected for record in self.records), default=0)

    def by_stage(self) -> dict[str, int]:
        """Return how many corrections each stage made.

        Returns:
            Stage name to count, sorted by name.
        """
        counts: dict[str, int] = {}
        for record in self.records:
            counts[record.stage] = counts.get(record.stage, 0) + 1
        return dict(sorted(counts.items()))

    def lines(self) -> list[str]:
        """Return the audit as human-readable lines.

        Returns:
            One line per correction, or a single line saying nothing happened.
            The empty case is stated explicitly rather than returned as an empty
            list, because "no output" and "no changes" look identical in a
            terminal and mean very different things.
        """
        if not self.records:
            return ["no adjustments were applied"]
        return [record.line() for record in self.records]

    def fingerprint(self) -> str:
        """Return a content digest of the whole audit.

        Returns:
            A hex digest over every record. Two runs of a reproducible pipeline
            over the same inputs produce the same digest, which is what makes
            "the pipeline is reproducible" a checkable claim rather than a
            design intention.
        """
        return hash_value([record.describe() for record in self.records])

    def describe(self) -> dict[str, Any]:
        """Return the audit as a JSON-ready mapping.

        Returns:
            The fingerprint, the per-stage counts and every record.
        """
        return {
            "fingerprint": self.fingerprint(),
            "records": len(self.records),
            "by_stage": self.by_stage(),
            "bars_affected": self.bars_affected,
            "detail": [record.describe() for record in self.records],
        }


@dataclass(frozen=True, slots=True)
class AdjustmentReport:
    """What a preparation pass did to one instrument, in full.

    Attributes:
        symbol: The instrument.
        audit: Every correction that was made.
        skipped: Every correction that was not, with the reason.
        bars: How many bars the series holds.
        method: The adjustment method used, for the record.

    Example:
        >>> report = AdjustmentReport(symbol="ACME", bars=500, method="backward_ratio")
        >>> report.is_complete
        True
        >>> report.summary()
        'ACME: 0 adjustment(s) over 500 bars (backward_ratio), nothing skipped'
    """

    symbol: str
    audit: AdjustmentAudit = AdjustmentAudit()
    skipped: tuple[SkippedAction, ...] = ()
    bars: int = 0
    method: str = "none"

    @property
    def is_complete(self) -> bool:
        """Return whether every known correction was applied.

        Returns:
            ``False`` when anything was skipped. The single boolean a caller
            gates on: a series with an uncorrected split in it is not a series
            to run a study on, and the difference is not visible in the prices.
        """
        return not self.skipped

    def summary(self) -> str:
        """Return a one-line human rendering.

        Returns:
            The line a report prints.
        """
        skipped = (
            "nothing skipped"
            if not self.skipped
            else f"{len(self.skipped)} SKIPPED - the series is not fully adjusted"
        )
        return (
            f"{self.symbol}: {len(self.audit)} adjustment(s) over {self.bars} bars "
            f"({self.method}), {skipped}"
        )

    def lines(self) -> list[str]:
        """Return the whole report as human-readable lines.

        Returns:
            The summary, every correction, then every skip.
        """
        return [
            self.summary(),
            *[f"  {line}" for line in self.audit.lines()],
            *[f"  {skip.line()}" for skip in self.skipped],
        ]

    def describe(self) -> dict[str, Any]:
        """Return the report as a JSON-ready mapping.

        Returns:
            Every field, with the audit and the skips expanded.
        """
        return {
            "symbol": self.symbol,
            "bars": self.bars,
            "method": self.method,
            "complete": self.is_complete,
            "audit": self.audit.describe(),
            "skipped": [skip.describe() for skip in self.skipped],
        }
