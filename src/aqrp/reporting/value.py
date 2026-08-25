"""One reported value, and the absence that is not a zero.

:class:`ReportValue` is the smallest thing this module has, and the most
important. It is the universal cell: a metric in a panel, a cell in a table, a
fact in a key-value block. Everything a report displays as a value is one of
these, so the rule only has to hold in one place.

**The rule.** A value is ``DEFINED`` and carries exactly one of a number or a
text, or it is ``UNDEFINED`` or ``NOT_APPLICABLE`` and carries neither, plus a
reason. Anything else raises :class:`~aqrp.reporting.errors.InventedValueError` at
construction. There is no default, no ``or 0.0``, no empty-string fallback and no
path by which an absence acquires a value.

That refusal is the whole point of the module. Module 019 goes to considerable
trouble to distinguish "the Sharpe ratio is zero" from "the Sharpe ratio is
undefined because the return variance was zero" from "the Sharpe ratio does not
apply because there were no trades". Those are three different states of the
world and a reader acts differently on each. A reporting layer that printed all
three as ``0.00`` would destroy that distinction at the last possible moment,
in the artefact people actually read, where nobody downstream could recover it.

**Two absences, kept apart.** ``UNDEFINED`` means the arithmetic could not answer.
``NOT_APPLICABLE`` means the question does not arise. Collapsing them loses the
difference between a data problem and a category error, and only one of those is
worth chasing.

**Nothing here computes, converts or rounds.** No unit conversion, no percentage
scaling, no significant figures. Formatting happens at render time, from an
explicit rule on :class:`~aqrp.reporting.context.ReportContext`, so the stored
value stays exactly what the producing module reported and two renderings of one
report differ visibly in their context rather than invisibly in their numbers.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.reporting.enums import ValueStatus
from aqrp.reporting.errors import ReportSpecError
from aqrp.reporting.guard import check_value_is_not_invented
from aqrp.reporting.identity import canonical_payload, content_digest
from aqrp.reporting.serialization import (
    field_mapping,
    field_number,
    field_str,
    require_text,
    sorted_mapping,
    stamp,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["ReportValue"]


@dataclass(frozen=True, slots=True, kw_only=True)
class ReportValue:
    """One displayable value, or one explained absence.

    Attributes:
        label: What this value is called. Required.
        status: Whether there is a value, and if not, which kind of absence.
        number: The number, when the value is numeric. ``None`` otherwise.
        text: The text, when the value is categorical - a regime name, an
            identifier, a date the caller already formatted. Empty otherwise.
        unit: What the number is measured in - "fraction", "USD", "days".
            Recorded, never converted.
        reason: Why there is no value. **Required** for both absences and refused
            for a defined value, because a reason beside a number is a note
            nobody reads and a number missing without one is unexplainable later.
        sample_size: How many observations the value rests on. Reported even for
            an absent value, because "undefined on 4 observations" and "undefined
            on 40,000" point at different problems.
        source_id: The ``sr-`` citation this value came from.
        precision: A per-value override for display precision, where the caller
            wants one. ``None`` defers to the report context.
        metadata: Structured metadata. Not in the digest.

    Raises:
        InventedValueError: If the value and its status disagree in any of the
            three ways described in the module docstring.
        ReportSpecError: If the label is blank, the sample size is negative, or
            the metadata is not canonically serialisable.

    Example:
        >>> defined = ReportValue(label="Sharpe ratio", number=1.42, unit="ratio")
        >>> defined.status
        <ValueStatus.DEFINED: 'defined'>
        >>> absent = ReportValue(
        ...     label="Sharpe ratio",
        ...     status=ValueStatus.UNDEFINED,
        ...     reason="return variance was zero",
        ... )
        >>> absent.number is None
        True
        >>> ReportValue(label="x", status=ValueStatus.UNDEFINED, reason="r", number=0.0)
        Traceback (most recent call last):
        ...
        aqrp.reporting.errors.InventedValueError: a reported value carries a number...
    """

    label: str
    status: ValueStatus | None = None
    number: float | None = None
    text: str = ""
    unit: str = ""
    reason: str = ""
    sample_size: int | None = None
    source_id: str = ""
    precision: int | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse a value that disagrees with its own status.

        The status defaults to ``DEFINED`` when a number or text is present and
        the caller stated none. It never defaults the other way: an absence is
        always something the caller declared, because inferring ``UNDEFINED``
        from an empty field would make a forgotten argument indistinguishable
        from a measured absence.

        Raises:
            InventedValueError: If an absent value carries a number or text; if a
                defined value carries neither; or if an absence has no reason.
            ReportSpecError: If the label is blank, the sample size is negative,
                or the metadata cannot be canonically serialised.
        """
        object.__setattr__(
            self, "label", require_text(self.label, field="label", subject="a report value")
        )
        if self.status is None:
            object.__setattr__(
                self,
                "status",
                ValueStatus.DEFINED
                if self.number is not None or self.text
                else ValueStatus.UNDEFINED,
            )
        canonical_payload(dict(self.metadata), field="value.metadata")
        if self.sample_size is not None and self.sample_size < 0:
            message = "a report value's sample size must not be negative"
            raise ReportSpecError(
                message, context={"label": self.label, "sample_size": self.sample_size}
            )
        self._check_agreement()

    def _check_agreement(self) -> None:
        """Refuse the three ways a value and its status can contradict.

        Delegates to :func:`aqrp.reporting.guard.check_value_is_not_invented`
        rather than repeating the rule, so the guard is load-bearing rather than
        decorative: every value in the module passes through it, and a change to
        the rule happens in one place.

        Raises:
            InventedValueError: On the first contradiction found.
        """
        check_value_is_not_invented(
            status=self.value_status,
            number=self.number,
            text=self.text,
            reason=self.reason,
            label=self.label,
        )

    @property
    def value_status(self) -> ValueStatus:
        """Return the status, resolved.

        Returns:
            The status. Present as a property because :attr:`status` is typed
            optional to allow the constructor's one inference, and every reader
            afterwards should see a definite member.
        """
        return self.status if self.status is not None else ValueStatus.DEFINED

    @property
    def is_present(self) -> bool:
        """Return whether this value carries something to display.

        Returns:
            Whether the status is ``DEFINED``.
        """
        return self.value_status.is_present

    @property
    def is_numeric(self) -> bool:
        """Return whether this value is a number rather than a text.

        Returns:
            Whether a number is present. Used by renderers to decide alignment
            and formatting, and by nothing that compares two values.
        """
        return self.number is not None

    @property
    def digest(self) -> str:
        """Return this value's content fingerprint.

        Returns:
            A digest over the label, the status, the value, the unit, the reason,
            the sample size and the citation. The precision and the metadata
            annotate the value and are excluded, so changing display precision
            does not change what the value *is*.
        """
        return content_digest(
            {
                "label": self.label,
                "status": self.value_status.value,
                "number": self.number,
                "text": self.text,
                "unit": self.unit,
                "reason": self.reason,
                "sample_size": self.sample_size,
                "source_id": self.source_id,
            },
            field="value",
        )

    @classmethod
    def undefined(
        cls, label: str, *, reason: str, sample_size: int | None = None, source_id: str = ""
    ) -> ReportValue:
        """Build a value the arithmetic could not produce.

        Args:
            label: What the value is called.
            reason: Why it could not be computed.
            sample_size: How many observations were available.
            source_id: The ``sr-`` citation.

        Returns:
            The value, with no number and no text.

        Example:
            >>> ReportValue.undefined("Sortino", reason="no downside deviations").is_present
            False
        """
        return cls(
            label=label,
            status=ValueStatus.UNDEFINED,
            reason=reason,
            sample_size=sample_size,
            source_id=source_id,
        )

    @classmethod
    def not_applicable(cls, label: str, *, reason: str, source_id: str = "") -> ReportValue:
        """Build a value the question does not arise for.

        Args:
            label: What the value is called.
            reason: Why the question does not arise.
            source_id: The ``sr-`` citation.

        Returns:
            The value, with no number and no text.

        Example:
            >>> ReportValue.not_applicable("Long exposure", reason="book is flat").is_present
            False
        """
        return cls(
            label=label,
            status=ValueStatus.NOT_APPLICABLE,
            reason=reason,
            source_id=source_id,
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the value as a canonical JSON-ready mapping.

        Returns:
            Every field, schema stamped. An absent number is JSON ``null``, never
            ``0``, and the status beside it says which kind of absence it is.
        """
        return stamp(
            {
                "label": self.label,
                "status": self.value_status.value,
                "number": self.number,
                "text": self.text,
                "unit": self.unit,
                "reason": self.reason,
                "sample_size": self.sample_size,
                "source_id": self.source_id,
                "precision": self.precision,
                "metadata": sorted_mapping(dict(self.metadata)),
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the value as a JSON-ready mapping, digest included."""
        return {**self.to_dict(), "digest": self.digest, "present": self.is_present}

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> ReportValue:
        """Rebuild a value from its canonical mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`.

        Returns:
            The value, with the same digest it had when written.

        Raises:
            ReportSpecError: If the status names no known member.
            InventedValueError: If the stored document disagrees with itself -
                which is exactly the check a hand-edited or foreign document
                needs, and the reason the refusal lives in the constructor rather
                than in a builder.

        Example:
            >>> original = ReportValue.undefined("Sharpe", reason="zero variance")
            >>> ReportValue.from_dict(original.to_dict()) == original
            True
        """
        raw_sample = payload.get("sample_size")
        raw_precision = payload.get("precision")
        return cls(
            label=field_str(payload, "label"),
            status=_status(payload),
            number=field_number(payload, "number"),
            text=field_str(payload, "text"),
            unit=field_str(payload, "unit"),
            reason=field_str(payload, "reason"),
            sample_size=None if raw_sample is None else int(raw_sample),
            source_id=field_str(payload, "source_id"),
            precision=None if raw_precision is None else int(raw_precision),
            metadata=field_mapping(payload, "metadata"),
        )

    def __str__(self) -> str:
        """Return a compact human rendering, absences named rather than blanked."""
        if not self.is_present:
            return f"{self.label}: {self.value_status.value} ({self.reason})"
        shown = self.text if self.number is None else repr(self.number)
        unit = f" {self.unit}" if self.unit else ""
        return f"{self.label}: {shown}{unit}"


def _status(payload: Mapping[str, Any]) -> ValueStatus:
    """Read a value status out of a serialised value.

    Args:
        payload: The document.

    Returns:
        The member.

    Raises:
        ReportSpecError: If the value names no member. Refused rather than
            defaulted: guessing ``DEFINED`` for an unreadable status is precisely
            how an absent number becomes a printed one.
    """
    raw = field_str(payload, "status", default=ValueStatus.DEFINED.value)
    try:
        return ValueStatus(raw)
    except ValueError as error:
        message = "a report value names a status this build does not know"
        raise ReportSpecError(
            message,
            context={"found": raw, "known": [member.value for member in ValueStatus]},
        ) from error
