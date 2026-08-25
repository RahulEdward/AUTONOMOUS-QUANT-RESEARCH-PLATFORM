"""What a report says about its own reliability.

Two records, and they answer different questions.

A :class:`ReportWarning` says **something happened while this was produced** that
a reader needs to know: a period was partial, a metric ran on a subset, a
convention was assumed, a source was cited without a fingerprint. It is about the
production of the report.

A :class:`ReportLimitation` says **this report cannot support that conclusion**:
the sample is one regime, costs were modelled and not measured, the out-of-sample
window is four months. It is about the boundaries of what the numbers mean.

Keeping them apart matters because the remedies differ. A warning is usually
fixable - re-run with the full period, cite the fingerprint. A limitation is
usually not, and pretending otherwise by filing it as a warning is how a
structural caveat becomes a to-do item nobody does.

**Both travel inside the report identity.** A report and the same report with a
caveat removed are not the same document, so removing one changes the ``rd-``.
That is deliberate: a caveat that could be dropped without the identifier moving
could be dropped by anyone, at any point, and the version people quote would look
exactly like the version people wrote.

**Neither is ever generated.** Nothing here inspects the numbers and decides a
sample is short, a period is unrepresentative, or a result is fragile. Every one
of those is a research judgement, and the layers that can make it - 018, 019, 020
- record it where somebody is answerable for it. This layer carries what it is
handed, verbatim, and never writes a caveat on an author's behalf.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.reporting.enums import NoticeSeverity
from aqrp.reporting.errors import ReportSpecError
from aqrp.reporting.identity import canonical_payload, content_digest
from aqrp.reporting.serialization import (
    field_mapping,
    field_str,
    field_tuple,
    require_text,
    sorted_mapping,
    stamp,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["ReportLimitation", "ReportWarning"]


@dataclass(frozen=True, slots=True, kw_only=True)
class ReportWarning:
    """Something that happened while this report was produced.

    Attributes:
        message: What happened, in the caller's words. Required.
        severity: How prominently it is displayed. **A grading of the notice, not
            of the result** - a ``BLOCKING`` warning means the report is
            incomplete, never that a strategy is bad.
        code: A short stable slug so a caller can filter programmatically -
            ``partial-period``, ``unfingerprinted-source``. Free text; this layer
            defines no vocabulary of its own, because the conditions worth
            warning about belong to the layers that detect them.
        source_ids: The ``sr-`` citations this warning attaches to.
        detail: Structured facts about the occurrence - counts, dates, names.
        metadata: Structured metadata. Not in the digest.

    Raises:
        ReportSpecError: If the message is blank, or the detail or metadata is
            not canonically serialisable.

    Example:
        >>> warning = ReportWarning(
        ...     message="Sharpe ratio computed on 31 of 250 sessions.",
        ...     severity=NoticeSeverity.CAUTION,
        ...     code="partial-period",
        ... )
        >>> warning.severity
        <NoticeSeverity.CAUTION: 'caution'>
        >>> warning.is_blocking
        False
    """

    message: str
    severity: NoticeSeverity = NoticeSeverity.INFORMATION
    code: str = ""
    source_ids: tuple[str, ...] = ()
    detail: Mapping[str, Any] = field(default_factory=dict)
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse a warning that says nothing.

        Raises:
            ReportSpecError: If the message is blank, or the detail or metadata
                cannot be canonically serialised.
        """
        object.__setattr__(
            self,
            "message",
            require_text(self.message, field="message", subject="a report warning"),
        )
        canonical_payload(dict(self.detail), field="warning.detail")
        canonical_payload(dict(self.metadata), field="warning.metadata")

    @property
    def digest(self) -> str:
        """Return this warning's content fingerprint.

        Returns:
            A digest over the message, the severity, the code, the citations and
            the detail. Carried into the report identity, so a report that loses
            a caveat gets a different identifier.
        """
        return content_digest(
            {
                "message": self.message,
                "severity": self.severity.value,
                "code": self.code,
                "source_ids": list(self.source_ids),
                "detail": sorted_mapping(dict(self.detail)),
            },
            field="warning",
        )

    @property
    def is_blocking(self) -> bool:
        """Return whether this warning says the report is incomplete.

        Returns:
            Whether the severity is ``BLOCKING``. Surfaced so a caller can decide
            what to do; **nothing here refuses to render a report that carries
            one**, because a suppressed incomplete report is an incompleteness
            nobody sees.
        """
        return self.severity is NoticeSeverity.BLOCKING

    def to_dict(self) -> dict[str, Any]:
        """Return the warning as a canonical JSON-ready mapping."""
        return stamp(
            {
                "message": self.message,
                "severity": self.severity.value,
                "code": self.code,
                "source_ids": list(self.source_ids),
                "detail": sorted_mapping(dict(self.detail)),
                "metadata": sorted_mapping(dict(self.metadata)),
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the warning as a JSON-ready mapping, digest included."""
        return {**self.to_dict(), "digest": self.digest, "blocking": self.is_blocking}

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> ReportWarning:
        """Rebuild a warning from its canonical mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`.

        Returns:
            The warning.

        Raises:
            ReportSpecError: If the severity names no known member, or the
                message is blank.
        """
        return cls(
            message=field_str(payload, "message"),
            severity=_severity(payload),
            code=field_str(payload, "code"),
            source_ids=field_tuple(payload, "source_ids"),
            detail=field_mapping(payload, "detail"),
            metadata=field_mapping(payload, "metadata"),
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"[{self.severity.value}] {self.message}"


@dataclass(frozen=True, slots=True, kw_only=True)
class ReportLimitation:
    """A stated boundary on what this report can support.

    Attributes:
        statement: The boundary, in the caller's words. Required.
        applies_to: What it limits - a section title, a metric name, a source
            identifier. Recorded as given; **never resolved**, so a limitation
            naming something the report does not contain is stored and visible
            rather than silently dropped.
        reason: Why the boundary exists, where the author gave one.
        source_ids: The ``sr-`` citations that establish it.
        metadata: Structured metadata. Not in the digest.

    Raises:
        ReportSpecError: If the statement is blank, or the metadata is not
            canonically serialisable.

    Example:
        >>> limit = ReportLimitation(
        ...     statement="Costs are modelled at the touch and were not measured.",
        ...     applies_to=("Costs",),
        ... )
        >>> limit.digest == limit.digest
        True
    """

    statement: str
    applies_to: tuple[str, ...] = ()
    reason: str = ""
    source_ids: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse a limitation that bounds nothing.

        Raises:
            ReportSpecError: If the statement is blank, or the metadata cannot be
                canonically serialised.
        """
        object.__setattr__(
            self,
            "statement",
            require_text(self.statement, field="statement", subject="a report limitation"),
        )
        canonical_payload(dict(self.metadata), field="limitation.metadata")

    @property
    def digest(self) -> str:
        """Return this limitation's content fingerprint.

        Returns:
            A digest over the statement, what it applies to, the reason and the
            citations. Carried into the report identity for the same reason a
            warning's is.
        """
        return content_digest(
            {
                "statement": self.statement,
                "applies_to": list(self.applies_to),
                "reason": self.reason,
                "source_ids": list(self.source_ids),
            },
            field="limitation",
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the limitation as a canonical JSON-ready mapping."""
        return stamp(
            {
                "statement": self.statement,
                "applies_to": list(self.applies_to),
                "reason": self.reason,
                "source_ids": list(self.source_ids),
                "metadata": sorted_mapping(dict(self.metadata)),
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the limitation as a JSON-ready mapping, digest included."""
        return {**self.to_dict(), "digest": self.digest}

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> ReportLimitation:
        """Rebuild a limitation from its canonical mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`.

        Returns:
            The limitation.

        Raises:
            ReportSpecError: If the statement is blank.
        """
        return cls(
            statement=field_str(payload, "statement"),
            applies_to=field_tuple(payload, "applies_to"),
            reason=field_str(payload, "reason"),
            source_ids=field_tuple(payload, "source_ids"),
            metadata=field_mapping(payload, "metadata"),
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return self.statement


def _severity(payload: Mapping[str, Any]) -> NoticeSeverity:
    """Read a notice severity out of a serialised warning.

    Args:
        payload: The document.

    Returns:
        The member, or ``INFORMATION`` when the field is absent.

    Raises:
        ReportSpecError: If the value names no member. Refused rather than
            defaulted downwards: quietly reading an unknown severity as
            ``INFORMATION`` would demote a blocking caveat.
    """
    raw = field_str(payload, "severity", default=NoticeSeverity.INFORMATION.value)
    try:
        return NoticeSeverity(raw)
    except ValueError as error:
        message = "a report warning names a severity this build does not know"
        raise ReportSpecError(
            message,
            context={"found": raw, "known": [member.value for member in NoticeSeverity]},
        ) from error
