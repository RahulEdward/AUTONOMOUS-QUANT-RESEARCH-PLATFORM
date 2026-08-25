"""Which report this is, derived from its content alone.

Every identifier in this package is a digest of the thing it names, and nothing
else goes in. Module 028's contract states the rule directly: *stable report and
chart identities derived only from their inputs; no clock, randomness, process
ID, hostname, or environment-dependent identity.*

A report is the artefact a decision gets justified by, sometimes years after
whoever ran the study has left. So the property that matters is this: the same
inputs produce the same ``rd-``, on any machine, in any year. "Is this the report
the committee saw?" becomes a string comparison rather than a reading exercise,
and a report regenerated from an archived result can be shown to be the same
report rather than merely a similar one.

**Six registers.**

``ReportId`` - "which report?" The title, every section identifier in order, the
sources and the declared context. Prefix ``rd-``.

``ReportSectionId`` - "which part?" The title, the kind, every block identifier in
order and every subsection identifier in order. Prefix ``sn-``.

``ReportBlockId`` - "which unit of content?" The kind and a digest of its single
payload. Prefix ``bk-``.

``ReportSourceId`` - "where did this come from?" The kind, the external
identifier, its version and the locator. Prefix ``sr-``.

``ReportArtifactId`` - "which rendered file?" The report, the format and a digest
of the emitted bytes. Prefix ``at-``.

``ReportSpecId`` - "which request?" The composed declaration, before any
rendering. Prefix ``sp-``.

**Order is inside every identity.** Sections, blocks, rows, columns and sources
are all hashed as sequences rather than sets. Two reports differing only in the
order of two sections are two reports - a reader reaches a different conclusion
from a different order - and an identity that sorted them would call them one.
That is also what makes "this layer never re-orders results" checkable: if it
did, the identity would move.

**The generation instant is metadata and identity nowhere.** A report carries
``generated_at`` because a reader wants to know how old it is, and a query can
filter on it. It reaches no digest, so a report regenerated tomorrow from
yesterday's inputs has yesterday's identifier - which is the point.

**Nothing here is a new primitive.** ``canonical_json`` and ``hash_value`` are
Module 002's, and the prefixed-digest discipline is Modules 022, 025 and 026's.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from aqrp.core.errors import SerializationError
from aqrp.reporting.errors import ReportSpecError
from aqrp.utils.hashing import canonical_json, hash_value

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

__all__ = [
    "ARTIFACT_ID_PREFIX",
    "BLOCK_ID_PREFIX",
    "REPORTING_ENGINE_VERSION",
    "REPORT_ID_PREFIX",
    "SECTION_ID_PREFIX",
    "SOURCE_ID_PREFIX",
    "SPEC_ID_PREFIX",
    "artifact_identity",
    "block_identity",
    "canonical_payload",
    "content_digest",
    "report_identity",
    "section_identity",
    "source_identity",
    "spec_identity",
]

#: The reporting layer's own version. Bumped when a change here could alter the
#: identifier an unchanged report derives. It is inside every identifier, so a
#: report composed by a different build is never silently mistaken for one
#: composed by this one.
REPORTING_ENGINE_VERSION: Final[str] = "1.0.0"

#: Prefix on every report identifier.
REPORT_ID_PREFIX: Final[str] = "rd-"

#: Prefix on every report specification identifier.
SPEC_ID_PREFIX: Final[str] = "sp-"

#: Prefix on every section identifier.
SECTION_ID_PREFIX: Final[str] = "sn-"

#: Prefix on every block identifier.
BLOCK_ID_PREFIX: Final[str] = "bk-"

#: Prefix on every source identifier.
SOURCE_ID_PREFIX: Final[str] = "sr-"

#: Prefix on every rendered artefact identifier.
ARTIFACT_ID_PREFIX: Final[str] = "at-"


def canonical_payload(value: Any, *, field: str = "payload") -> Any:
    """Return a value proven to be canonically serialisable.

    Every payload this package fingerprints passes through here first. The check
    is a real serialisation rather than a type inspection, because the failure it
    prevents is subtle: an object JSON cannot represent would otherwise be
    rendered by its ``repr``, which frequently embeds a memory address, which
    would make the identifier depend on where the object happened to live in RAM.
    That report would look perfectly normal and would never reproduce.

    Args:
        value: The candidate payload.
        field: Name used in the error message.

    Returns:
        The value, unchanged. Nothing is coerced.

    Raises:
        ReportSpecError: If the value cannot be canonically serialised.

    Example:
        >>> canonical_payload({"seed": 7})
        {'seed': 7}
    """
    try:
        canonical_json(value)
    except (SerializationError, TypeError, ValueError) as error:
        message = "a report field must be canonically serialisable data"
        raise ReportSpecError(
            message, context={"field": field, "found": type(value).__name__}
        ) from error
    return value


def content_digest(payload: Any, *, field: str = "content") -> str:
    """Return the digest of a canonical payload.

    Args:
        payload: The value to fingerprint.
        field: Name used in the error message.

    Returns:
        The digest, unprefixed.

    Raises:
        ReportSpecError: If the payload cannot be canonically serialised.

    Example:
        >>> content_digest({"a": 1}) == content_digest({"a": 1})
        True
    """
    return hash_value(canonical_payload(payload, field=field))


def _digest(prefix: str, payload: Mapping[str, Any]) -> str:
    """Return a prefixed digest over a payload, engine version included.

    Args:
        prefix: The register's prefix.
        payload: The identity-bearing mapping.

    Returns:
        The identifier.
    """
    return f"{prefix}{hash_value({'engine': REPORTING_ENGINE_VERSION, **payload})}"


def source_identity(
    *,
    kind: str,
    reference_id: str,
    reference_version: str = "",
    locator: str = "",
) -> str:
    """Return the identifier of one cited source.

    Args:
        kind: What sort of thing it is, as a value.
        reference_id: The identifier the producing module minted - a run, an
            experiment, a dataset. Opaque here.
        reference_version: Its version, where one is recorded.
        locator: The section, metric or fold within it.

    Returns:
        The identifier under the ``sr-`` prefix.

    Example:
        >>> source_identity(kind="experiment", reference_id="xp-1").startswith("sr-")
        True
    """
    return _digest(
        SOURCE_ID_PREFIX,
        {
            "kind": kind,
            "reference": reference_id,
            "version": reference_version,
            "locator": locator,
        },
    )


def block_identity(*, kind: str, payload_digest: str, title: str = "") -> str:
    """Return the identifier of one block of report content.

    Args:
        kind: The member of :class:`~aqrp.reporting.enums.BlockKind`, as a value.
        payload_digest: The digest of the block's single payload.
        title: The block heading, where one is given.

    Returns:
        The identifier under the ``bk-`` prefix.

    Example:
        >>> block_identity(kind="text", payload_digest="d").startswith("bk-")
        True
    """
    return _digest(BLOCK_ID_PREFIX, {"kind": kind, "payload": payload_digest, "title": title})


def section_identity(
    *,
    title: str,
    kind: str,
    block_ids: Sequence[str],
    subsection_ids: Sequence[str] = (),
) -> str:
    """Return the identifier of one report section.

    Args:
        title: The section heading.
        kind: The member of :class:`~aqrp.reporting.enums.SectionKind`, as a
            value.
        block_ids: The ``bk-`` identifiers, **in the order they are rendered**.
        subsection_ids: The ``sn-`` identifiers of nested sections, in order.

    Returns:
        The identifier under the ``sn-`` prefix. Both sequences keep their order.

    Example:
        >>> section_identity(title="Overview", kind="overview", block_ids=["bk-1"]).startswith(
        ...     "sn-"
        ... )
        True
    """
    return _digest(
        SECTION_ID_PREFIX,
        {
            "title": title,
            "kind": kind,
            "blocks": list(block_ids),
            "subsections": list(subsection_ids),
        },
    )


def spec_identity(
    *,
    title: str,
    subtitle: str,
    section_ids: Sequence[str],
    source_ids: Sequence[str],
    warning_digests: Sequence[str] = (),
    limitation_digests: Sequence[str] = (),
) -> str:
    """Return the identifier of one report specification.

    Args:
        title: The report title.
        subtitle: The subtitle, where one is given.
        section_ids: The ``sn-`` identifiers, in rendered order.
        source_ids: The ``sr-`` identifiers, in declared order.
        warning_digests: Digests of the attached warnings, in order.
        limitation_digests: Digests of the attached limitations, in order.

    Returns:
        The identifier under the ``sp-`` prefix.

        The warnings and limitations are **inside** the identity, deliberately. A
        report and the same report with a caveat removed are not the same
        document, and an identity that ignored the caveats would let one be
        substituted for the other without the substitution showing.
    """
    return _digest(
        SPEC_ID_PREFIX,
        {
            "title": title,
            "subtitle": subtitle,
            "sections": list(section_ids),
            "sources": list(source_ids),
            "warnings": list(warning_digests),
            "limitations": list(limitation_digests),
        },
    )


def report_identity(*, spec_id: str, context_digest: str) -> str:
    """Return the identifier of one composed report.

    Args:
        spec_id: The ``sp-`` identifier of the specification.
        context_digest: The digest of the rendering context.

    Returns:
        The identifier under the ``rd-`` prefix.

        The context is inside it because the context changes what a reader sees -
        a report rendered to three decimal places and the same one rendered to
        one are different documents, and the difference matters when somebody
        quotes a number out of it. The generation instant is **not** inside it, so
        regenerating a report from unchanged inputs reproduces its identifier.

    Example:
        >>> report_identity(spec_id="sp-1", context_digest="d").startswith("rd-")
        True
    """
    return _digest(REPORT_ID_PREFIX, {"spec": spec_id, "context": context_digest})


def artifact_identity(*, report_id: str, report_format: str, content_digest_: str) -> str:
    """Return the identifier of one rendered artefact.

    Args:
        report_id: The ``rd-`` identifier of the report rendered.
        report_format: The output format, as a value.
        content_digest_: The digest of the emitted bytes.

    Returns:
        The identifier under the ``at-`` prefix.

        Distinct from the report identity on purpose. The report identity says
        *what was composed* and survives a renderer improvement; the artefact
        identity says *what came out* and does not. A caller archiving a file
        wants both, so that "the renderer changed" and "the report changed" stay
        distinguishable.

    Example:
        >>> artifact_identity(
        ...     report_id="rd-1", report_format="json", content_digest_="d"
        ... ).startswith("at-")
        True
    """
    return _digest(
        ARTIFACT_ID_PREFIX,
        {"report": report_id, "format": report_format, "content": content_digest_},
    )
