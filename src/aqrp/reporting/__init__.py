"""Module 028 - Reporting.

**Module 028 presents results; it does not judge them.**

That sentence is the package. Everything below it is a consequence.

Scope
    Deterministic, provenance-preserving presentation of work that has already
    happened: backtest results, performance statistics, validation and robustness
    findings, research records, trades, equity curves, drawdowns, exposures,
    costs and benchmark comparisons. A report is composed from values a caller
    already holds, fingerprinted to an ``rd-`` identifier derived from nothing but
    itself, and rendered to canonical JSON or to Markdown.

What it does
    Keeps a missing number missing. Every displayable value is a
    :class:`~aqrp.reporting.value.ReportValue`, and a value is either present or
    it is ``UNDEFINED`` or ``NOT_APPLICABLE`` with a stated reason - there is no
    path in the module by which an absence acquires a zero. Preserves declared
    order everywhere: sections, blocks, rows, columns and sources render in the
    order the caller supplied, and a multi-row results table can be made to state
    *why* that is the order. Carries provenance as first-class citations, and can
    refuse to publish a report whose blocks cite nothing. Carries warnings and
    limitations **inside the report identity**, so a document with a caveat
    removed is a different document. Round-trips through canonical JSON,
    losslessly.

What it does not do
    It does not rank, score, sort by outcome or select a best, winning or
    recommended anything. It does not declare a result profitable, approve a
    strategy or write a conclusion. It does not compute a metric at render time,
    fit a model, search a parameter space, run a backtest or orchestrate
    research. It does not interpolate, default or forward-fill a value. It does
    not summarise or tag on an author's behalf. And it does not tailor content to
    an audience, because content that varies by reader is content somebody chose
    to withhold.

    Those refusals are enforced by :mod:`aqrp.reporting.guard`, which checks every
    value against its own status, offers a caller a way to require that a results
    table's ordering is explained, verifies that both absence vocabularies still
    have three members, and walks the public surface of **both** this package and
    :mod:`aqrp.charting` for a name that claims a capability it must not have.

Where a judgement belongs
    With whoever produced the result. This layer is downstream of every module
    that could establish that a strategy works, and it holds none of the evidence
    needed to establish it. A verdict written here would be a verdict with no
    author - and it would sit in the artefact people actually read, which is the
    worst place in the platform for an unattributable claim.

Boundary
    Layer: **application**.
    It imports **no application package except** :mod:`aqrp.charting`, which
    Module 028 also owns. Not :mod:`aqrp.statistics`, not :mod:`aqrp.experiments`,
    not :mod:`aqrp.research`, not :mod:`aqrp.knowledge`. Every reference to
    another module's work is an opaque identifier, and every number arrives as a
    value the caller passed in. A reporting layer that could import the statistics
    engine could compute the metric it was supposed to be handed, and no artefact
    would show that it had. The declared dependency on Modules 019 and 022 is
    therefore *conceptual*, realised through identifiers, exactly as Module 022's
    and Module 025's are. See the ``a-report-presents-and-does-not-judge`` and
    ``charting-draws-and-does-not-decide`` boundaries in ``architecture.yaml``
    and ``docs/adr/0040-a-report-presents-and-does-not-judge.md``.

See ``docs/REPORTING.md`` for the full account and ``docs/ROADMAP.md`` for this
module's dependencies, deliverables and completion criteria.
"""

from __future__ import annotations

from aqrp.reporting.block import ReportBlock
from aqrp.reporting.context import DEFAULT_PRECISION, ReportContext
from aqrp.reporting.enums import (
    BlockKind,
    ColumnAlign,
    NoticeSeverity,
    ReportFormat,
    SectionKind,
    ValueStatus,
)
from aqrp.reporting.errors import (
    ForbiddenCapabilityError,
    InventedValueError,
    ReportError,
    ReportProvenanceError,
    ReportRenderError,
    ReportSpecError,
)
from aqrp.reporting.guard import (
    FORBIDDEN_CAPABILITIES,
    FORBIDDEN_NAME_FRAGMENTS,
    GUARDED_PACKAGES,
    JUDGEMENT_LAYER,
    check_order_is_declared,
    check_status_vocabulary_is_complete,
    check_value_is_not_invented,
    verify_no_judgement_surface,
)
from aqrp.reporting.identity import (
    REPORTING_ENGINE_VERSION,
    artifact_identity,
    block_identity,
    content_digest,
    report_identity,
    section_identity,
    source_identity,
    spec_identity,
)
from aqrp.reporting.notices import ReportLimitation, ReportWarning
from aqrp.reporting.panel import MetricPanel
from aqrp.reporting.render import (
    JsonReportRenderer,
    MarkdownReportRenderer,
    ReportRenderer,
)
from aqrp.reporting.report import Report, ReportArtifact, ReportIdentity, ReportSpec
from aqrp.reporting.section import ReportSection
from aqrp.reporting.serialization import REPORT_SCHEMA_VERSION, SUPPORTED_SCHEMA_VERSIONS
from aqrp.reporting.source import ReportSource, SourceKind
from aqrp.reporting.table import TableColumn, TableRow, TableSpec
from aqrp.reporting.value import ReportValue

__all__ = [
    "DEFAULT_PRECISION",
    "FORBIDDEN_CAPABILITIES",
    "FORBIDDEN_NAME_FRAGMENTS",
    "GUARDED_PACKAGES",
    "JUDGEMENT_LAYER",
    "REPORTING_ENGINE_VERSION",
    "REPORT_SCHEMA_VERSION",
    "SUPPORTED_SCHEMA_VERSIONS",
    "BlockKind",
    "ColumnAlign",
    "ForbiddenCapabilityError",
    "InventedValueError",
    "JsonReportRenderer",
    "MarkdownReportRenderer",
    "MetricPanel",
    "NoticeSeverity",
    "Report",
    "ReportArtifact",
    "ReportBlock",
    "ReportContext",
    "ReportError",
    "ReportFormat",
    "ReportIdentity",
    "ReportLimitation",
    "ReportProvenanceError",
    "ReportRenderError",
    "ReportRenderer",
    "ReportSection",
    "ReportSource",
    "ReportSpec",
    "ReportSpecError",
    "ReportValue",
    "ReportWarning",
    "SectionKind",
    "SourceKind",
    "TableColumn",
    "TableRow",
    "TableSpec",
    "ValueStatus",
    "artifact_identity",
    "block_identity",
    "check_order_is_declared",
    "check_status_vocabulary_is_complete",
    "check_value_is_not_invented",
    "content_digest",
    "report_identity",
    "section_identity",
    "source_identity",
    "spec_identity",
    "verify_no_judgement_surface",
]
