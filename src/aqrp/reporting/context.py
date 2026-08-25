"""The rendering decisions a caller makes, recorded rather than assumed.

:class:`ReportContext` holds the handful of choices that change what a reader
sees without changing what the report says: how many decimal places a number is
shown to, what stands in place of a value that has none, whether the provenance
appendix is included.

**Every one of them is inside the report identity.** A report rendered to three
decimal places and the same report rendered to one are different documents,
because somebody will quote a number out of one of them. Putting the context in
the ``rd-`` identifier means the two cannot be confused, and means "which
settings produced this?" is answerable from the artefact.

**There is no locale.** Not a language, not a thousands separator, not a date
format, not a currency symbol. Locale-dependent formatting is the classic way a
deterministic pipeline stops being deterministic: the same report renders
``1,234.5`` on one machine and ``1.234,5`` on another, the bytes differ, the
digest differs, and nobody can tell whether the numbers changed. Numbers are
formatted by an explicit rule here and dates are ISO-8601 UTC everywhere. A
caller who needs localised output localises downstream, where the
non-determinism is visible and owned.

**The absent-value placeholders are configurable and are never blank by
default.** ``UNDEFINED`` renders as ``"undefined"`` and ``NOT_APPLICABLE`` as
``"n/a"``, not as an empty cell. An empty cell in a table of numbers reads as an
oversight; a word reads as a statement, which is what it is.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.reporting.enums import ValueStatus
from aqrp.reporting.errors import ReportSpecError
from aqrp.reporting.identity import canonical_payload, content_digest
from aqrp.reporting.serialization import field_mapping, field_str, sorted_mapping, stamp

if TYPE_CHECKING:
    from collections.abc import Mapping

    from aqrp.reporting.value import ReportValue

__all__ = ["DEFAULT_PRECISION", "ReportContext"]

#: Decimal places a number is shown to when neither the value nor the context
#: says otherwise. Six, because a ratio quoted to two places loses information a
#: reader may need and a report is not a dashboard.
DEFAULT_PRECISION: int = 6


@dataclass(frozen=True, slots=True, kw_only=True)
class ReportContext:
    """How a report is rendered, as choices somebody made.

    Attributes:
        precision: Decimal places for a number with no per-value override.
        undefined_text: What stands in place of an ``UNDEFINED`` value.
        not_applicable_text: What stands in place of a ``NOT_APPLICABLE`` value.
        show_reasons: Whether an absent value's reason is rendered beside it.
            Defaults to ``True``, because "undefined" without a reason is the
            thing a reader cannot act on.
        show_sample_sizes: Whether a value's observation count is rendered.
        include_provenance: Whether the renderer emits the provenance appendix.
        include_warnings: Whether warnings are rendered. Turning this off does
            **not** remove them from the document or from its identity - they are
            still in the JSON, and the identity still covers them. A reader
            comparing two renderings can see that one omitted them.
        audience: A free-text note about who this rendering is for. Recorded, and
            it changes nothing: this layer does not tailor content to an
            audience, because content that varies by reader is content somebody
            chose to withhold.
        metadata: Structured metadata. Not in the digest.

    Raises:
        ReportSpecError: If the precision is negative or implausibly large, or
            the metadata is not canonically serialisable.

    Example:
        >>> from aqrp.reporting.value import ReportValue
        >>> context = ReportContext(precision=3)
        >>> context.format_number(1.23456)
        '1.235'
        >>> context.format_value(ReportValue.undefined("Sharpe", reason="zero variance"))
        'undefined (zero variance)'
    """

    precision: int = DEFAULT_PRECISION
    undefined_text: str = "undefined"
    not_applicable_text: str = "n/a"
    show_reasons: bool = True
    show_sample_sizes: bool = False
    include_provenance: bool = True
    include_warnings: bool = True
    audience: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse a precision that cannot be rendered meaningfully.

        Raises:
            ReportSpecError: If the precision is negative, or exceeds 15 - beyond
                which a double carries no information and the extra digits are
                an artefact of binary representation being printed as though it
                were measurement.
        """
        maximum = 15
        if self.precision < 0 or self.precision > maximum:
            message = "a report precision must be between 0 and 15 decimal places"
            raise ReportSpecError(
                message, context={"precision": self.precision, "maximum": maximum}
            )
        canonical_payload(dict(self.metadata), field="context.metadata")

    @property
    def digest(self) -> str:
        """Return this context's fingerprint.

        Returns:
            A digest over every rendering choice. Carried into the ``rd-``
            identifier, so two renderings under different settings are two
            reports.
        """
        return content_digest(
            {
                "precision": self.precision,
                "undefined_text": self.undefined_text,
                "not_applicable_text": self.not_applicable_text,
                "show_reasons": self.show_reasons,
                "show_sample_sizes": self.show_sample_sizes,
                "include_provenance": self.include_provenance,
                "include_warnings": self.include_warnings,
                "audience": self.audience,
            },
            field="context",
        )

    def format_number(self, number: float, *, precision: int | None = None) -> str:
        """Format one number, identically on every machine.

        Args:
            number: The value.
            precision: A per-value override.

        Returns:
            Fixed-point text with the stated number of decimal places. No
            thousands separator, no locale, no scientific notation, no rounding
            mode surprises - ``format`` with an explicit precision, which is
            defined behaviour in the language rather than in the environment.

        Example:
            >>> ReportContext().format_number(1.5, precision=2)
            '1.50'
            >>> ReportContext(precision=0).format_number(1.5)
            '2'
        """
        places = self.precision if precision is None else precision
        return f"{number:.{places}f}"

    def format_value(self, value: ReportValue) -> str:
        """Format one reported value, absences named rather than blanked.

        Args:
            value: The value to render.

        Returns:
            The number or text for a defined value, and for an absent one the
            configured placeholder - **never an empty string and never a zero**.
            The reason follows in parentheses when :attr:`show_reasons` is set,
            and the sample size when :attr:`show_sample_sizes` is.

        Example:
            >>> from aqrp.reporting.value import ReportValue
            >>> context = ReportContext(precision=2, show_sample_sizes=True)
            >>> context.format_value(ReportValue(label="x", number=1.0, sample_size=30))
            '1.00 (n=30)'
            >>> context.format_value(ReportValue.not_applicable("y", reason="book is flat"))
            'n/a (book is flat)'
        """
        if value.is_present:
            shown = (
                value.text
                if value.number is None
                else self.format_number(value.number, precision=value.precision)
            )
        else:
            shown = (
                self.undefined_text
                if value.value_status is ValueStatus.UNDEFINED
                else self.not_applicable_text
            )
        parts = [shown]
        if not value.is_present and self.show_reasons and value.reason:
            parts.append(f"({value.reason})")
        if self.show_sample_sizes and value.sample_size is not None:
            parts.append(f"(n={value.sample_size})")
        return " ".join(parts)

    def to_dict(self) -> dict[str, Any]:
        """Return the context as a canonical JSON-ready mapping."""
        return stamp(
            {
                "precision": self.precision,
                "undefined_text": self.undefined_text,
                "not_applicable_text": self.not_applicable_text,
                "show_reasons": self.show_reasons,
                "show_sample_sizes": self.show_sample_sizes,
                "include_provenance": self.include_provenance,
                "include_warnings": self.include_warnings,
                "audience": self.audience,
                "metadata": sorted_mapping(dict(self.metadata)),
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the context as a JSON-ready mapping, digest included."""
        return {**self.to_dict(), "digest": self.digest}

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> ReportContext:
        """Rebuild a context from its canonical mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`.

        Returns:
            The context, with the same digest it had when written.

        Example:
            >>> original = ReportContext(precision=2, audience="risk committee")
            >>> ReportContext.from_dict(original.to_dict()) == original
            True
        """
        return cls(
            precision=int(payload.get("precision", DEFAULT_PRECISION)),
            undefined_text=field_str(payload, "undefined_text", default="undefined"),
            not_applicable_text=field_str(payload, "not_applicable_text", default="n/a"),
            show_reasons=bool(payload.get("show_reasons", True)),
            show_sample_sizes=bool(payload.get("show_sample_sizes", False)),
            include_provenance=bool(payload.get("include_provenance", True)),
            include_warnings=bool(payload.get("include_warnings", True)),
            audience=field_str(payload, "audience"),
            metadata=field_mapping(payload, "metadata"),
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"context(precision={self.precision})"
