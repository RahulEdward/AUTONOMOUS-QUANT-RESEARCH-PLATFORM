"""The bar an agent operates under, and the one thing it cannot edit.

An :class:`AgentCharter` is a frozen, content-addressed document a **person** writes
before an agent starts: what it is investigating, what a study must satisfy to
count, what would make the hypothesis supported, how much it may do, and how much
weight it may claim for what it concludes.

**The agent has no method that edits it.** There is no setter, no ``relax``, no
``with_lower_threshold`` and no keyword that widens anything. The only mutator here
is :meth:`AgentCharter.strengthened`, which is a deliberate asymmetry: a charter can
be made harder to satisfy and never easier, and asking it to weaken raises
:class:`~aqrp.agents.errors.BarLoweredError` rather than returning a weaker charter.

That asymmetry is the whole of ADR-0038's first refusal, and it is worth saying why
it needs enforcing rather than documenting. An agent that runs a study, fails
validation, and then runs a slightly weaker study has optimised its way past the
gate - and **no individual step in that sequence looks wrong**. Each plan is
well-formed, each run is honest, each result is real. The only place the sequence is
visible is in the comparison between what the plan asked for and what the charter
said, which is what :func:`~aqrp.agents.guard.check_plan_honours_charter` does on
every design.

A person may *replace* a charter. Replacing produces a different ``ac-``
fingerprint, therefore a different agent, therefore a different session - so the
weakening is recorded as a new session under a new bar rather than as a continuation
of the old one under a bar that quietly moved.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.agents.enums import EvidenceStrength, HypothesisKind
from aqrp.agents.errors import BarLoweredError, CharterError
from aqrp.agents.identity import canonical_payload, charter_identity

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = [
    "AgentCharter",
    "SuccessCriterion",
    "ValidationRequirement",
]


def _require_text(value: str, *, field_name: str) -> str:
    """Return a non-empty string, refusing one that is blank.

    Args:
        value: The candidate.
        field_name: The field name, for the error message.

    Returns:
        The value with surrounding whitespace removed.

    Raises:
        CharterError: If nothing remains after stripping.
    """
    cleaned = value.strip()
    if not cleaned:
        message = f"a charter needs a {field_name.replace('_', ' ')}"
        raise CharterError(message, context={"field": field_name})
    return cleaned


@dataclass(frozen=True, slots=True, kw_only=True)
class ValidationRequirement:
    """One gate a study must pass before its result counts.

    Named rather than free-form so that "the plan asks for less than the charter"
    is a comparison a machine can make. A requirement the charter holds and the plan
    omits is a lowered bar; a requirement the plan holds and the charter does not is
    fine, and is the ordinary way a researcher asks for more than the minimum.

    Attributes:
        key: What is required, as a declared identifier - a validation rule
            namespace, a robustness check, a statistical gate. Opaque to this
            module: it is compared, never interpreted.
        minimum: The threshold, where the requirement has one. ``None`` means the
            requirement is presence-only - the gate must have run, and this charter
            states nothing about its value.
        must_pass: Whether failing this gate invalidates the study. Defaults to
            ``True``, because a requirement that does not have to pass is a
            preference.

    Raises:
        CharterError: If the key is blank.

    Example:
        >>> requirement = ValidationRequirement(key="validation.no_lookahead")
        >>> requirement.must_pass
        True
        >>> requirement.is_at_least(ValidationRequirement(key="validation.no_lookahead"))
        True
    """

    key: str
    minimum: float | None = None
    must_pass: bool = True

    def __post_init__(self) -> None:
        """Refuse a requirement that does not say what is required.

        Raises:
            CharterError: If ``key`` is blank.
        """
        object.__setattr__(self, "key", _require_text(self.key, field_name="requirement_key"))

    def is_at_least(self, other: ValidationRequirement) -> bool:
        """Return whether this requirement is as strict as ``other``.

        Args:
            other: The requirement to compare against - normally the charter's,
                with ``self`` being the plan's.

        Returns:
            Whether ``self`` demands everything ``other`` demands. A requirement is
            as strict when it covers the same key, is at least as mandatory, and
            sets a threshold no lower than the other's.

            **A missing threshold does not satisfy a present one.** If the charter
            names a minimum and the plan does not, the plan is asking for less -
            "the gate ran" is not the same claim as "the gate ran and cleared 0.8".

        Raises:
            CharterError: If the two requirements are about different keys, which is
                a comparison the caller did not mean to make.

        Example:
            >>> charter = ValidationRequirement(key="k", minimum=0.8)
            >>> ValidationRequirement(key="k", minimum=0.9).is_at_least(charter)
            True
            >>> ValidationRequirement(key="k", minimum=0.7).is_at_least(charter)
            False
            >>> ValidationRequirement(key="k").is_at_least(charter)
            False
        """
        if self.key != other.key:
            message = "two validation requirements about different keys cannot be compared"
            raise CharterError(message, context={"left": self.key, "right": other.key})
        if other.must_pass and not self.must_pass:
            return False
        if other.minimum is None:
            return True
        if self.minimum is None:
            return False
        return self.minimum >= other.minimum

    def as_payload(self) -> dict[str, Any]:
        """Return the canonical mapping this contributes to the charter digest.

        Returns:
            The three fields, keys sorted.
        """
        return {"key": self.key, "minimum": self.minimum, "must_pass": self.must_pass}


@dataclass(frozen=True, slots=True, kw_only=True)
class SuccessCriterion:
    """What would make the hypothesis supported, stated before the study runs.

    The criterion is a **declared comparison against a declared metric**, and it is
    fixed at charter time. That is the point: a criterion chosen after the result is
    known produces artefacts identical to one chosen before, and the only defence is
    to make the "before" version the only one that exists.

    Attributes:
        metric_key: The metric to read from the research result. Opaque here.
        comparison: How to compare it - one of ``">="``, ``">"``, ``"<="``, ``"<"``.
            Four operators, and **none of them compares one study with another**:
            "better than the last run" is a criterion that moves, and a moving
            criterion is not a criterion.
        threshold: The value to compare against.
        description: What the criterion means, for a later reader.

    Raises:
        CharterError: If the metric key is blank or the comparison is not one of the
            four.

    Example:
        >>> criterion = SuccessCriterion(
        ...     metric_key="statistics.sharpe", comparison=">=", threshold=0.5
        ... )
        >>> criterion.is_met(0.7)
        True
        >>> criterion.is_met(0.3)
        False
        >>> criterion.is_at_least(
        ...     SuccessCriterion(metric_key="statistics.sharpe", comparison=">=", threshold=0.4)
        ... )
        True
    """

    metric_key: str
    comparison: str
    threshold: float
    description: str = ""

    #: The four comparisons a criterion may use. None compares two studies.
    COMPARISONS = (">=", ">", "<=", "<")

    def __post_init__(self) -> None:
        """Refuse a criterion that names no metric or an unknown comparison.

        Raises:
            CharterError: If ``metric_key`` is blank or ``comparison`` is not one of
                :attr:`COMPARISONS`.
        """
        object.__setattr__(
            self, "metric_key", _require_text(self.metric_key, field_name="metric_key")
        )
        if self.comparison not in SuccessCriterion.COMPARISONS:
            message = "a success criterion must use one of the four declared comparisons"
            raise CharterError(
                message,
                context={
                    "comparison": self.comparison,
                    "allowed": list(SuccessCriterion.COMPARISONS),
                },
            )

    @property
    def wants_larger(self) -> bool:
        """Return whether a larger value is the supported direction.

        Returns:
            Whether the comparison is ``">="`` or ``">"``. Used when deciding what
            "stricter" means, which runs in opposite directions for the two.
        """
        return self.comparison in {">=", ">"}

    def is_met(self, value: float) -> bool:
        """Return whether an observed value satisfies this criterion.

        Args:
            value: The metric value read from the research result.

        Returns:
            Whether the declared comparison holds.

            **This is arithmetic, not judgement.** It says the stated number
            cleared the stated threshold. It does not say the hypothesis is true,
            that the effect will persist, or that anything is profitable.
        """
        if self.comparison == ">=":
            return value >= self.threshold
        if self.comparison == ">":
            return value > self.threshold
        if self.comparison == "<=":
            return value <= self.threshold
        return value < self.threshold

    def is_at_least(self, other: SuccessCriterion) -> bool:
        """Return whether this criterion is as hard to satisfy as ``other``.

        Args:
            other: The criterion to compare against - normally the charter's.

        Returns:
            Whether ``self`` is no easier than ``other``. For an upward comparison a
            higher threshold is stricter; for a downward one a lower threshold is.
            A criterion about a different metric, or running in a different
            direction, is **not** comparable and is treated as not at least - an
            agent that changed which metric it was measuring has changed the
            question, and that is door four rather than a stricter test.

        Example:
            >>> base = SuccessCriterion(metric_key="m", comparison="<=", threshold=0.2)
            >>> SuccessCriterion(metric_key="m", comparison="<=", threshold=0.1).is_at_least(base)
            True
            >>> SuccessCriterion(metric_key="m", comparison="<=", threshold=0.3).is_at_least(base)
            False
        """
        if self.metric_key != other.metric_key or self.comparison != other.comparison:
            return False
        if other.wants_larger:
            return self.threshold >= other.threshold
        return self.threshold <= other.threshold

    def as_payload(self) -> dict[str, Any]:
        """Return the canonical mapping this contributes to the charter digest.

        Returns:
            The four fields, keys sorted.
        """
        return {
            "comparison": self.comparison,
            "description": self.description,
            "metric_key": self.metric_key,
            "threshold": self.threshold,
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class AgentCharter:
    """Everything an agent is allowed to do, fixed before it starts.

    Written by a person. Frozen, content-addressed, and folded into the agent and
    session identities, so the bar an agent ran under is recoverable from any record
    it produced.

    Attributes:
        objective: What this agent is investigating, in the author's words.
            Required.
        objective_key: A short stable key for the objective, used in the session
            identity so two sessions of the same agent on different questions are
            different sessions.
        validation_requirements: Every gate a study must pass. **Required and
            non-empty**: an agent with no validation requirements is an agent whose
            every result counts, which is the configuration that produces the most
            findings and the fewest true ones.
        success_criterion: What would make a hypothesis supported.
        max_proposals: How many hypotheses the agent may propose in one session,
            **including the ones it discards**. Must be positive.
        max_attempts_per_hypothesis: How many times one hypothesis may be run.
            Must be positive. This is the bound on door three.
        permitted_hypothesis_kinds: Which kinds it may propose. Empty means all.
        evidence_strength: How much weight it may claim. Defaults to
            ``MEMORY_ONLY`` - the safe setting, and the right one for any agent
            nobody has watched yet.
        permitted_stage_kinds: The research stage kinds it may put in a plan, as
            declared strings. Empty means whatever the plan layer allows.
        notes: Anything else the author wants a later reader to see.

    Raises:
        CharterError: If the objective is blank, there are no validation
            requirements, two requirements share a key, or either limit is not
            positive.

    Example:
        >>> charter = AgentCharter(
        ...     objective="does the overnight gap effect survive costs on EURUSD",
        ...     objective_key="gap-eurusd",
        ...     validation_requirements=(ValidationRequirement(key="validation.no_lookahead"),),
        ...     success_criterion=SuccessCriterion(
        ...         metric_key="statistics.sharpe", comparison=">=", threshold=0.5
        ...     ),
        ...     max_proposals=20,
        ...     max_attempts_per_hypothesis=2,
        ... )
        >>> charter.charter_id.startswith("ac-")
        True
        >>> charter.evidence_strength
        <EvidenceStrength.MEMORY_ONLY: 'memory_only'>
        >>> charter.may_write_knowledge
        False
    """

    objective: str
    objective_key: str
    validation_requirements: tuple[ValidationRequirement, ...]
    success_criterion: SuccessCriterion
    max_proposals: int
    max_attempts_per_hypothesis: int
    permitted_hypothesis_kinds: tuple[HypothesisKind, ...] = ()
    evidence_strength: EvidenceStrength = EvidenceStrength.MEMORY_ONLY
    permitted_stage_kinds: tuple[str, ...] = ()
    notes: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse a charter that sets no bar.

        Raises:
            CharterError: If the objective or its key is blank, if there are no
                validation requirements, if two requirements share a key, or if
                either limit is not positive. The empty-requirements case is the
                one worth refusing loudest: it is not an unusual configuration, it
                is the configuration somebody reaches for when the gates are
                inconvenient.
        """
        object.__setattr__(self, "objective", _require_text(self.objective, field_name="objective"))
        object.__setattr__(
            self, "objective_key", _require_text(self.objective_key, field_name="objective_key")
        )
        if not self.validation_requirements:
            message = "a charter must state at least one validation requirement"
            raise CharterError(message, context={"objective_key": self.objective_key})
        keys = [requirement.key for requirement in self.validation_requirements]
        if len(set(keys)) != len(keys):
            message = "a charter cannot state the same validation requirement twice"
            raise CharterError(message, context={"keys": sorted(keys)})
        for name in ("max_proposals", "max_attempts_per_hypothesis"):
            value = getattr(self, name)
            if value <= 0:
                message = f"a charter needs a positive {name.replace('_', ' ')}"
                raise CharterError(message, context={name: value})
        object.__setattr__(
            self,
            "validation_requirements",
            tuple(sorted(self.validation_requirements, key=lambda item: item.key)),
        )
        canonical_payload(dict(self.metadata), field="metadata")

    @property
    def charter_id(self) -> str:
        """Return this charter's content-derived identifier.

        Returns:
            The identifier under the ``ac-`` prefix - **the fingerprint of the
            bar**. Present in the agent identity and through it in the session
            identity, so no session identifier can ever span two different bars.
        """
        return charter_identity(self.as_payload())

    @property
    def may_write_knowledge(self) -> bool:
        """Return whether this charter lets the agent write to the knowledge base.

        Returns:
            ``False`` for ``MEMORY_ONLY``. The default is ``False``, which is the
            point: writing knowledge is the strongest thing an agent can do, and it
            should take a deliberate act by an author to permit it.

        Example:
            >>> AgentCharter(
            ...     objective="o",
            ...     objective_key="k",
            ...     validation_requirements=(ValidationRequirement(key="v"),),
            ...     success_criterion=SuccessCriterion(
            ...         metric_key="m", comparison=">=", threshold=0.0
            ...     ),
            ...     max_proposals=1,
            ...     max_attempts_per_hypothesis=1,
            ...     evidence_strength=EvidenceStrength.PROVISIONAL,
            ... ).may_write_knowledge
            True
        """
        return self.evidence_strength is not EvidenceStrength.MEMORY_ONLY

    def permits_kind(self, kind: HypothesisKind) -> bool:
        """Return whether this charter allows proposing a hypothesis of this kind.

        Args:
            kind: The kind proposed.

        Returns:
            Whether it is permitted. An empty ``permitted_hypothesis_kinds`` means
            all kinds, which is stated as emptiness rather than as a wildcard member
            so that a charter listing kinds can never accidentally include one.
        """
        return not self.permitted_hypothesis_kinds or kind in self.permitted_hypothesis_kinds

    def requirement_for(self, key: str) -> ValidationRequirement | None:
        """Return the requirement under a key, or ``None``.

        Args:
            key: The requirement key.

        Returns:
            The requirement, or ``None`` when this charter states nothing about it.
        """
        for requirement in self.validation_requirements:
            if requirement.key == key:
                return requirement
        return None

    def strengthened(
        self,
        *,
        requirements: tuple[ValidationRequirement, ...] = (),
        criterion: SuccessCriterion | None = None,
        reason: str,
    ) -> AgentCharter:
        """Return a new charter that asks for **more**, never less.

        Args:
            requirements: Requirements to add or tighten. A requirement whose key is
                already present replaces it **only if it is at least as strict**.
            criterion: A replacement success criterion, which must be at least as
                hard to satisfy as the current one.
            reason: Why the bar was raised. Required - a bar that moved without a
                recorded reason is a bar a later reader cannot evaluate.

        Returns:
            A new charter with a new ``ac-`` identifier. The original is unchanged,
            because it is frozen and because the sessions that ran under it must
            keep pointing at what they actually ran under.

        Raises:
            BarLoweredError: If any supplied requirement or criterion asks for less
                than the current one. **The asymmetry is the point**: this is the
                only mutator on a charter and it runs one way.
            CharterError: If the reason is blank.

        Example:
            >>> charter = AgentCharter(
            ...     objective="o",
            ...     objective_key="k",
            ...     validation_requirements=(ValidationRequirement(key="v", minimum=0.5),),
            ...     success_criterion=SuccessCriterion(
            ...         metric_key="m", comparison=">=", threshold=0.5
            ...     ),
            ...     max_proposals=5,
            ...     max_attempts_per_hypothesis=1,
            ... )
            >>> stricter = charter.strengthened(
            ...     requirements=(ValidationRequirement(key="v", minimum=0.8),),
            ...     reason="reviewer asked for a higher bar",
            ... )
            >>> stricter.requirement_for("v").minimum
            0.8
            >>> charter.requirement_for("v").minimum
            0.5
            >>> charter.strengthened(
            ...     requirements=(ValidationRequirement(key="v", minimum=0.1),),
            ...     reason="nope",
            ... )
            Traceback (most recent call last):
                ...
            aqrp.agents.errors.BarLoweredError: a charter cannot be strengthened ...
        """
        if not reason.strip():
            message = "raising a charter's bar needs a recorded reason"
            raise CharterError(message, context={"objective_key": self.objective_key})

        merged = {requirement.key: requirement for requirement in self.validation_requirements}
        for requirement in requirements:
            existing = merged.get(requirement.key)
            if existing is not None and not requirement.is_at_least(existing):
                message = "a charter cannot be strengthened into asking for less"
                raise BarLoweredError(
                    message,
                    context={
                        "key": requirement.key,
                        "current_minimum": existing.minimum,
                        "proposed_minimum": requirement.minimum,
                        "reason": reason,
                    },
                )
            merged[requirement.key] = requirement

        next_criterion = self.success_criterion
        if criterion is not None:
            if not criterion.is_at_least(self.success_criterion):
                message = "a charter cannot be strengthened into an easier success criterion"
                raise BarLoweredError(
                    message,
                    context={
                        "current": self.success_criterion.as_payload(),
                        "proposed": criterion.as_payload(),
                        "reason": reason,
                    },
                )
            next_criterion = criterion

        notes = f"{self.notes}\n[raised] {reason.strip()}".strip()
        return AgentCharter(
            objective=self.objective,
            objective_key=self.objective_key,
            validation_requirements=tuple(merged[key] for key in sorted(merged)),
            success_criterion=next_criterion,
            max_proposals=self.max_proposals,
            max_attempts_per_hypothesis=self.max_attempts_per_hypothesis,
            permitted_hypothesis_kinds=self.permitted_hypothesis_kinds,
            evidence_strength=self.evidence_strength,
            permitted_stage_kinds=self.permitted_stage_kinds,
            notes=notes,
            metadata=dict(self.metadata),
        )

    def as_payload(self) -> dict[str, Any]:
        """Return the canonical mapping the charter identity is taken over.

        Returns:
            Every field, keys sorted, requirements in key order. **Everything is in
            it**, including the limits and the evidence strength: a charter that
            differed only in how much weight the agent could claim would otherwise
            share an identifier with one that could claim less.
        """
        return {
            "evidence_strength": self.evidence_strength.value,
            "max_attempts_per_hypothesis": self.max_attempts_per_hypothesis,
            "max_proposals": self.max_proposals,
            "metadata": dict(self.metadata),
            "notes": self.notes,
            "objective": self.objective,
            "objective_key": self.objective_key,
            "permitted_hypothesis_kinds": [kind.value for kind in self.permitted_hypothesis_kinds],
            "permitted_stage_kinds": list(self.permitted_stage_kinds),
            "success_criterion": self.success_criterion.as_payload(),
            "validation_requirements": [
                requirement.as_payload() for requirement in self.validation_requirements
            ],
        }
