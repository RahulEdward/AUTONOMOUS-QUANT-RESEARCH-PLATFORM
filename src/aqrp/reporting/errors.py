"""Typed failures the reporting layer raises.

Five kinds, separated because the correct response to each differs.

**A report object cannot be built.** :class:`ReportSpecError`, raised at
construction: a section with no title, a block claiming to be a table and
carrying a chart, a row whose cell count does not match the columns, metadata
JSON cannot represent. Raised where the value is built rather than where it is
rendered, because a malformed report discovered at render time has already been
fingerprinted.

**A value was invented.** :class:`InventedValueError`. Raised when something tries
to give a number to a value whose status says it has none, or to omit the reason
from a value that has none. Its own type because it is the one failure this
module exists to prevent: an undefined Sharpe ratio printed as ``0.00`` is a
result the report made up, and no reader downstream can tell.

**Provenance is missing.** :class:`ReportProvenanceError`. A block citing no
source when the report requires one, an artefact whose report identity does not
match the document it holds. Its own type because the remedy is different -
somebody has to go and find where the number came from, and the report cannot be
completed until they do.

**A renderer cannot produce output.** :class:`ReportRenderError`. A format the
renderer does not implement, a block kind it cannot express. Never raised for
presentational preference.

**Something asked this layer to decide.** :class:`ForbiddenCapabilityError`.
Raised by :mod:`aqrp.reporting.guard` when a public name in this package or in
:mod:`aqrp.charting` claims a capability Module 028 must not have - ranking
results, selecting a winner, scoring a strategy, recommending one. An
architecture violation rather than a programming mistake.
"""

from __future__ import annotations

from aqrp.core.errors import PlatformError

__all__ = [
    "ForbiddenCapabilityError",
    "InventedValueError",
    "ReportError",
    "ReportProvenanceError",
    "ReportRenderError",
    "ReportSpecError",
]


class ReportError(PlatformError):
    """Base class for every failure originating in the reporting layer."""


class ReportSpecError(ReportError):
    """A report object cannot be built from what was supplied.

    A blank title, a block whose payload does not match its kind, a table row
    with the wrong number of cells, duplicate column keys, metadata containing
    something JSON cannot represent. Raised at construction so that a malformed
    document never reaches a digest.
    """


class InventedValueError(ReportError):
    """Something tried to give a value to an absence, or hide one.

    Three situations reach here, and they share a type because they share a
    remedy - say what is actually known:

    * A value whose status is ``UNDEFINED`` or ``NOT_APPLICABLE`` carrying a
      number or text anyway. The status is the claim; the number contradicts it.
    * A value whose status is ``DEFINED`` carrying neither a number nor text.
    * An absent value with no reason. "We could not compute this" is only useful
      to a later reader if it says why.

    This is the failure the module exists to prevent. Every other error here is a
    malformed document; this one is a document that would look perfectly correct
    and assert something nobody measured.
    """


class ReportProvenanceError(ReportError):
    """A report cannot say where something came from.

    A block that cites no source in a report that requires citation, or an
    artefact whose stated report identity disagrees with the document it carries.
    Kept apart from :class:`ReportSpecError` because the document is well-formed
    and its attribution is not: somebody has to go and find the origin, and until
    they do the report is not finishable.
    """


class ReportRenderError(ReportError):
    """A renderer cannot produce output for this document.

    An output format the renderer does not implement, or a block kind it cannot
    express. **Never raised because a report would read badly** - that would be
    an editorial judgement, and a layer that made one would be deciding what a
    reader should see.
    """


class ForbiddenCapabilityError(ReportError):
    """A public name claims a capability Module 028 must not have.

    Ranking results, selecting a best or winning candidate, scoring a strategy,
    recommending one, declaring something profitable. An architecture violation
    rather than a programming mistake, which is why it has its own type and why
    the message names the layer the judgement belongs to.
    """
