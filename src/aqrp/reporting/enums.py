"""The closed vocabularies a report is written in.

Six enumerations. Each names a distinction a reader has to be able to make from
the stored document alone, years later, with nobody left to ask.

**The three-state value vocabulary is the important one.**
:class:`ValueStatus` carries ``DEFINED``, ``UNDEFINED`` and ``NOT_APPLICABLE`` -
the same three Module 019 attaches to every metric it computes. A reporting layer
that collapsed them would undo the most careful thing the statistics layer does:
an undefined Sharpe ratio and a Sharpe ratio of zero are opposite claims, and once
one is printed as the other no reader can recover the difference.

The members are mirrored rather than imported because this package imports no
application package - see the boundary note in :mod:`aqrp.reporting`. The mirror is
the only one in the module, it is exact, and
:func:`aqrp.reporting.guard.check_status_vocabulary_is_complete` fails if it ever
stops being exact.

**Four absences are deliberate.**

*There is no ``SUMMARY`` block that writes itself.* :class:`BlockKind` has
``TEXT``, and the text is the caller's. Automatic summarisation would put a
sentence a reader will quote into the layer nobody audits.

*There is no ``RANK`` column and no ``BEST`` row.* :class:`ColumnAlign` positions
text; it does not order it. Nothing in this package sorts rows.

*There is no ``VERDICT``, ``PASS`` or ``PROFITABLE`` severity.*
:class:`NoticeSeverity` grades how loudly a caveat is displayed, not whether a
result is good.

*There is no ``PDF`` or ``HTML`` format yet.* :class:`ReportFormat` offers the two
a deterministic layer can guarantee byte-for-byte; the rest are recorded as
deferred in ``docs/REPORTING.md`` rather than half-built.
"""

from __future__ import annotations

import enum

__all__ = [
    "BlockKind",
    "ColumnAlign",
    "NoticeSeverity",
    "ReportFormat",
    "SectionKind",
    "ValueStatus",
]


class ValueStatus(enum.StrEnum):
    """Whether a reported value exists, and if not, which kind of absence.

    Mirrors ``aqrp.statistics.MetricStatus`` exactly. The mirror exists because
    this package imports no application package and must still carry the
    distinction all the way to the rendered page.
    """

    DEFINED = "defined"
    """There is a value. Exactly one of a number or a text is present."""

    UNDEFINED = "undefined"
    """The value could not be computed - a zero denominator, a zero variance, too
    few observations. A reason is **required**, because "undefined" without one
    is indistinguishable from a bug."""

    NOT_APPLICABLE = "not_applicable"
    """The question does not arise for this subject - a long-only metric on a
    market-neutral book, a per-trade statistic where there were no trades. A
    reason is required here too, and the two absences stay apart: "we could not
    work it out" and "there was nothing to work out" are different answers and a
    reader acts differently on each."""

    @property
    def is_present(self) -> bool:
        """Return whether a value accompanies this status.

        Returns:
            ``True`` only for ``DEFINED``. Checked at construction, so a value
            that carries a number while claiming to have none never gets built.

        Example:
            >>> ValueStatus.DEFINED.is_present
            True
            >>> ValueStatus.NOT_APPLICABLE.is_present
            False
        """
        return self is ValueStatus.DEFINED

    @property
    def needs_reason(self) -> bool:
        """Return whether this status must be accompanied by an explanation.

        Returns:
            ``True`` for both absences. An absent number with no stated reason is
            the single most common way a report loses information: six months
            later nobody can tell whether the metric was inapplicable, the data
            was short, or something threw.

        Example:
            >>> ValueStatus.UNDEFINED.needs_reason
            True
            >>> ValueStatus.DEFINED.needs_reason
            False
        """
        return self is not ValueStatus.DEFINED


class BlockKind(enum.StrEnum):
    """What a single unit of report content holds.

    A block carries exactly one payload, and its kind says which. Closed
    deliberately: a renderer that met a kind it did not know would have to guess,
    and a guessed rendering of a number is a number displayed wrongly.
    """

    TEXT = "text"
    """Prose the caller wrote. **Never generated here.**"""

    METRIC_PANEL = "metric_panel"
    """A group of named values, each with its status."""

    TABLE = "table"
    """Columns and rows, in the order supplied."""

    CHART = "chart"
    """A :class:`~aqrp.charting.spec.ChartSpec`, referenced by identity and
    carried whole."""

    KEY_VALUE = "key_value"
    """Flat configuration or manifest facts - a run identifier, a dataset
    version, a seed."""

    WARNINGS = "warnings"
    """The caveats attached to this report."""

    LIMITATIONS = "limitations"
    """The stated boundaries on what this report can support."""

    PROVENANCE = "provenance"
    """Where everything in the report came from, as sources and identifiers."""


class SectionKind(enum.StrEnum):
    """What a section of a report is for.

    A hint for renderers and for a reader scanning a table of contents. It
    carries no structural rule, and in particular no ordering: a report is
    rendered in the order its sections were declared, whatever their kinds.
    """

    OVERVIEW = "overview"
    """What this report is about and what produced it."""

    PERFORMANCE = "performance"
    """Measured outcomes - returns, statistics, equity, drawdown."""

    RISK = "risk"
    """Exposure, concentration, and the measured shape of the downside."""

    COSTS = "costs"
    """What the trading cost, as modelled."""

    VALIDATION = "validation"
    """What Modules 018-020 reported about the result's credibility."""

    RESEARCH = "research"
    """The study record - what was planned, what ran, what was concluded by
    whoever concluded it."""

    APPENDIX = "appendix"
    """Configuration, provenance, warnings, limitations, raw manifests."""


class ColumnAlign(enum.StrEnum):
    """How a table column's cells are positioned.

    Presentation only. It positions text within a cell and says nothing about
    ordering, importance or magnitude.
    """

    LEFT = "left"
    """Conventional for labels and identifiers."""

    RIGHT = "right"
    """Conventional for numbers, so digits line up by place value."""

    CENTRE = "centre"
    """For short categorical markers."""


class NoticeSeverity(enum.StrEnum):
    """How prominently a caveat is displayed.

    Three members, and none of them is a verdict about a result. This grades the
    *notice*, not the research: a ``BLOCKING`` notice means the report is
    incomplete, never that a strategy is bad.
    """

    INFORMATION = "information"
    """Worth knowing - a convention, a rounding, a default that applied."""

    CAUTION = "caution"
    """Something that changes how the numbers should be read - a short sample, a
    partial period, a metric computed on a subset."""

    BLOCKING = "blocking"
    """The report is incomplete or internally inconsistent, and says so rather
    than presenting itself as whole. **Nothing here refuses to render a report
    that carries one** - hiding an incomplete report is how the incompleteness
    gets lost."""


class ReportFormat(enum.StrEnum):
    """The form a renderer emits.

    Only the two that can be promised byte-identical for the same document. See
    ``docs/REPORTING.md`` for why HTML and PDF are deferred rather than
    half-built.
    """

    JSON = "json"
    """The document as canonical JSON. The reference output: it is the report,
    losslessly, and any other renderer can be checked against it."""

    MARKDOWN = "markdown"
    """Human-readable text. Deterministic because every number is formatted by an
    explicit rule from :class:`~aqrp.reporting.context.ReportContext`, with no
    locale involved."""
