"""The five statement shapes §5 names that are not claims.

§5 of the revised contract lists explicit immutable types for an observation, a
definition, a finding, a method and a limitation, and forbids a generic
``AnyKnowledge`` or ``Other`` escape hatch. Module 025 keeps the five kinds apart
in :class:`~aqrp.knowledge.enums.KnowledgeType` and then stores each one's content
as a free mapping, so the *kind* was checked and the *shape* was not - a
``DEFINITION`` whose content was ``{"note": "tbd"}`` went in without complaint.

Each record here fixes one shape. They are deliberately small: a handful of named
fields, each of which a reader years later would otherwise have to hope somebody
thought to include. What they are *not* is a second archive. Like
:class:`~aqrp.knowledge.claim.KnowledgeClaim`, each renders to a namespaced
content mapping and wraps into a :class:`~aqrp.knowledge.item.KnowledgeVersion`
through :meth:`~KnowledgeStatement.as_version`, so versioning, immutability,
provenance, snapshots, the relation graph, both stores and the whole query surface
are the ones Module 025 shipped.

**Every one of them is inert.** None validates the truth of what it holds, derives
a field from another, or fills a blank. A :class:`KnowledgeFinding` with no
evidence is a finding with no evidence, stored and visible as such, because the
alternative - refusing it, or quietly attaching something - loses the fact that
somebody wrote a finding down without support.

The remaining §5 names map onto records that already exist and are not duplicated
here: ``KnowledgeItem``, ``KnowledgeEvidence``, ``KnowledgeSource``,
``KnowledgeVersion``, ``KnowledgeSnapshot``, ``KnowledgeRelation`` and
``KnowledgeProvenance`` are Module 025's, ``KnowledgeCitation`` is
:class:`~aqrp.knowledge.source.KnowledgeReference`, and ``KnowledgeClaim`` and
``KnowledgeCounterEvidence`` have their own modules. The mapping is recorded in
``docs/adr/0039-the-knowledge-base-gains-a-claim-model.md``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, ClassVar

from aqrp.knowledge.enums import KnowledgeAssurance, KnowledgeType
from aqrp.knowledge.errors import KnowledgeSpecError
from aqrp.knowledge.identity import canonical_payload
from aqrp.knowledge.item import KnowledgeItem, KnowledgeVersion
from aqrp.knowledge.provenance import KnowledgeProvenance
from aqrp.knowledge.serialization import (
    field_mapping,
    field_str,
    field_tuple,
    require_text,
    sorted_mapping,
    stamp,
)
from aqrp.knowledge.validity import TemporalValidity

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

__all__ = [
    "KnowledgeDefinition",
    "KnowledgeFinding",
    "KnowledgeLimitation",
    "KnowledgeMethod",
    "KnowledgeObservation",
    "KnowledgeStatement",
]


class KnowledgeStatement:
    """The seam every statement shape shares with Module 025's storage.

    Not a dataclass and not instantiable on its own - it carries no fields. Each
    subclass declares ``CONTENT_KEY`` and ``KNOWLEDGE_TYPE``, a :attr:`label` and
    a payload, and inherits the four methods that make it storable. Written once
    because five copies of "render to content, wrap in a version" would be five
    places for the content key to drift.
    """

    #: The key this shape occupies inside a version's ``content`` mapping.
    #: Namespaced per shape, so two statements can never overwrite one another.
    CONTENT_KEY: ClassVar[str] = ""

    #: The kind of knowledge this shape always is.
    KNOWLEDGE_TYPE: ClassVar[KnowledgeType]

    @property
    def label(self) -> str:
        """Return the human label the knowledge item is filed under.

        Returns:
            The subclass's label.

        Raises:
            NotImplementedError: On the base class.
        """
        raise NotImplementedError

    def _payload(self) -> dict[str, Any]:
        """Return the shape's own fields as a canonical mapping.

        Returns:
            The subclass's fields.

        Raises:
            NotImplementedError: On the base class.
        """
        raise NotImplementedError

    @property
    def scope(self) -> Mapping[str, Any]:
        """Return the conditions the statement is made within.

        Returns:
            An empty mapping unless a subclass carries one. Part of the ``ki-``
            item identity, so a definition stated for one instrument and the same
            definition stated for another are two items.
        """
        return {}

    @property
    def provenance(self) -> KnowledgeProvenance:
        """Return where the statement came from.

        Returns:
            The subclass's provenance.
        """
        return KnowledgeProvenance.unknown()

    def to_content(self) -> dict[str, Any]:
        """Return the statement as the canonical mapping a version stores.

        Returns:
            The payload under this shape's ``CONTENT_KEY``. Inside the version's
            content fingerprint, and therefore inside its ``kv-`` identifier.
        """
        return {self.CONTENT_KEY: self._payload()}

    def describe(self) -> dict[str, Any]:
        """Return the statement as a JSON-ready mapping, schema stamped.

        Returns:
            The content mapping with the schema version and the knowledge kind.
        """
        return stamp({**self.to_content(), "knowledge_type": self.KNOWLEDGE_TYPE.value})

    def as_version(
        self,
        *,
        author: str = "",
        tags: Sequence[str] = (),
        summary: str = "",
    ) -> KnowledgeVersion:
        """Return the statement wrapped in a storable knowledge version.

        Args:
            author: Who recorded it.
            tags: Filing tags.
            summary: A one-line summary an author writes. Never generated here.

        Returns:
            A ``DRAFT`` version, typed and labelled from the statement. Left at
            ``DRAFT``: asserting it is a separate act by a caller.
        """
        item = KnowledgeItem(
            knowledge_type=self.KNOWLEDGE_TYPE,
            label=self.label,
            scope=dict(self.scope),
        )
        return KnowledgeVersion(
            item=item,
            content=self.to_content(),
            provenance=self.provenance,
            author=author,
            tags=tuple(tags),
            summary=summary,
        )

    @classmethod
    def read_content(cls, content: Mapping[str, Any]) -> Mapping[str, Any]:
        """Return this shape's payload out of a version's content mapping.

        Args:
            content: The version's ``content``.

        Returns:
            The payload.

        Raises:
            KnowledgeSpecError: If the content holds no statement of this shape.
        """
        if cls.CONTENT_KEY not in content:
            message = "this version's content holds no statement of the expected shape"
            raise KnowledgeSpecError(
                message,
                context={
                    "expected_key": cls.CONTENT_KEY,
                    "shape": cls.__name__,
                    "found": sorted(content),
                },
            )
        return field_mapping(content, cls.CONTENT_KEY)


@dataclass(frozen=True, slots=True, kw_only=True)
class KnowledgeObservation(KnowledgeStatement):
    """Something seen in named evidence, over a named window.

    Attributes:
        subject: What was observed. Required.
        statement: What was seen, in the observer's words. Required.
        observed_in: The artefact, run or dataset it was seen in. Required - an
            observation detached from what it was seen in is a recollection, and
            §2 of the original contract is explicit that this is the distinction
            an observation must keep.
        measure: The quantity, where the observation is of one.
        value: The value, rendered as text so the record does not impose a numeric
            type on a categorical observation.
        window: When it was observed, and when the source was published.
        assurance: The caller's categorical backing label.
        provenance: Where the observation came from.
        metadata: Structured metadata.

    Raises:
        KnowledgeSpecError: If the subject, statement or artefact is blank.

    Example:
        >>> seen = KnowledgeObservation(
        ...     subject="eurusd-overnight-gap",
        ...     statement="Gaps exceeded the prior daily range on 14 of 260 sessions.",
        ...     observed_in="run-2024-11-03",
        ... )
        >>> seen.as_version().item.knowledge_type
        <KnowledgeType.OBSERVATION: 'observation'>
    """

    CONTENT_KEY: ClassVar[str] = "observation"
    KNOWLEDGE_TYPE: ClassVar[KnowledgeType] = KnowledgeType.OBSERVATION

    subject: str
    statement: str
    observed_in: str
    measure: str = ""
    value: str = ""
    window: TemporalValidity = field(default_factory=TemporalValidity)
    assurance: KnowledgeAssurance = KnowledgeAssurance.UNSPECIFIED
    provenance: KnowledgeProvenance = field(default_factory=KnowledgeProvenance.unknown)
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse an observation detached from what it was seen in.

        Raises:
            KnowledgeSpecError: If the subject, statement or artefact is blank, or
                the metadata is not canonically serialisable.
        """
        _require(self, "subject", "statement", "observed_in", subject="a knowledge observation")
        canonical_payload(dict(self.metadata), field="observation.metadata")

    @property
    def label(self) -> str:
        """Return the subject as the item label."""
        return self.subject

    def _payload(self) -> dict[str, Any]:
        """Return the observation's fields as a canonical mapping."""
        return {
            "subject": self.subject,
            "statement": self.statement,
            "observed_in": self.observed_in,
            "measure": self.measure,
            "value": self.value,
            "window": self.window.to_dict(),
            "assurance": self.assurance.value,
            "provenance": self.provenance.to_dict(),
            "metadata": sorted_mapping(dict(self.metadata)),
        }

    @classmethod
    def from_content(cls, content: Mapping[str, Any]) -> KnowledgeObservation:
        """Rebuild an observation from a version's content mapping.

        Args:
            content: A mapping produced by :meth:`to_content`.

        Returns:
            The observation.

        Raises:
            KnowledgeSpecError: If the content holds no observation.

        Example:
            >>> seen = KnowledgeObservation(subject="s", statement="st", observed_in="run-1")
            >>> KnowledgeObservation.from_content(seen.to_content()) == seen
            True
        """
        payload = cls.read_content(content)
        return cls(
            subject=field_str(payload, "subject"),
            statement=field_str(payload, "statement"),
            observed_in=field_str(payload, "observed_in"),
            measure=field_str(payload, "measure"),
            value=field_str(payload, "value"),
            window=TemporalValidity.from_dict(field_mapping(payload, "window")),
            assurance=_assurance(payload),
            provenance=KnowledgeProvenance.from_dict(field_mapping(payload, "provenance")),
            metadata=field_mapping(payload, "metadata"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class KnowledgeDefinition(KnowledgeStatement):
    """The meaning of a named thing the platform uses.

    Attributes:
        term: The name being defined. Required.
        definition: What it means. Required.
        units: The units, where the term names a quantity.
        aliases: Other names for the same thing. Recorded, never resolved: this
            layer does not decide that two terms are the same, it stores that an
            author said so.
        supersedes_term: An earlier term this one replaces, where the author names
            one.
        provenance: Where the definition came from.
        metadata: Structured metadata.

    Raises:
        KnowledgeSpecError: If the term or the definition is blank.

    Example:
        >>> meaning = KnowledgeDefinition(
        ...     term="realised-volatility",
        ...     definition="Square root of the sum of squared log returns over the window.",
        ...     units="annualised fraction",
        ... )
        >>> meaning.label
        'realised-volatility'
    """

    CONTENT_KEY: ClassVar[str] = "definition"
    KNOWLEDGE_TYPE: ClassVar[KnowledgeType] = KnowledgeType.DEFINITION

    term: str
    definition: str
    units: str = ""
    aliases: tuple[str, ...] = ()
    supersedes_term: str = ""
    provenance: KnowledgeProvenance = field(default_factory=KnowledgeProvenance.unknown)
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse a definition that defines nothing.

        Raises:
            KnowledgeSpecError: If the term or the definition is blank, or the
                metadata is not canonically serialisable.
        """
        _require(self, "term", "definition", subject="a knowledge definition")
        canonical_payload(dict(self.metadata), field="definition.metadata")

    @property
    def label(self) -> str:
        """Return the term as the item label."""
        return self.term

    def _payload(self) -> dict[str, Any]:
        """Return the definition's fields as a canonical mapping."""
        return {
            "term": self.term,
            "definition": self.definition,
            "units": self.units,
            "aliases": list(self.aliases),
            "supersedes_term": self.supersedes_term,
            "provenance": self.provenance.to_dict(),
            "metadata": sorted_mapping(dict(self.metadata)),
        }

    @classmethod
    def from_content(cls, content: Mapping[str, Any]) -> KnowledgeDefinition:
        """Rebuild a definition from a version's content mapping.

        Args:
            content: A mapping produced by :meth:`to_content`.

        Returns:
            The definition.

        Raises:
            KnowledgeSpecError: If the content holds no definition.
        """
        payload = cls.read_content(content)
        return cls(
            term=field_str(payload, "term"),
            definition=field_str(payload, "definition"),
            units=field_str(payload, "units"),
            aliases=field_tuple(payload, "aliases"),
            supersedes_term=field_str(payload, "supersedes_term"),
            provenance=KnowledgeProvenance.from_dict(field_mapping(payload, "provenance")),
            metadata=field_mapping(payload, "metadata"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class KnowledgeFinding(KnowledgeStatement):
    """A documented outcome of work that was done, negative ones included.

    Attributes:
        subject: What the finding is about. Required.
        statement: The finding, in the author's words. Required.
        method_reference: The method that produced it, where one is recorded.
        evidence_ids: The ``ke-`` or ``kx-`` identifiers cited. Stored as given
            and never resolved here - a finding citing evidence the store does not
            hold is a broken citation, which
            :func:`~aqrp.knowledge.inspection.inspect_knowledge` reports and this
            record does not repair.
        limitations: Stated boundaries on what it supports.
        validity: When it holds, when it was observed, when the source was
            published.
        assurance: The caller's categorical backing label.
        negative: Whether the finding is that something did *not* work. An
            explicit flag rather than something inferred from the prose, because
            §21 forbids reading the prose, and because negative results are the
            majority of what a research programme learns and an archive that
            cannot list them separately loses them.
        provenance: Where the finding came from.
        metadata: Structured metadata.

    Raises:
        KnowledgeSpecError: If the subject or the statement is blank.

    Example:
        >>> found = KnowledgeFinding(
        ...     subject="momentum-overlay",
        ...     statement="No out-of-sample edge after costs on any of the four samples.",
        ...     negative=True,
        ... )
        >>> found.negative
        True
    """

    CONTENT_KEY: ClassVar[str] = "finding"
    KNOWLEDGE_TYPE: ClassVar[KnowledgeType] = KnowledgeType.RESULT

    subject: str
    statement: str
    method_reference: str = ""
    evidence_ids: tuple[str, ...] = ()
    limitations: tuple[str, ...] = ()
    validity: TemporalValidity = field(default_factory=TemporalValidity)
    assurance: KnowledgeAssurance = KnowledgeAssurance.UNSPECIFIED
    negative: bool = False
    provenance: KnowledgeProvenance = field(default_factory=KnowledgeProvenance.unknown)
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse a finding that states nothing.

        Raises:
            KnowledgeSpecError: If the subject or the statement is blank, or the
                metadata is not canonically serialisable.
        """
        _require(self, "subject", "statement", subject="a knowledge finding")
        canonical_payload(dict(self.metadata), field="finding.metadata")

    @property
    def label(self) -> str:
        """Return the subject as the item label."""
        return self.subject

    def _payload(self) -> dict[str, Any]:
        """Return the finding's fields as a canonical mapping."""
        return {
            "subject": self.subject,
            "statement": self.statement,
            "method_reference": self.method_reference,
            "evidence_ids": list(self.evidence_ids),
            "limitations": list(self.limitations),
            "validity": self.validity.to_dict(),
            "assurance": self.assurance.value,
            "negative": self.negative,
            "provenance": self.provenance.to_dict(),
            "metadata": sorted_mapping(dict(self.metadata)),
        }

    @classmethod
    def from_content(cls, content: Mapping[str, Any]) -> KnowledgeFinding:
        """Rebuild a finding from a version's content mapping.

        Args:
            content: A mapping produced by :meth:`to_content`.

        Returns:
            The finding.

        Raises:
            KnowledgeSpecError: If the content holds no finding.
        """
        payload = cls.read_content(content)
        return cls(
            subject=field_str(payload, "subject"),
            statement=field_str(payload, "statement"),
            method_reference=field_str(payload, "method_reference"),
            evidence_ids=field_tuple(payload, "evidence_ids"),
            limitations=field_tuple(payload, "limitations"),
            validity=TemporalValidity.from_dict(field_mapping(payload, "validity")),
            assurance=_assurance(payload),
            negative=bool(payload.get("negative", False)),
            provenance=KnowledgeProvenance.from_dict(field_mapping(payload, "provenance")),
            metadata=field_mapping(payload, "metadata"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class KnowledgeMethod(KnowledgeStatement):
    """How something is done, recorded so it can be followed again.

    Attributes:
        name: What the method is called. Required.
        purpose: What it is for. Required.
        steps: The procedure, in order. Order is meaningful and preserved.
        parameters: Named settings the method takes. A mapping the caller writes;
            nothing here supplies a default or decides a value, which would be
            parameter generation and is forbidden outright.
        assumptions: What the method takes for granted.
        provenance: Where the method came from.
        metadata: Structured metadata.

    Raises:
        KnowledgeSpecError: If the name or the purpose is blank.

    Example:
        >>> procedure = KnowledgeMethod(
        ...     name="walk-forward-split",
        ...     purpose="Produce non-overlapping out-of-sample windows.",
        ...     steps=("sort by timestamp", "cut at fold boundaries", "purge the overlap"),
        ... )
        >>> len(procedure.steps)
        3
    """

    CONTENT_KEY: ClassVar[str] = "method"
    KNOWLEDGE_TYPE: ClassVar[KnowledgeType] = KnowledgeType.METHODOLOGY

    name: str
    purpose: str
    steps: tuple[str, ...] = ()
    parameters: Mapping[str, Any] = field(default_factory=dict)
    assumptions: tuple[str, ...] = ()
    provenance: KnowledgeProvenance = field(default_factory=KnowledgeProvenance.unknown)
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse a method with no name or no stated purpose.

        Raises:
            KnowledgeSpecError: If the name or the purpose is blank, or the
                parameters or metadata are not canonically serialisable.
        """
        _require(self, "name", "purpose", subject="a knowledge method")
        canonical_payload(dict(self.parameters), field="method.parameters")
        canonical_payload(dict(self.metadata), field="method.metadata")

    @property
    def label(self) -> str:
        """Return the method name as the item label."""
        return self.name

    def _payload(self) -> dict[str, Any]:
        """Return the method's fields as a canonical mapping."""
        return {
            "name": self.name,
            "purpose": self.purpose,
            "steps": list(self.steps),
            "parameters": sorted_mapping(dict(self.parameters)),
            "assumptions": list(self.assumptions),
            "provenance": self.provenance.to_dict(),
            "metadata": sorted_mapping(dict(self.metadata)),
        }

    @classmethod
    def from_content(cls, content: Mapping[str, Any]) -> KnowledgeMethod:
        """Rebuild a method from a version's content mapping.

        Args:
            content: A mapping produced by :meth:`to_content`.

        Returns:
            The method, with its steps in the recorded order.

        Raises:
            KnowledgeSpecError: If the content holds no method.
        """
        payload = cls.read_content(content)
        return cls(
            name=field_str(payload, "name"),
            purpose=field_str(payload, "purpose"),
            steps=_ordered(payload, "steps"),
            parameters=field_mapping(payload, "parameters"),
            assumptions=_ordered(payload, "assumptions"),
            provenance=KnowledgeProvenance.from_dict(field_mapping(payload, "provenance")),
            metadata=field_mapping(payload, "metadata"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class KnowledgeLimitation(KnowledgeStatement):
    """A stated boundary on what some other piece of knowledge can support.

    Attributes:
        subject: What is limited. Required.
        statement: The boundary, in the author's words. Required.
        applies_to: The ``kq-``, ``ki-`` or ``kv-`` identifiers this limits.
            Stored as given; a limitation naming nothing the store holds is a
            dangling reference that
            :func:`~aqrp.knowledge.inspection.inspect_knowledge` reports.
        validity: When the limitation applies.
        provenance: Where it came from.
        metadata: Structured metadata.

    Raises:
        KnowledgeSpecError: If the subject or the statement is blank.

    Example:
        >>> bound = KnowledgeLimitation(
        ...     subject="momentum-overlay-backtest",
        ...     statement="Assumes fills at the touch; untested against a queue model.",
        ... )
        >>> bound.as_version().item.knowledge_type
        <KnowledgeType.LIMITATION: 'limitation'>
    """

    CONTENT_KEY: ClassVar[str] = "limitation"
    KNOWLEDGE_TYPE: ClassVar[KnowledgeType] = KnowledgeType.LIMITATION

    subject: str
    statement: str
    applies_to: tuple[str, ...] = ()
    validity: TemporalValidity = field(default_factory=TemporalValidity)
    provenance: KnowledgeProvenance = field(default_factory=KnowledgeProvenance.unknown)
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse a limitation that bounds nothing.

        Raises:
            KnowledgeSpecError: If the subject or the statement is blank, or the
                metadata is not canonically serialisable.
        """
        _require(self, "subject", "statement", subject="a knowledge limitation")
        canonical_payload(dict(self.metadata), field="limitation.metadata")

    @property
    def label(self) -> str:
        """Return the subject as the item label."""
        return self.subject

    def _payload(self) -> dict[str, Any]:
        """Return the limitation's fields as a canonical mapping."""
        return {
            "subject": self.subject,
            "statement": self.statement,
            "applies_to": list(self.applies_to),
            "validity": self.validity.to_dict(),
            "provenance": self.provenance.to_dict(),
            "metadata": sorted_mapping(dict(self.metadata)),
        }

    @classmethod
    def from_content(cls, content: Mapping[str, Any]) -> KnowledgeLimitation:
        """Rebuild a limitation from a version's content mapping.

        Args:
            content: A mapping produced by :meth:`to_content`.

        Returns:
            The limitation.

        Raises:
            KnowledgeSpecError: If the content holds no limitation.
        """
        payload = cls.read_content(content)
        return cls(
            subject=field_str(payload, "subject"),
            statement=field_str(payload, "statement"),
            applies_to=field_tuple(payload, "applies_to"),
            validity=TemporalValidity.from_dict(field_mapping(payload, "validity")),
            provenance=KnowledgeProvenance.from_dict(field_mapping(payload, "provenance")),
            metadata=field_mapping(payload, "metadata"),
        )


def _require(record: Any, *names: str, subject: str) -> None:
    """Refuse a record whose required text fields are blank.

    Args:
        record: The frozen record being built.
        *names: The field names that must carry text.
        subject: What is being built, for the error message.

    Raises:
        KnowledgeSpecError: If any named field is blank after stripping.
    """
    for name in names:
        object.__setattr__(
            record, name, require_text(getattr(record, name), field=name, subject=subject)
        )


def _ordered(payload: Mapping[str, Any], key: str) -> tuple[str, ...]:
    """Read a list of strings whose order is meaningful.

    Distinct from :func:`~aqrp.knowledge.serialization.field_tuple`, which sorts
    and de-duplicates. A method's steps are a sequence: sorting them would
    reorder a procedure, and de-duplicating them would drop a step that legitimately
    repeats.

    Args:
        payload: The document.
        key: The field name.

    Returns:
        The values in the recorded order.

    Raises:
        KnowledgeSpecError: If the value is present and is not a list of strings.
    """
    raw = payload.get(key, [])
    if not isinstance(raw, list) or not all(isinstance(entry, str) for entry in raw):
        message = "an ordered field must be a list of strings"
        raise KnowledgeSpecError(message, context={"field": key, "found": type(raw).__name__})
    return tuple(raw)


def _assurance(payload: Mapping[str, Any]) -> KnowledgeAssurance:
    """Read a categorical assurance label out of a serialised statement.

    Args:
        payload: The document.

    Returns:
        The member, or ``UNSPECIFIED`` when the field is absent.

    Raises:
        KnowledgeSpecError: If the value names no member.
    """
    value = field_str(payload, "assurance", default=KnowledgeAssurance.UNSPECIFIED.value)
    try:
        return KnowledgeAssurance(value)
    except ValueError as error:
        message = "a statement names an assurance label this build does not know"
        raise KnowledgeSpecError(
            message,
            context={
                "found": value,
                "known": [member.value for member in KnowledgeAssurance],
            },
        ) from error
