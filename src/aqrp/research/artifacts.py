"""What a stage produced, named so that the next stage can ask for it by name.

A :class:`StageArtifact` is the only currency that crosses a stage boundary. A
handler does not return "a dataset"; it returns an artefact whose ``key`` is one
the step *declared* it would produce, whose ``digest`` is over its canonical
payload, and whose ``parents`` name the artefacts it was derived from. Everything
downstream - dependency resolution, lineage, the Module 022 record, the
reproducibility assessment - reads those four fields and nothing else.

**A stage cannot smuggle a value forward.** The orchestrator hands a stage exactly
the artefacts its declared inputs name, and accepts back exactly the artefacts its
declared outputs name. An output the step did not declare is refused; a declared
output that is missing makes the stage incomplete. There is no shared scratch
space, no context dictionary a handler can write into, and no return channel
besides this one - which is what makes the lineage graph a complete account of
what influenced what, rather than a summary of the parts somebody remembered to
record.

**The digest is over content, so identical work is identifiable as identical.**
Two stages that produced byte-identical payloads produce equal digests, which is
how a resume can tell that the upstream input a completed stage consumed is still
the same value. The artefact *identity* additionally covers the key, the kind and
the producing step, because "the dataset produced by the build stage" and "the same
bytes produced by a different stage" are different facts about a study even when
the bytes agree.

**A payload that JSON cannot represent is refused where it is handed over.** The
alternative is a digest over a ``repr`` containing a memory address, which changes
every process and would make every rerun look like new work. A handler holding a
large in-memory object records a *manifest* of it - the identity, the shape, the
fingerprint the producing module already computes - and keeps the object itself in
the caller's own context, which is where a gigabyte of bars belongs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.research.errors import ResearchPlanError
from aqrp.research.identity import canonical_payload, content_digest
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence

__all__ = ["ARTIFACT_KEY_PREFIX", "ArtifactSet", "StageArtifact"]

#: Prefix on every stage-artefact identifier.
ARTIFACT_KEY_PREFIX = "ra-"


@dataclass(frozen=True, slots=True, kw_only=True)
class StageArtifact:
    """One named output of one stage.

    Attributes:
        key: The name the producing step declared. Unique within a run: two stages
            declaring the same output key make the plan ambiguous and are refused
            when the graph is built, because a dependent naming that key could not
            say which producer it meant.
        kind: What sort of thing it is - ``dataset_manifest``, ``backtest_result``,
            ``performance_result`` and so on. A free string here rather than an
            enumeration, because this layer records artefacts produced by modules
            it does not import and a closed vocabulary would have to be edited
            every time one of them grew an output. The Module 022 record maps it
            onto :class:`~aqrp.experiments.enums.ArtifactType` at the boundary.
        payload: The canonical content. Refused unless JSON can represent it.
        step_id: The step that produced it.
        stage_id: The exact piece of work that produced it, attempt included.
        parents: The keys of the artefacts it was derived from, in the order the
            producing stage read them. Present so that lineage is recorded from the
            producer's own account rather than inferred from the graph - a stage
            that read two inputs and used one says so.
        module: Which module produced the underlying value.
        module_version: That module's version.
        metadata: Free-form structured detail. Outside the identity: annotating an
            artefact must not create a second one.

    Raises:
        ResearchPlanError: If the key is blank, the kind is blank, or the payload
            or metadata is not canonically serialisable.

    Example:
        >>> artifact = StageArtifact(
        ...     key="dataset", kind="dataset_manifest", payload={"rows": 3}, step_id="rs-a"
        ... )
        >>> artifact.artifact_id.startswith("ra-")
        True
        >>> artifact.digest == StageArtifact(
        ...     key="other", kind="dataset_manifest", payload={"rows": 3}, step_id="rs-b"
        ... ).digest
        True
        >>> artifact.artifact_id == StageArtifact(
        ...     key="other", kind="dataset_manifest", payload={"rows": 3}, step_id="rs-b"
        ... ).artifact_id
        False
    """

    key: str
    kind: str
    payload: Mapping[str, Any] = field(default_factory=dict)
    step_id: str = ""
    stage_id: str = ""
    parents: tuple[str, ...] = ()
    module: str = ""
    module_version: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Validate the artefact where it is handed over.

        Raises:
            ResearchPlanError: If the key or kind is blank, or a payload is not
                canonically serialisable.
        """
        if not self.key.strip():
            message = "an artefact must carry the output key its step declared"
            raise ResearchPlanError(message, context={"field": "key"})
        if not self.kind.strip():
            message = "an artefact must state what kind of thing it is"
            raise ResearchPlanError(message, context={"field": "kind", "key": self.key})
        canonical_payload(dict(self.payload), field=f"payload[{self.key}]")
        canonical_payload(dict(self.metadata), field=f"metadata[{self.key}]")

    @property
    def digest(self) -> str:
        """Return the digest of the content alone.

        Returns:
            The digest over the payload. Two artefacts with identical payloads share
            it whatever produced them, which is what lets a resume prove an upstream
            input is unchanged.
        """
        return content_digest(dict(self.payload), field=f"payload[{self.key}]")

    @property
    def artifact_id(self) -> str:
        """Return the artefact's identity.

        Returns:
            The ``ra-`` identifier, over the key, the kind, the content digest, the
            producing step, the parents and the producing module. Not over the
            stage: a retried stage that produced the same output from the same
            inputs produced the same artefact, and giving it a second identity
            would make a retry look like new evidence.
        """
        return ARTIFACT_KEY_PREFIX + hash_value(
            {
                "digest": self.digest,
                "key": self.key,
                "kind": self.kind,
                "module": self.module,
                "module_version": self.module_version,
                "parents": list(self.parents),
                "register": "research-artifact",
                "step": self.step_id,
            }
        )

    def bound_to(self, *, step_id: str, stage_id: str) -> StageArtifact:
        """Return this artefact stamped with the stage that produced it.

        A handler builds artefacts without knowing its own stage identity - the
        identity covers the upstream outputs, which are resolved by the scheduler -
        so the orchestrator stamps them on the way back.

        Args:
            step_id: The producing step.
            stage_id: The producing stage.

        Returns:
            A new artefact. The original is untouched.
        """
        return StageArtifact(
            key=self.key,
            kind=self.kind,
            payload=self.payload,
            step_id=step_id,
            stage_id=stage_id,
            parents=self.parents,
            module=self.module,
            module_version=self.module_version,
            metadata=self.metadata,
        )

    def describe(self, *, payload: bool = False) -> dict[str, Any]:
        """Return the JSON-serialisable view.

        Args:
            payload: Whether to include the content. Excluded by default: a
                listing of forty artefacts should be readable, and the digest is
                what a reader is checking.

        Returns:
            The identity, the key, the kind, the producer, the parents and the
            digest, plus the payload when asked for.
        """
        described: dict[str, Any] = {
            "artifact_id": self.artifact_id,
            "digest": self.digest,
            "key": self.key,
            "kind": self.kind,
            "metadata": dict(self.metadata),
            "module": self.module,
            "module_version": self.module_version,
            "parents": list(self.parents),
            "stage_id": self.stage_id,
            "step_id": self.step_id,
        }
        if payload:
            described["payload"] = dict(self.payload)
        return described

    def to_dict(self) -> dict[str, Any]:
        """Return the full serialisable document, payload included.

        Returns:
            Everything needed to reconstruct the artefact.
        """
        return self.describe(payload=True)

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> StageArtifact:
        """Rebuild an artefact from its document.

        Args:
            payload: A document produced by :meth:`to_dict`.

        Returns:
            The artefact.

        Raises:
            ResearchPlanError: If the document is missing a required field or
                carries a payload that is not canonically serialisable.
        """
        try:
            return cls(
                key=str(payload["key"]),
                kind=str(payload["kind"]),
                payload=dict(payload.get("payload", {})),
                step_id=str(payload.get("step_id", "")),
                stage_id=str(payload.get("stage_id", "")),
                parents=tuple(str(item) for item in payload.get("parents", ())),
                module=str(payload.get("module", "")),
                module_version=str(payload.get("module_version", "")),
                metadata=dict(payload.get("metadata", {})),
            )
        except KeyError as error:
            message = "artefact document is missing a required field"
            raise ResearchPlanError(
                message, context={"field": str(error.args[0])}, cause=error
            ) from error

    def __str__(self) -> str:
        """Render the artefact as one operator-readable line."""
        return f"{self.key} [{self.kind}] {self.artifact_id}"


class ArtifactSet:
    """The artefacts a run has produced, indexed by output key.

    An insertion-ordered, immutable-by-convention collection: :meth:`extend` returns
    a new set rather than mutating this one, so a stage result and the run state can
    share one without either being able to surprise the other.

    Registering two artefacts under one key is refused. That is the same rule the
    graph enforces when it is built - one producer per output key - restated at the
    point where it would actually bite, because a plan is checked once and a set is
    written to repeatedly.

    Example:
        >>> one = StageArtifact(key="dataset", kind="dataset_manifest", payload={"n": 1})
        >>> two = StageArtifact(key="report", kind="validation_report", payload={"ok": True})
        >>> artifacts = ArtifactSet().extend([one, two])
        >>> sorted(artifacts.keys())
        ['dataset', 'report']
        >>> artifacts["dataset"].kind
        'dataset_manifest'
        >>> len(artifacts)
        2
    """

    __slots__ = ("_items",)

    def __init__(self, items: Iterable[StageArtifact] = ()) -> None:
        """Build a set over some artefacts.

        Args:
            items: The artefacts.

        Raises:
            ResearchPlanError: If two artefacts share an output key.
        """
        self._items: dict[str, StageArtifact] = {}
        for item in items:
            self._add(item)

    def _add(self, artifact: StageArtifact) -> None:
        """Insert one artefact, refusing a duplicate key.

        Args:
            artifact: The artefact.

        Raises:
            ResearchPlanError: If the key is already taken by different content.
        """
        existing = self._items.get(artifact.key)
        if existing is not None and existing.artifact_id != artifact.artifact_id:
            message = "two stages produced different artefacts under one output key"
            raise ResearchPlanError(
                message,
                context={
                    "key": artifact.key,
                    "existing": existing.artifact_id,
                    "offered": artifact.artifact_id,
                    "existing_step": existing.step_id,
                    "offered_step": artifact.step_id,
                },
            )
        self._items[artifact.key] = artifact

    def extend(self, items: Iterable[StageArtifact]) -> ArtifactSet:
        """Return a new set with more artefacts in it.

        Args:
            items: The artefacts to add.

        Returns:
            A new set. This one is unchanged.

        Raises:
            ResearchPlanError: If an added artefact collides with an existing key.
        """
        return ArtifactSet([*self._items.values(), *items])

    def select(self, keys: Sequence[str]) -> dict[str, StageArtifact]:
        """Return the artefacts matching some keys.

        Args:
            keys: The output keys wanted.

        Returns:
            A mapping of key to artefact, omitting keys this set does not hold.
            Omission rather than a raise, because an *optional* dependency whose
            producer was skipped is exactly this situation and the caller needs to
            see the absence, not catch it.
        """
        return {key: self._items[key] for key in keys if key in self._items}

    def keys(self) -> tuple[str, ...]:
        """Return the output keys held, in insertion order."""
        return tuple(self._items)

    def digests(self) -> dict[str, str]:
        """Return each artefact's content digest, by key.

        Returns:
            The mapping. This is what a stage identity covers when it names its
            upstream outputs.
        """
        return {key: item.digest for key, item in self._items.items()}

    def identities(self) -> dict[str, str]:
        """Return each artefact's identity, by key."""
        return {key: item.artifact_id for key, item in self._items.items()}

    def fingerprint(self) -> str:
        """Return the digest of the whole set.

        Returns:
            The digest over the key-to-identity mapping, sorted, so that the order
            artefacts were produced in does not reach it.
        """
        return hash_value({"artifacts": dict(sorted(self.identities().items()))})

    def describe(self, *, payload: bool = False) -> list[dict[str, Any]]:
        """Return the JSON-serialisable view, in key order.

        Args:
            payload: Whether to include each artefact's content.

        Returns:
            One entry per artefact, sorted by key so two runs render identically.
        """
        return [item.describe(payload=payload) for _, item in sorted(self._items.items())]

    def __contains__(self, key: object) -> bool:
        """Return whether an output key is held."""
        return key in self._items

    def __getitem__(self, key: str) -> StageArtifact:
        """Return one artefact by output key.

        Args:
            key: The output key.

        Returns:
            The artefact.

        Raises:
            KeyError: If the key is not held.
        """
        return self._items[key]

    def __iter__(self) -> Iterator[StageArtifact]:
        """Iterate the artefacts in insertion order."""
        return iter(self._items.values())

    def __len__(self) -> int:
        """Return how many artefacts are held."""
        return len(self._items)

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"ArtifactSet({list(self._items)!r})"
