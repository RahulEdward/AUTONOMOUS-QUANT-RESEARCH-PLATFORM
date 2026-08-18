"""What a validation rule discovered, as a value rather than a sentence.

A finding is the unit the whole engine trades in. Rules produce them, the report
collects them, a profile promotes their severity, and a gate refuses on them.
Everything that makes them useful follows from one decision: **a finding is a
typed record, not a formatted string.**

**Every finding says where.** A dataset identity, an instrument where one
applies, a column where one applies, a row range and an instant range. A finding
that says "prices are wrong" and nothing else costs a person an afternoon; one
that says ``EURUSD_high`` at rows 4,118-4,120 on 2024-03-11 costs a minute.

**Every finding says what was expected and what was seen.** The
:attr:`~ValidationFinding.expected` field is the condition in the rule's own
words and :attr:`~ValidationFinding.observed` is the value that failed it. A
reader can then judge the rule as well as the data, which matters because a
threshold is a judgement and a report that hides its thresholds cannot be
argued with.

**Occurrences are capped and counted separately.** A corrupt file must not
produce a report larger than the data it describes, so a rule reports the first
:data:`MAX_OCCURRENCES` positions and the *total* count. The count is what a
reader acts on; the positions are what they look at.

**Ordering is deterministic and is not discovery order.** Findings sort by
category, then rule, then instrument, then column, then row - so the same
dataset and the same configuration produce a byte-identical report whatever
order the rules happened to run in.

**Confidence is stated.** A rule that compared a high with a low is certain; a
rule that thresholded a return against the series' own standard deviation is
not. Statistical findings carry a confidence below 1.0 and none of them is
fatal.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Final

import numpy as np

from aqrp.validation.enums import FindingCategory, MissingKind, Severity

if TYPE_CHECKING:
    from collections.abc import Iterable
    from datetime import datetime

    from numpy.typing import NDArray

__all__ = [
    "MAX_OCCURRENCES",
    "ValidationFinding",
    "finding_sort_key",
    "rows_from_mask",
    "sort_findings",
]

#: How many individual positions a finding retains. Enough to see the pattern,
#: bounded so that a file whose every bar is inverted produces a report a person
#: can open.
MAX_OCCURRENCES: Final[int] = 20


@dataclass(frozen=True, slots=True, kw_only=True)
class ValidationFinding:
    """One thing a rule discovered about one dataset.

    Attributes:
        rule_id: The stable identifier of the rule that produced it. The field a
            downstream consumer branches on, and the reason rule identifiers are
            never renamed.
        severity: How much it matters, after any profile promotion or explicit
            override.
        category: What kind of problem it is.
        message: One sentence a person can act on, without interpolated numbers
            that belong in the structured fields.
        dataset_id: The configuration-derived identifier of the dataset checked.
        dataset_version: The build of it.
        instrument: The symbol the finding concerns, or empty when it concerns
            the dataset as a whole.
        column: The column the finding concerns, or empty.
        expected: The condition the rule required, in the rule's own words.
        observed: The value that failed it, JSON-serialisable.
        occurrences: How many positions matched in total, which may exceed the
            number of rows retained.
        rows: The first :data:`MAX_OCCURRENCES` matching row indices, ascending.
        start: The first matching instant, where the finding has a time span.
        end: The last matching instant.
        missing_kind: For a missing-data finding, whether the market or the
            pipeline produced the hole.
        confidence: How certain the rule is, in ``(0, 1]``. Below 1.0 for every
            finding a threshold produced, because the threshold is a judgement
            and the finding should say so.
        metadata: Machine-readable detail the fields above do not carry -
            thresholds, counts, fingerprints, the identifiers of related
            columns.

    Example:
        >>> finding = ValidationFinding(
        ...     rule_id="OHLC.HIGH_BELOW_LOW",
        ...     severity=Severity.FATAL,
        ...     category=FindingCategory.OHLC,
        ...     message="a bar's high is below its low",
        ...     column="high",
        ...     expected="high >= low",
        ...     observed=1.0,
        ...     occurrences=3,
        ...     rows=(11, 12, 40),
        ... )
        >>> finding.is_failure
        True
        >>> finding.describe()["occurrences"]
        3
    """

    rule_id: str
    severity: Severity
    category: FindingCategory
    message: str
    dataset_id: str = ""
    dataset_version: str = ""
    instrument: str = ""
    column: str = ""
    expected: str = ""
    observed: Any = None
    occurrences: int = 1
    rows: tuple[int, ...] = ()
    start: datetime | None = None
    end: datetime | None = None
    missing_kind: MissingKind | None = None
    confidence: float = 1.0
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def is_failure(self) -> bool:
        """Return whether the finding records a violated condition.

        Returns:
            ``True`` for an error or a fatal.
        """
        return self.severity.is_failure

    @property
    def blocks_consumption(self) -> bool:
        """Return whether the finding stops the dataset being used at all.

        Returns:
            ``True`` only for a fatal.
        """
        return self.severity.blocks_consumption

    @property
    def is_leakage(self) -> bool:
        """Return whether the finding is a leakage finding.

        Returns:
            ``True`` when the category is
            :attr:`~aqrp.validation.enums.FindingCategory.DATA_LEAKAGE`.
        """
        return self.category is FindingCategory.DATA_LEAKAGE

    @property
    def is_anomaly(self) -> bool:
        """Return whether the finding is an anomaly rather than a defect.

        Returns:
            ``True`` when the category is
            :attr:`~aqrp.validation.enums.FindingCategory.ANOMALY`. An anomaly
            is evidence, never a verdict.
        """
        return self.category is FindingCategory.ANOMALY

    def with_severity(self, severity: Severity) -> ValidationFinding:
        """Return a copy carrying a different severity.

        Args:
            severity: The severity to apply.

        Returns:
            The same finding at the new severity, or ``self`` when unchanged.
            Used by the engine to apply a profile's promotion and a caller's
            explicit override in one place, so that no rule has to know what
            profile it is running under.
        """
        if severity is self.severity:
            return self
        return replace(self, severity=severity)

    def located(
        self,
        *,
        dataset_id: str,
        dataset_version: str,
    ) -> ValidationFinding:
        """Return a copy stamped with the dataset it describes.

        Args:
            dataset_id: The configuration-derived identifier.
            dataset_version: The build's version.

        Returns:
            The finding with both identity fields set. Applied by the engine so
            that a rule never has to remember to carry the identity, and a
            finding lifted out of a report into a database row still says which
            dataset it came from.
        """
        if self.dataset_id == dataset_id and self.dataset_version == dataset_version:
            return self
        return replace(self, dataset_id=dataset_id, dataset_version=dataset_version)

    def describe(self) -> dict[str, Any]:
        """Return the finding as a JSON-ready mapping.

        Returns:
            Every field, with enumerations as their values and instants as ISO
            strings. The form a report serialises and a database row stores.
        """
        return {
            "rule_id": self.rule_id,
            "severity": self.severity.value,
            "category": self.category.value,
            "message": self.message,
            "dataset_id": self.dataset_id,
            "dataset_version": self.dataset_version,
            "instrument": self.instrument,
            "column": self.column,
            "expected": self.expected,
            "observed": self.observed,
            "occurrences": self.occurrences,
            "rows": list(self.rows),
            "start": self.start.isoformat() if self.start else None,
            "end": self.end.isoformat() if self.end else None,
            "missing_kind": self.missing_kind.value if self.missing_kind else None,
            "confidence": self.confidence,
            "metadata": dict(self.metadata),
        }

    def __str__(self) -> str:
        """Return a compact human rendering.

        Returns:
            Severity, rule, location and message on one line.
        """
        where = ""
        if self.instrument or self.column:
            where = f" [{self.instrument or '-'}/{self.column or '-'}]"
        count = f" x{self.occurrences}" if self.occurrences > 1 else ""
        return f"{self.severity.value.upper():<7} {self.rule_id}{where}{count}: {self.message}"


def finding_sort_key(finding: ValidationFinding) -> tuple[Any, ...]:
    """Return the deterministic ordering key for a finding.

    Args:
        finding: The finding to place.

    Returns:
        A tuple ordering by category, rule identifier, instrument, column and
        first row. Discovery order is deliberately not part of it: the same
        dataset and the same configuration must produce the same report whatever
        order the rules ran in, and rule order is an implementation detail of the
        registry.
    """
    return (
        finding.category.value,
        finding.rule_id,
        finding.instrument,
        finding.column,
        finding.rows[0] if finding.rows else -1,
        finding.message,
    )


def sort_findings(findings: Iterable[ValidationFinding]) -> tuple[ValidationFinding, ...]:
    """Return findings in the canonical report order.

    Args:
        findings: The findings, in any order.

    Returns:
        The findings sorted by :func:`finding_sort_key`.
    """
    return tuple(sorted(findings, key=finding_sort_key))


def rows_from_mask(mask: NDArray[np.bool_], *, offset: int = 0) -> tuple[int, tuple[int, ...]]:
    """Return how many positions a boolean mask selects, and the first few.

    Args:
        mask: A boolean array or sequence over rows.
        offset: Added to every returned index, so that a rule checking a slice of
            a dataset reports the dataset's own row numbers rather than the
            slice's.

    Returns:
        The total count and the first :data:`MAX_OCCURRENCES` indices, ascending.
        Split in two because the count is what a reader acts on and the indices
        are what they look at, and conflating them is how a report becomes larger
        than the data.

    Example:
        >>> import numpy as np
        >>> rows_from_mask(np.array([False, True, True]))
        (2, (1, 2))
    """
    indices = np.flatnonzero(np.asarray(mask, dtype=bool))
    total = int(indices.shape[0])
    head = tuple(int(index) + offset for index in indices[:MAX_OCCURRENCES])
    return (total, head)
