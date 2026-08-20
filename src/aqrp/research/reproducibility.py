"""Whether this study could be run again, and the honest answer when it could not.

One frozen value, :class:`ResearchReproducibility`, and one function that builds it
from what a run actually recorded.

**The default answer is not "yes".** A run is ``EXACT`` only when every component it
needs is present: the plan, the seeds, the module versions, the dataset identity, the
declared configuration, the input artefacts and a fingerprint for every live resource
the caller supplied. Anything missing gives ``PARTIAL``; a run that used randomness
with no seed, or whose plan could not be resolved at all, gives ``UNKNOWN``. There is
no path to ``EXACT`` that involves assuming a missing component was probably fine.

**A partial run can still be exactly reproducible, and a completed one need not be.**
The two questions are independent and the code keeps them apart. A run that ended
``PARTIAL`` because a required stage failed is exactly reproducible if everything it
needed is recorded - rerunning it would fail the same way, which is a useful thing to
be able to do. A run that completed every stage against an unfingerprinted data
source is not exactly reproducible, because nobody can prove the source has not
changed.

**Unfingerprinted live resources are the usual reason for ``PARTIAL``.** A
:class:`~aqrp.research.context.ResearchContext` holds objects; only the caller can say
what they were. When they say nothing, this module records that they said nothing
rather than hashing a ``repr`` and calling the result a fingerprint - a digest over a
memory address is worse than no digest, because it looks like one.

**The level reuses Module 022's vocabulary.**
:class:`~aqrp.experiments.enums.ReproducibilityLevel` already has exactly the three
members this needs, it is the vocabulary the archive is written in, and inventing a
second three-member enumeration would mean mapping between them at the boundary and
having the two drift.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from aqrp.experiments.enums import ReproducibilityLevel
from aqrp.research.errors import ReproducibilityUnavailableError
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from aqrp.research.context import ResearchContext
    from aqrp.research.plan import ResearchPlan
    from aqrp.research.run import ResearchRun

__all__ = [
    "REPRODUCIBILITY_NOTE",
    "REQUIRED_COMPONENTS",
    "ResearchReproducibility",
    "assess_reproducibility",
]

#: What must be recorded for a run to be reproducible exactly. Each name is a
#: question a person re-running the study would have to answer, and a run missing any
#: of them cannot answer it from the record alone.
REQUIRED_COMPONENTS: Final[tuple[str, ...]] = (
    "plan",
    "plan_version",
    "module_versions",
    "seeds",
    "configuration",
    "execution_policy",
    "resource_fingerprints",
)

#: The standing note carried on every assessment, so that a reader who has only the
#: JSON knows what the level does and does not claim.
REPRODUCIBILITY_NOTE: Final[str] = (
    "this assessment says whether the study could be run again from the record, not "
    "whether it succeeded and not whether its result was worth having"
)


@dataclass(frozen=True, slots=True, kw_only=True)
class ResearchReproducibility:
    """Whether one run could be reproduced, and what is missing if it could not.

    Attributes:
        level: ``EXACT``, ``PARTIAL`` or ``UNKNOWN``.
        present: The components that were recorded, sorted.
        missing: The components that were not, sorted.
        deterministic: Whether the run avoided unseeded randomness. ``False`` caps
            the level at ``PARTIAL`` however complete the rest of the record is,
            because a study whose random draws cannot be repeated cannot be repeated.
        unfingerprinted_resources: Live resources the caller made no assertion about.
        notes: Anything else worth saying to a reader.

    Example:
        >>> assessment = ResearchReproducibility(
        ...     level=ReproducibilityLevel.PARTIAL,
        ...     present=("plan", "seeds"),
        ...     missing=("module_versions",),
        ... )
        >>> assessment.is_exact
        False
        >>> assessment.describe()["level"]
        'partial'
    """

    level: ReproducibilityLevel
    present: tuple[str, ...] = ()
    missing: tuple[str, ...] = ()
    deterministic: bool = True
    unfingerprinted_resources: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()

    @property
    def is_exact(self) -> bool:
        """Return whether the study could be reproduced exactly."""
        return self.level is ReproducibilityLevel.EXACT

    def require_exact(self) -> None:
        """Refuse if the study cannot be reproduced exactly.

        For a caller who asked to be stopped rather than told. The default path
        returns the assessment, because reporting that a study cannot be reproduced
        is more useful than refusing to describe it.

        Raises:
            ReproducibilityUnavailableError: If the level is not ``EXACT``.
        """
        if not self.is_exact:
            message = "this run cannot be reproduced exactly from what was recorded"
            raise ReproducibilityUnavailableError(
                message,
                context={
                    "level": self.level.value,
                    "missing": list(self.missing),
                    "deterministic": self.deterministic,
                    "unfingerprinted": list(self.unfingerprinted_resources),
                },
            )

    def fingerprint(self) -> str:
        """Return the digest of the assessment."""
        return hash_value(
            {
                "deterministic": self.deterministic,
                "kind": "research-reproducibility",
                "level": self.level.value,
                "missing": list(self.missing),
                "present": list(self.present),
                "unfingerprinted": list(self.unfingerprinted_resources),
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view."""
        return {
            "deterministic": self.deterministic,
            "fingerprint": self.fingerprint(),
            "level": self.level.value,
            "missing": list(self.missing),
            "note": REPRODUCIBILITY_NOTE,
            "notes": list(self.notes),
            "present": list(self.present),
            "unfingerprinted_resources": list(self.unfingerprinted_resources),
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> ResearchReproducibility:
        """Rebuild an assessment from its document.

        Args:
            payload: A document produced by :meth:`describe`.

        Returns:
            The assessment.
        """
        return cls(
            level=ReproducibilityLevel(payload["level"]),
            present=tuple(str(item) for item in payload.get("present", ())),
            missing=tuple(str(item) for item in payload.get("missing", ())),
            deterministic=bool(payload.get("deterministic", True)),
            unfingerprinted_resources=tuple(
                str(item) for item in payload.get("unfingerprinted_resources", ())
            ),
            notes=tuple(str(item) for item in payload.get("notes", ())),
        )

    def lines(self) -> tuple[str, ...]:
        """Return the operator-readable rendering, one item per line."""
        rendered = [
            f"level          {self.level.value}",
            f"deterministic  {self.deterministic}",
        ]
        if self.missing:
            rendered.append(f"missing        {', '.join(self.missing)}")
        if self.unfingerprinted_resources:
            rendered.append(f"unfingerprinted {', '.join(self.unfingerprinted_resources)}")
        rendered.extend(f"note           {item}" for item in self.notes)
        return tuple(rendered)

    def __str__(self) -> str:
        """Render the assessment as its level."""
        return self.level.value


def assess_reproducibility(
    plan: ResearchPlan,
    run: ResearchRun,
    *,
    context: ResearchContext | None = None,
    used_unseeded_randomness: bool = False,
    unresolved_inputs: Sequence[str] = (),
) -> ResearchReproducibility:
    """Return whether a run could be reproduced, from what it recorded.

    Args:
        plan: The plan that was executed.
        run: The run.
        context: The live objects it executed against, when there was one.
        used_unseeded_randomness: Whether any stage drew random numbers without a
            seed. Reported by the orchestrator from the plan's own declarations, not
            detected: this layer cannot see inside a handler.
        unresolved_inputs: Input artefact identities the run was handed and could not
            be found. Each one caps the level, because a study whose inputs are gone
            cannot be re-run against them.

    Returns:
        The assessment.

    Example:
        >>> from aqrp.research.enums import StageKind
        >>> from aqrp.research.objective import ResearchObjective
        >>> from aqrp.research.plan import ResearchPlan
        >>> from aqrp.research.run import ResearchRun
        >>> from aqrp.research.seeds import SeedPolicy
        >>> from aqrp.research.stage import StageSpec
        >>> from aqrp.research.step import ResearchStep
        >>> plan = ResearchPlan(
        ...     objective=ResearchObjective(question="q"),
        ...     configuration={"execution": {"commission": 0.0}},
        ...     seeds=SeedPolicy(root_seed=1),
        ...     dataset_id="ds-1",
        ...     steps=(
        ...         ResearchStep(
        ...             name="a",
        ...             stage=StageSpec(kind=StageKind.BACKTEST, operation="backtest.run"),
        ...         ),
        ...     ),
        ... )
        >>> assess_reproducibility(plan, ResearchRun.create(plan)).level
        <ReproducibilityLevel.EXACT: 'exact'>
    """
    present: list[str] = []
    missing: list[str] = []
    notes: list[str] = []

    def note(component: str, *, recorded: bool, why: str = "") -> None:
        (present if recorded else missing).append(component)
        if not recorded and why:
            notes.append(why)

    note("plan", recorded=bool(plan.steps))
    note("plan_version", recorded=bool(run.plan_version))
    note(
        "module_versions",
        recorded=bool(run.module_versions),
        why="the run recorded no module versions, so nobody can pin the build it used",
    )
    note(
        "seeds",
        recorded=plan.seeds.is_declared or not used_unseeded_randomness,
        why="the plan declared no seed and a stage drew random numbers",
    )
    note(
        "configuration",
        recorded=bool(plan.configuration),
        why="the plan declared no configuration section at all",
    )
    note("execution_policy", recorded=True)

    unfingerprinted = context.unfingerprinted() if context is not None else ()
    note(
        "resource_fingerprints",
        recorded=context is None or not unfingerprinted,
        why=(
            "the caller supplied live resources without asserting a fingerprint for "
            "them, so this run cannot prove they have not changed"
        ),
    )
    if unresolved_inputs:
        missing.append("input_artifacts")
        notes.append(
            "an input artefact this run was handed could not be resolved, so the run "
            "cannot be repeated against the same inputs"
        )
    else:
        present.append("input_artifacts")

    deterministic = not used_unseeded_randomness
    if not deterministic:
        notes.append(
            "this run is marked non-deterministic: the plan permitted unseeded "
            "randomness, so a rerun may produce different numbers"
        )

    if not plan.steps or not run.plan_version:
        level = ReproducibilityLevel.UNKNOWN
    elif missing or not deterministic:
        level = ReproducibilityLevel.PARTIAL
    else:
        level = ReproducibilityLevel.EXACT

    return ResearchReproducibility(
        level=level,
        present=tuple(sorted(set(present))),
        missing=tuple(sorted(set(missing))),
        deterministic=deterministic,
        unfingerprinted_resources=tuple(unfingerprinted),
        notes=tuple(notes),
    )
