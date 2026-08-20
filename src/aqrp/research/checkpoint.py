"""Where a paused run keeps what it has done, and what it refuses to resume onto.

A :class:`Checkpoint` is a complete, self-verifying snapshot of a run between stages.
It carries the plan fingerprint, the run identity and fingerprint, every completed
stage result with its artefacts, the dependency state, what the budget has spent, the
seeds, the execution policy and the module versions - plus a digest over all of it,
so a document that was edited after it was written is detected rather than trusted.

**Resume does not rerun completed deterministic stages.** That is the point of the
mechanism, and it is safe for one specific reason: a stage identity covers the
upstream outputs it consumed. A completed stage whose inputs are unchanged has the
same identity and is the same work; a stage whose inputs changed has a different
identity and is not the stage in the checkpoint, so it is rerun. The reuse is
therefore a consequence of identity rather than a policy applied on top of it, and a
caller who wants everything rerun anyway sets
:attr:`~aqrp.research.policy.ResearchPolicy.reuse_completed_stages` to ``False``.

**Four things make a resume refuse, and each of them is a way two studies could get
stitched together.**

*The digest does not match the content.* The document was edited. Nothing else in the
file can be believed after that, including the parts that look fine.

*The plan fingerprint differs.* The plan was revised between the pause and the
resume. Continuing would produce a result that no single plan ever specified, and
nothing in the artefact would say so.

*The module versions differ.* The build moved. Half the stages ran against one
backtest engine and half would run against another, which is a difference that
changes numbers and leaves no trace in an equity curve.

*The schema version is unknown to this build.* A document from the future, read by
guessing, is a document read wrongly.

**A refused resume changes nothing.** The checkpoint is left exactly as it was found,
and the caller decides whether to start a fresh run, revise the plan or pin the
build. Nothing here repairs, migrates or best-effort-merges: this is the one place
where being unhelpful is the correct behaviour.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from aqrp.research.artifacts import ArtifactSet
from aqrp.research.budget import BudgetConsumption
from aqrp.research.enums import BudgetDimension, StageState
from aqrp.research.errors import CheckpointError, CheckpointIncompatibleError
from aqrp.research.identity import PLAN_SCHEMA_VERSION, SUPPORTED_SCHEMA_VERSIONS
from aqrp.research.run import ResearchRun
from aqrp.research.stage import StageResult
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from aqrp.research.plan import ResearchPlan

__all__ = [
    "Checkpoint",
    "CheckpointStore",
    "FilesystemCheckpointStore",
    "InMemoryCheckpointStore",
    "resumable_steps",
]


@dataclass(frozen=True, slots=True, kw_only=True)
class Checkpoint:
    """A run, frozen between stages, complete enough to continue from.

    Attributes:
        run: The run record, with its transition history.
        plan_fingerprint: The plan this run is executing.
        stages: Every stage result so far, in the graph's canonical order.
        budget: What has been spent.
        stage_identities: Each completed step's stage identity, by step name. Written
            so that a resume can tell a reused stage from a rerun one without
            recomputing anything.
        seeds: The declared seed policy.
        policy: The declared execution policy, fingerprint included.
        module_versions: The versions the run has been executing against.
        external_artifact_ids: Artefacts the run was handed from outside it.
        schema_version: The document shape.

    Example:
        >>> from aqrp.research.enums import StageKind
        >>> from aqrp.research.objective import ResearchObjective
        >>> from aqrp.research.plan import ResearchPlan
        >>> from aqrp.research.run import ResearchRun
        >>> from aqrp.research.stage import StageSpec
        >>> from aqrp.research.step import ResearchStep
        >>> plan = ResearchPlan(
        ...     objective=ResearchObjective(question="q"),
        ...     steps=(
        ...         ResearchStep(
        ...             name="a", stage=StageSpec(kind=StageKind.CUSTOM, operation="noop")
        ...         ),
        ...     ),
        ... )
        >>> run = ResearchRun.create(plan)
        >>> checkpoint = Checkpoint.of(plan, run, stages=(), budget=BudgetConsumption())
        >>> checkpoint.verify_digest()
        True
    """

    run: ResearchRun
    plan_fingerprint: str
    stages: tuple[StageResult, ...] = ()
    budget: BudgetConsumption = field(default_factory=BudgetConsumption)
    stage_identities: Mapping[str, str] = field(default_factory=dict)
    seeds: Mapping[str, Any] = field(default_factory=dict)
    policy: Mapping[str, Any] = field(default_factory=dict)
    module_versions: Mapping[str, str] = field(default_factory=dict)
    external_artifact_ids: tuple[str, ...] = ()
    schema_version: str = PLAN_SCHEMA_VERSION

    @classmethod
    def of(
        cls,
        plan: ResearchPlan,
        run: ResearchRun,
        *,
        stages: Sequence[StageResult],
        budget: BudgetConsumption,
        stage_identities: Mapping[str, str] | None = None,
    ) -> Checkpoint:
        """Build a checkpoint from a run in progress.

        Args:
            plan: The plan being executed.
            run: The run.
            stages: Every stage result so far, in canonical order.
            budget: What has been spent.
            stage_identities: Each step's stage identity, by step name.

        Returns:
            The checkpoint.
        """
        return cls(
            run=run,
            plan_fingerprint=plan.fingerprint(),
            stages=tuple(stages),
            budget=budget,
            stage_identities=dict(sorted((stage_identities or {}).items())),
            seeds=plan.seeds.describe(),
            policy={**plan.policy.describe(), "fingerprint": plan.policy.fingerprint()},
            module_versions=dict(run.module_versions),
            external_artifact_ids=run.input_artifact_ids,
            schema_version=plan.schema_version,
        )

    # -- reading ----------------------------------------------------------

    @property
    def completed_steps(self) -> tuple[str, ...]:
        """Return the step names that completed, in canonical order."""
        return tuple(result.step for result in self.stages if result.succeeded)

    @property
    def terminal_steps(self) -> tuple[str, ...]:
        """Return every step that reached a terminal state, in canonical order.

        Returns:
            The names. A resume needs these rather than just the completed ones: a
            stage that was skipped because a required dependency failed is settled,
            and re-deciding it would be re-deciding a failure.
        """
        return tuple(result.step for result in self.stages if result.state.is_terminal)

    def result_for(self, step: str) -> StageResult | None:
        """Return one recorded stage result, if the checkpoint has it.

        Args:
            step: The step's declared name.

        Returns:
            The result, or ``None``.
        """
        for result in self.stages:
            if result.step == step:
                return result
        return None

    def artifacts(self) -> ArtifactSet:
        """Return every artefact the checkpoint holds, indexed by output key.

        Returns:
            The set, assembled in canonical stage order.
        """
        collected = ArtifactSet()
        for result in self.stages:
            collected = collected.extend(result.artifacts)
        return collected

    def dependency_state(self) -> dict[str, str]:
        """Return each recorded step's state, by name.

        Returns:
            The mapping, sorted. This is the "dependency state" the checkpoint
            contract requires: enough to decide, without rerunning anything, which
            stages are eligible and which are settled.
        """
        return {
            result.step: result.state.value
            for result in sorted(self.stages, key=lambda item: item.step)
        }

    # -- integrity --------------------------------------------------------

    def digest(self) -> str:
        """Return the digest over everything this checkpoint asserts.

        Returns:
            The digest. Covers the run fingerprint, the plan fingerprint, every stage
            fingerprint in order, the stage identities, the budget's work counters,
            the seeds, the policy fingerprint, the module versions and the schema. It
            deliberately does **not** cover wall-clock time, so a checkpoint written
            twice from the same state matches itself.
        """
        return hash_value(
            {
                "budget": self.budget.fingerprint(),
                "external": sorted(self.external_artifact_ids),
                "kind": "research-checkpoint",
                "modules": dict(sorted(self.module_versions.items())),
                "plan_fingerprint": self.plan_fingerprint,
                "policy": self.policy.get("fingerprint", ""),
                "run": self.run.fingerprint(),
                "run_id": self.run.run_id,
                "schema": self.schema_version,
                "seeds": dict(sorted(self.seeds.items())),
                "stage_identities": dict(sorted(self.stage_identities.items())),
                "stages": [result.fingerprint() for result in self.stages],
            }
        )

    def verify_digest(self, recorded: str = "") -> bool:
        """Return whether a recorded digest matches this content.

        Args:
            recorded: The digest read from a document. This checkpoint's own when
                omitted, which trivially matches - the argument is what a store
                passes after reading a file.

        Returns:
            Whether they agree.
        """
        return self.digest() == (recorded or self.digest())

    def check_resumable(self, plan: ResearchPlan, *, versions: Mapping[str, str]) -> None:
        """Refuse to resume this checkpoint onto a plan or a build it does not match.

        Args:
            plan: The plan the caller is resuming.
            versions: The module versions of the running build.

        Raises:
            CheckpointIncompatibleError: If the schema version is unknown, if the plan
                fingerprint differs, or if any module version differs. Each is
                reported with both values, because "incompatible" without the two
                numbers is not actionable.
        """
        if self.schema_version not in SUPPORTED_SCHEMA_VERSIONS:
            message = "this build does not know that checkpoint schema version"
            raise CheckpointIncompatibleError(
                message,
                context={
                    "schema_version": self.schema_version,
                    "supported": list(SUPPORTED_SCHEMA_VERSIONS),
                },
            )
        if self.plan_fingerprint != plan.fingerprint():
            message = (
                "the checkpoint was written for a different plan; resuming would "
                "produce a result no single plan ever specified"
            )
            raise CheckpointIncompatibleError(
                message,
                context={
                    "checkpoint_plan": self.plan_fingerprint,
                    "offered_plan": plan.fingerprint(),
                },
            )
        drifted = sorted(
            name
            for name in set(self.module_versions) | set(versions)
            if self.module_versions.get(name) != versions.get(name)
        )
        if drifted:
            message = (
                "the build has moved since the checkpoint was written; half the study "
                "would run against different modules from the other half"
            )
            raise CheckpointIncompatibleError(
                message,
                context={
                    "modules": drifted,
                    "checkpoint": {name: self.module_versions.get(name, "") for name in drifted},
                    "running": {name: versions.get(name, "") for name in drifted},
                },
            )

    # -- serialisation ----------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        """Return the full serialisable document, digest included."""
        return {
            "budget": self.budget.describe(),
            "dependency_state": self.dependency_state(),
            "digest": self.digest(),
            "external_artifact_ids": list(self.external_artifact_ids),
            "module_versions": dict(sorted(self.module_versions.items())),
            "plan_fingerprint": self.plan_fingerprint,
            "policy": dict(self.policy),
            "run": self.run.to_dict(),
            "schema_version": self.schema_version,
            "seeds": dict(self.seeds),
            "stage_identities": dict(sorted(self.stage_identities.items())),
            "stages": [result.to_dict() for result in self.stages],
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> Checkpoint:
        """Rebuild a checkpoint from its document, verifying the digest.

        Args:
            payload: A document produced by :meth:`to_dict`.

        Returns:
            The checkpoint.

        Raises:
            CheckpointError: If the document is malformed.
            CheckpointIncompatibleError: If the recorded digest does not match the
                content. Nothing in a document that failed this can be believed,
                including the parts that look fine.
        """
        try:
            budget = dict(payload.get("budget", {}))
            exhausted = budget.get("exhausted")
            checkpoint = cls(
                run=ResearchRun.from_dict(payload["run"]),
                plan_fingerprint=str(payload["plan_fingerprint"]),
                stages=tuple(StageResult.from_dict(item) for item in payload.get("stages", ())),
                budget=BudgetConsumption(
                    stages_launched=int(budget.get("stages_launched", 0)),
                    backtests=int(budget.get("backtests", 0)),
                    candidates=int(budget.get("candidates", 0)),
                    wall_clock_seconds=float(budget.get("wall_clock_seconds", 0.0)),
                    artifacts=int(budget.get("artifacts", 0)),
                    retries=int(budget.get("retries", 0)),
                    compute_units=float(budget.get("compute_units", 0.0)),
                    exhausted=BudgetDimension(exhausted) if exhausted else None,
                ),
                stage_identities=dict(payload.get("stage_identities", {})),
                seeds=dict(payload.get("seeds", {})),
                policy=dict(payload.get("policy", {})),
                module_versions=dict(payload.get("module_versions", {})),
                external_artifact_ids=tuple(
                    str(item) for item in payload.get("external_artifact_ids", ())
                ),
                schema_version=str(payload.get("schema_version", PLAN_SCHEMA_VERSION)),
            )
        except (KeyError, TypeError, ValueError) as error:
            message = "checkpoint document is malformed"
            raise CheckpointError(message, context={"detail": str(error)}, cause=error) from error
        recorded = str(payload.get("digest", ""))
        if recorded and recorded != checkpoint.digest():
            message = (
                "the checkpoint's recorded digest does not match its content; the "
                "document was edited after it was written"
            )
            raise CheckpointIncompatibleError(
                message, context={"recorded": recorded, "derived": checkpoint.digest()}
            )
        return checkpoint

    def to_json(self, *, indent: int | None = 2) -> str:
        """Render the checkpoint as JSON."""
        return json.dumps(self.to_dict(), indent=indent, sort_keys=True, ensure_ascii=False)

    @classmethod
    def from_json(cls, text: str) -> Checkpoint:
        """Rebuild a checkpoint from JSON.

        Args:
            text: A document produced by :meth:`to_json`.

        Returns:
            The checkpoint.

        Raises:
            CheckpointError: If the text is not JSON, or is not a checkpoint.
            CheckpointIncompatibleError: If the digest does not match.
        """
        try:
            payload = json.loads(text)
        except ValueError as error:
            message = "checkpoint document is not valid JSON"
            raise CheckpointError(message, context={"detail": str(error)}, cause=error) from error
        if not isinstance(payload, dict):
            message = "a checkpoint document is a JSON object"
            raise CheckpointError(message, context={"type": type(payload).__name__})
        return cls.from_dict(payload)

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable summary, without the stage payloads."""
        return {
            "budget": self.budget.describe(),
            "completed_steps": list(self.completed_steps),
            "dependency_state": self.dependency_state(),
            "digest": self.digest(),
            "module_versions": dict(sorted(self.module_versions.items())),
            "plan_fingerprint": self.plan_fingerprint,
            "run_id": self.run.run_id,
            "schema_version": self.schema_version,
            "stage_count": len(self.stages),
            "state": self.run.state.value,
        }

    def lines(self) -> tuple[str, ...]:
        """Return the operator-readable rendering, one item per line."""
        return (
            f"run        {self.run.run_id}",
            f"plan       {self.plan_fingerprint}",
            f"state      {self.run.state.value}",
            f"digest     {self.digest()}",
            f"completed  {', '.join(self.completed_steps) or '-'}",
            str(self.budget),
        )

    def __str__(self) -> str:
        """Render the checkpoint as its run and progress."""
        return f"{self.run.run_id} [{self.run.state.value}] {len(self.completed_steps)} completed"


@runtime_checkable
class CheckpointStore(Protocol):
    """Where checkpoints live."""

    def put(self, checkpoint: Checkpoint) -> None:
        """Store a checkpoint, replacing any earlier one for the same run.

        Args:
            checkpoint: The checkpoint.

        Raises:
            CheckpointError: If it cannot be written.
        """
        ...

    def get(self, run_id: str) -> Checkpoint:
        """Return the checkpoint for one run.

        Args:
            run_id: The run's identity.

        Returns:
            The checkpoint.

        Raises:
            CheckpointError: If there is none, or it cannot be read.
        """
        ...

    def has(self, run_id: str) -> bool:
        """Return whether a checkpoint exists for one run.

        Args:
            run_id: The run's identity.

        Returns:
            Whether it exists.
        """
        ...

    def list_runs(self) -> tuple[str, ...]:
        """Return every run identity with a stored checkpoint, sorted."""
        ...


class InMemoryCheckpointStore:
    """Keeps checkpoints in a dictionary.

    Right for a script or a session, and wrong for anything that must survive a
    restart - which is exactly what a checkpoint usually has to do, so this is the
    default only where the caller has said the run is short.

    Example:
        >>> store = InMemoryCheckpointStore()
        >>> store.list_runs()
        ()
    """

    __slots__ = ("_items",)

    def __init__(self, items: Iterable[Checkpoint] = ()) -> None:
        """Build a store.

        Args:
            items: Checkpoints to start with.
        """
        self._items: dict[str, Checkpoint] = {item.run.run_id: item for item in items}

    def put(self, checkpoint: Checkpoint) -> None:
        """Store a checkpoint, replacing any earlier one for the same run.

        Args:
            checkpoint: The checkpoint.
        """
        self._items[checkpoint.run.run_id] = checkpoint

    def get(self, run_id: str) -> Checkpoint:
        """Return the checkpoint for one run.

        Args:
            run_id: The run's identity.

        Returns:
            The checkpoint.

        Raises:
            CheckpointError: If there is none.
        """
        try:
            return self._items[run_id]
        except KeyError as error:
            message = "no checkpoint is stored for that run"
            raise CheckpointError(
                message, context={"run_id": run_id, "known": sorted(self._items)}, cause=error
            ) from error

    def has(self, run_id: str) -> bool:
        """Return whether a checkpoint exists for one run."""
        return run_id in self._items

    def list_runs(self) -> tuple[str, ...]:
        """Return every run identity with a stored checkpoint, sorted."""
        return tuple(sorted(self._items))

    def __len__(self) -> int:
        """Return how many checkpoints are held."""
        return len(self._items)

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"InMemoryCheckpointStore({len(self._items)} run(s))"


class FilesystemCheckpointStore:
    """Keeps checkpoints as canonical JSON files in a directory.

    One file per run, named by run identity, so the directory can be listed from a
    shell, committed to version control and diffed. Writes go to a temporary file and
    are renamed into place, so a process that dies mid-write leaves the previous
    checkpoint intact rather than a half-written one - a truncated checkpoint would
    fail its own digest check and cost the run it was protecting.

    Example:
        >>> import tempfile
        >>> with tempfile.TemporaryDirectory() as directory:
        ...     store = FilesystemCheckpointStore(directory)
        ...     store.list_runs()
        ()
    """

    __slots__ = ("_root",)

    def __init__(self, root: Path | str) -> None:
        """Build a store over a directory.

        Args:
            root: The directory. Created if absent.

        Raises:
            CheckpointError: If the directory cannot be created.
        """
        self._root = Path(root)
        try:
            self._root.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            message = "the checkpoint directory cannot be created"
            raise CheckpointError(
                message, context={"path": str(self._root)}, cause=error
            ) from error

    @property
    def root(self) -> Path:
        """Return the directory checkpoints live in."""
        return self._root

    def _path(self, run_id: str) -> Path:
        """Return the file one run's checkpoint lives in.

        Args:
            run_id: The run's identity.

        Returns:
            The path. Run identities are ``rr-`` plus a hex digest, so they are always
            safe filenames; the check is here anyway because a caller can pass any
            string.

        Raises:
            CheckpointError: If the identity is not a safe filename.
        """
        if not run_id or "/" in run_id or "\\" in run_id or run_id in {".", ".."}:
            message = "that is not a usable run identity"
            raise CheckpointError(message, context={"run_id": run_id})
        return self._root / f"{run_id}.json"

    def put(self, checkpoint: Checkpoint) -> None:
        """Store a checkpoint, replacing any earlier one for the same run.

        Args:
            checkpoint: The checkpoint.

        Raises:
            CheckpointError: If it cannot be written.
        """
        path = self._path(checkpoint.run.run_id)
        temporary = path.with_suffix(".json.tmp")
        try:
            temporary.write_text(checkpoint.to_json(), encoding="utf-8")
            temporary.replace(path)
        except OSError as error:
            message = "the checkpoint cannot be written"
            raise CheckpointError(message, context={"path": str(path)}, cause=error) from error

    def get(self, run_id: str) -> Checkpoint:
        """Return the checkpoint for one run.

        Args:
            run_id: The run's identity.

        Returns:
            The checkpoint.

        Raises:
            CheckpointError: If there is none, or it cannot be read.
            CheckpointIncompatibleError: If its digest does not match its content.
        """
        path = self._path(run_id)
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError as error:
            message = "no checkpoint is stored for that run"
            raise CheckpointError(
                message, context={"run_id": run_id, "path": str(path)}, cause=error
            ) from error
        except OSError as error:
            message = "the checkpoint cannot be read"
            raise CheckpointError(message, context={"path": str(path)}, cause=error) from error
        return Checkpoint.from_json(text)

    def has(self, run_id: str) -> bool:
        """Return whether a checkpoint exists for one run."""
        return self._path(run_id).is_file()

    def list_runs(self) -> tuple[str, ...]:
        """Return every run identity with a stored checkpoint, sorted."""
        return tuple(sorted(path.stem for path in self._root.glob("*.json")))

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"FilesystemCheckpointStore({str(self._root)!r})"


def resumable_steps(
    checkpoint: Checkpoint,
    *,
    reuse: bool = True,
    expected_identities: Mapping[str, str] | None = None,
) -> tuple[str, ...]:
    """Return the steps a resume may take from the checkpoint rather than rerun.

    Args:
        checkpoint: What was stored.
        reuse: Whether the policy permits reuse at all. ``False`` returns nothing,
            which is how a caller asks for everything to be rerun.
        expected_identities: The stage identities the resuming run derives for each
            step, by name. A stored stage whose identity differs is *not* reusable:
            its upstream outputs changed, so it is different work. Omitted means "do
            not check", which is only right when the caller has already checked.

    Returns:
        The step names, in the order they appear in the checkpoint.

    Example:
        >>> from aqrp.research.enums import StageKind
        >>> from aqrp.research.objective import ResearchObjective
        >>> from aqrp.research.plan import ResearchPlan
        >>> from aqrp.research.run import ResearchRun
        >>> from aqrp.research.stage import StageSpec
        >>> from aqrp.research.step import ResearchStep
        >>> plan = ResearchPlan(
        ...     objective=ResearchObjective(question="q"),
        ...     steps=(
        ...         ResearchStep(
        ...             name="a", stage=StageSpec(kind=StageKind.CUSTOM, operation="noop")
        ...         ),
        ...     ),
        ... )
        >>> done = StageResult(
        ...     step="a",
        ...     step_id="rs-a",
        ...     stage_id="sg-a",
        ...     state=StageState.COMPLETED,
        ...     attempts=1,
        ... )
        >>> checkpoint = Checkpoint.of(
        ...     plan, ResearchRun.create(plan), stages=(done,), budget=BudgetConsumption()
        ... )
        >>> resumable_steps(checkpoint)
        ('a',)
        >>> resumable_steps(checkpoint, reuse=False)
        ()
        >>> resumable_steps(checkpoint, expected_identities={"a": "sg-different"})
        ()
    """
    if not reuse:
        return ()
    reusable: list[str] = []
    for result in checkpoint.stages:
        if result.state is not StageState.COMPLETED:
            continue
        if expected_identities is not None:
            expected = expected_identities.get(result.step)
            if expected is not None and result.stage_id and expected != result.stage_id:
                continue
        reusable.append(result.step)
    return tuple(reusable)
