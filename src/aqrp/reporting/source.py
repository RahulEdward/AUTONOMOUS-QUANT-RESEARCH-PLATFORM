"""Where everything in a report came from.

:class:`ReportSource` is one citation: what kind of thing produced a number, the
identifier that thing minted, its version, and where inside it to look. A report
is a claim about work that happened elsewhere, and a claim with no citation is a
number a reader has to take on trust.

**Identifiers are opaque here and always will be.** A ``ks-``, an ``xp-``, a run
identifier, a dataset version - this package holds them as strings and never
resolves one, because resolving one would mean importing the layer that produced
it, and a reporting layer that could import the statistics engine could compute
the metric it was supposed to be handed. The cost is stated plainly: **nothing
here can confirm that a cited source exists.** A report citing ``xp-nonexistent``
is composed and rendered without complaint. That check belongs to a caller that
holds both the report and the experiment store, which is the same trade Module
025 makes and for the same reason.

**A missing source stays missing.** There is no placeholder, no "unknown source"
that reads like a real one, and nothing that fabricates a citation from context.
A report with no sources is a report with no sources, and
:attr:`ReportSource.is_verifiable` and the provenance block make that visible
rather than quiet.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.reporting.errors import ReportSpecError
from aqrp.reporting.identity import canonical_payload, source_identity
from aqrp.reporting.serialization import (
    field_mapping,
    field_str,
    require_text,
    sorted_mapping,
    stamp,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["ReportSource", "SourceKind"]


class SourceKind(enum.StrEnum):
    """What sort of thing a reported number came out of.

    Closed, and each member names a producing layer this platform actually has.
    There is no ``OTHER``: a source that fits none of these is one somebody has
    to name, and a catch-all is where attribution goes to die.
    """

    BACKTEST = "backtest"
    """A completed engine run."""

    STATISTICS = "statistics"
    """A Module 019 performance report."""

    VALIDATION = "validation"
    """A Module 018 data-validation result."""

    ROBUSTNESS = "robustness"
    """A Module 020 perturbation study."""

    OPTIMISATION = "optimisation"
    """A Module 021 search ledger. **Cited, never re-run and never re-ranked**;
    the candidates appear in the order the ledger recorded them."""

    EXPERIMENT = "experiment"
    """A Module 022 experiment record."""

    RESEARCH_RUN = "research_run"
    """A Module 023 orchestrated study."""

    MODEL = "model"
    """A Module 024 fitted model."""

    KNOWLEDGE = "knowledge"
    """A Module 025 knowledge version or claim."""

    MEMORY = "memory"
    """A Module 026 memory record."""

    AGENT_SESSION = "agent_session"
    """A Module 027 agent session."""

    DATASET = "dataset"
    """A constructed dataset."""

    DOCUMENT = "document"
    """Something written outside the platform, supplied by the caller."""

    @property
    def is_internal(self) -> bool:
        """Return whether the platform produced this source itself.

        Returns:
            ``False`` for ``DOCUMENT`` and ``True`` for everything else. The
            distinction matters to a reader deciding what can be re-checked
            mechanically: an internal source has an identifier somebody can look
            up, and an external one has a citation somebody has to go and read.

        Example:
            >>> SourceKind.BACKTEST.is_internal
            True
            >>> SourceKind.DOCUMENT.is_internal
            False
        """
        return self is not SourceKind.DOCUMENT


@dataclass(frozen=True, slots=True, kw_only=True)
class ReportSource:
    """One citation: what produced a number, and where to look.

    Attributes:
        kind: What sort of thing it is.
        reference_id: The identifier the producing module minted. Required, and
            opaque - never parsed, never resolved.
        reference_version: Its version, where one is recorded. Distinct from the
            identifier: re-running a study on corrected data produces the same
            experiment and a different version, and a reader three years later
            needs to know which was cited.
        locator: The section, metric, fold or page within it.
        title: A human name for the source, in the caller's words.
        fingerprint: A content fingerprint of the source, where the producing
            module supplied one. Recorded so a reader can ask whether the source
            still says what it said when it was cited.
        metadata: Structured metadata. Not in the identity.

    Raises:
        ReportSpecError: If the reference identifier is blank, or the metadata is
            not canonically serialisable.

    Example:
        >>> source = ReportSource(
        ...     kind=SourceKind.STATISTICS, reference_id="xp-118", locator="summary"
        ... )
        >>> source.source_id.startswith("sr-")
        True
        >>> source.is_verifiable
        False
    """

    kind: SourceKind
    reference_id: str
    reference_version: str = ""
    locator: str = ""
    title: str = ""
    fingerprint: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse a citation that points at nothing.

        Raises:
            ReportSpecError: If the reference identifier is blank, or the
                metadata cannot be canonically serialised. A blank identifier
                stored now is an unattributable number discovered by whoever
                audits the report later.
        """
        object.__setattr__(
            self,
            "reference_id",
            require_text(self.reference_id, field="reference_id", subject="a report source"),
        )
        canonical_payload(dict(self.metadata), field="source.metadata")

    @property
    def source_id(self) -> str:
        """Return this citation's deterministic identifier.

        Returns:
            The identifier under the ``sr-`` prefix, over the kind, the
            reference, its version and the locator. The title, the fingerprint
            and the metadata annotate the citation and are excluded: two reports
            citing the same fold of the same run cited the same source, whatever
            each called it.
        """
        return source_identity(
            kind=self.kind.value,
            reference_id=self.reference_id,
            reference_version=self.reference_version,
            locator=self.locator,
        )

    @property
    def is_verifiable(self) -> bool:
        """Return whether this citation carries a fingerprint to check against.

        Returns:
            Whether a content fingerprint was supplied. **Not a claim that the
            source is correct** - only that a later reader has something to
            compare, rather than an identifier they must assume still means what
            it meant.

        Example:
            >>> ReportSource(
            ...     kind=SourceKind.BACKTEST, reference_id="r-1", fingerprint="abc"
            ... ).is_verifiable
            True
        """
        return bool(self.fingerprint)

    def to_dict(self) -> dict[str, Any]:
        """Return the citation as a canonical JSON-ready mapping."""
        return stamp(
            {
                "kind": self.kind.value,
                "reference_id": self.reference_id,
                "reference_version": self.reference_version,
                "locator": self.locator,
                "title": self.title,
                "fingerprint": self.fingerprint,
                "metadata": sorted_mapping(dict(self.metadata)),
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the citation as a JSON-ready mapping, derived values included."""
        return {
            **self.to_dict(),
            "source_id": self.source_id,
            "internal": self.kind.is_internal,
            "verifiable": self.is_verifiable,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> ReportSource:
        """Rebuild a citation from its canonical mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`.

        Returns:
            The citation, with the same ``sr-`` identifier it had when written.

        Raises:
            ReportSpecError: If the kind names no known member, or the reference
                is blank.

        Example:
            >>> original = ReportSource(kind=SourceKind.MEMORY, reference_id="mi-4")
            >>> ReportSource.from_dict(original.to_dict()) == original
            True
        """
        raw = field_str(payload, "kind")
        try:
            kind = SourceKind(raw)
        except ValueError as error:
            message = "a report source names a kind this build does not know"
            raise ReportSpecError(
                message,
                context={"found": raw, "known": [member.value for member in SourceKind]},
            ) from error
        return cls(
            kind=kind,
            reference_id=field_str(payload, "reference_id"),
            reference_version=field_str(payload, "reference_version"),
            locator=field_str(payload, "locator"),
            title=field_str(payload, "title"),
            fingerprint=field_str(payload, "fingerprint"),
            metadata=field_mapping(payload, "metadata"),
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        suffix = f"#{self.locator}" if self.locator else ""
        return f"{self.kind.value}:{self.reference_id}{suffix}"
