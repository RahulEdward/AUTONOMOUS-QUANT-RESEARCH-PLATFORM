"""The five refusals, enforced rather than documented.

ADR-0038 names five doors that open by themselves in any autonomous research loop.
None of them requires bad intent; each is what you get if you write the obvious
implementation. This module is where each one is nailed shut, and every check here
**refuses** rather than repairing, clamping or warning.

That is worth stating plainly, because repairing is the tempting option and it is
the wrong one in every case. An agent that submitted a weak plan and had it silently
strengthened produces a record showing it asked for the strong one. The weak request
is evidence; repairing it destroys the evidence and leaves an audit trail that says
the opposite of what happened.

**Door 1 - lowering the bar.** :func:`check_plan_honours_charter`. Every design
compares the plan's validation requirements and success criterion against the
charter's, and a plan asking for less raises
:class:`~aqrp.agents.errors.BarLoweredError`.

**Door 2 - hidden search.** :func:`check_trial_count_reported`. A conclusion
recorded without a trial count, or with one lower than the proposal ledger holds,
raises :class:`~aqrp.agents.errors.HiddenSearchError`. Discarded proposals count;
they are the ones that would otherwise vanish.

**Door 3 - retrying until significant.** :func:`check_attempts_remaining`. Bounded
by the charter, and exhaustion is *recorded* as a termination reason rather than
raised - a session that stopped because it had done what it was funded to do has
not failed.

**Door 4 - post-hoc rewriting.** :func:`check_hypothesis_unchanged`. An
interpretation recorded against a hypothesis whose fingerprint has moved since it
was proposed raises :class:`~aqrp.agents.errors.HypothesisError`.

**Door 5 - unattributable conclusions.** :func:`check_conclusion_is_attributable`.
An agent's conclusion is an inference by an agent, and there is no path here to
``OBSERVED``: this module never supplies itself as a witness.

Finally, :func:`verify_no_inference_surface` walks this package's own public surface
and refuses any name claiming a capability the agent must not have. The fragment
list is deliberately blunt, and the trade is the same one Module 026 makes: a false
positive costs a rename, and a false negative costs a judgement nobody can
attribute.
"""

from __future__ import annotations

import importlib
import inspect
from typing import TYPE_CHECKING, Final

from aqrp.agents.enums import EvidenceStrength
from aqrp.agents.errors import (
    BarLoweredError,
    ForbiddenCapabilityError,
    HiddenSearchError,
    HypothesisError,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from aqrp.agents.charter import AgentCharter, SuccessCriterion, ValidationRequirement
    from aqrp.agents.hypothesis import Hypothesis
    from aqrp.agents.proposal import Proposal, ProposalLedger

__all__ = [
    "FORBIDDEN_CAPABILITIES",
    "FORBIDDEN_NAME_FRAGMENTS",
    "JUDGEMENT_LAYER",
    "PERMITTED_NAMES",
    "check_attempts_remaining",
    "check_conclusion_is_attributable",
    "check_evidence_strength_permitted",
    "check_hypothesis_unchanged",
    "check_plan_honours_charter",
    "check_trial_count_reported",
    "verify_no_inference_surface",
]

#: Where a judgement this module refuses to make actually belongs.
JUDGEMENT_LAYER: Final[str] = (
    "the person who wrote the charter, or Module 021 for search and Module 019 for "
    "multiple-testing correction"
)

#: What Module 027 must not do, in words, for the error context.
FORBIDDEN_CAPABILITIES: Final[tuple[str, ...]] = (
    "lowering a validation requirement it was given",
    "loosening a success criterion after seeing a result",
    "reporting fewer trials than it proposed",
    "discarding a proposal without recording it",
    "re-running a hypothesis without counting the attempt",
    "changing a hypothesis after the result is known",
    "ranking or scoring hypotheses, proposals or results",
    "selecting a best, optimal, winning or most promising candidate",
    "deciding a profitability threshold",
    "fitting a model to choose what to run next",
    "searching a parameter space outside Module 021",
    "generating or mutating a strategy",
    "calling a language model",
    "embedding or comparing anything semantically",
    "asserting its own conclusion as an observation",
    "writing knowledge a charter did not permit",
    "running an unbounded loop",
)

#: Names this package may expose despite matching a forbidden fragment.
#:
#: Empty, and intended to stay that way. Module 026 needed one exemption because §3
#: of its contract required a ``stated_confidence`` field; nothing in this module's
#: vocabulary needs a word from the forbidden list, and an exemption added here
#: would be the first step in the argument that ends with a ranking function.
PERMITTED_NAMES: Final[frozenset[str]] = frozenset()

#: Name fragments claiming a capability this module must not have.
#:
#: Blunt on purpose, and chosen not to collide with this package's own vocabulary:
#: ``SELECTED`` is a proposal status and is not matched, whereas ``select_best``
#: would be; ``EvidenceStrength`` is a charter-declared label and is not matched,
#: whereas ``strength_score`` would be; ``counts_as_trial`` and ``trial_count`` are
#: the honest arithmetic this module exists to do.
FORBIDDEN_NAME_FRAGMENTS: Final[tuple[str, ...]] = (
    "auto_approve",
    "bayesian",
    "best_",
    "_best",
    "chat_complet",
    "cluster",
    "embed_",
    "embedding",
    "evolutionary",
    "fit_model",
    "generate_parameter",
    "generate_strategy",
    "genetic",
    "gpt",
    "learned_",
    "llm",
    "lower_bar",
    "most_promising",
    "most_useful",
    "mutate_strategy",
    "nearest_neighbour",
    "optimal",
    "optimise",
    "optimize",
    "override_charter",
    "pick_best",
    "profitab",
    "prompt_",
    "rank_",
    "_rank",
    "recommend",
    "reinforcement",
    "relax_",
    "score_",
    "_score",
    "select_best",
    "semantic_search",
    "similarity",
    "skip_validation",
    "surrogate",
    "train_",
    "vector_search",
    "weaken",
    "widen_",
    "winner",
)


def check_plan_honours_charter(
    *,
    plan_requirements: Sequence[ValidationRequirement],
    charter: AgentCharter,
    criterion: SuccessCriterion | None = None,
    subject: str = "",
) -> None:
    """Refuse a plan that asks for less than the charter declares.

    Args:
        plan_requirements: What the plan asks for, extracted by the planner.
        charter: The bar the agent operates under.
        criterion: The success criterion the plan would use, when it differs from
            the charter's. ``None`` means the charter's is used, which is the normal
            case and the safe one.
        subject: What is being checked, for the error context.

    Raises:
        BarLoweredError: If any charter requirement is absent from the plan, if a
            present one is weaker, or if the criterion is easier to satisfy.

            **Absence counts as weakening.** A charter requirement the plan simply
            omits is the most natural way to lower a bar, and it is the one that
            looks least like a change: the plan is well-formed, it just asks one
            fewer question.

    Example:
        >>> from aqrp.agents.charter import (
        ...     AgentCharter,
        ...     SuccessCriterion,
        ...     ValidationRequirement,
        ... )
        >>> charter = AgentCharter(
        ...     objective="o",
        ...     objective_key="k",
        ...     validation_requirements=(ValidationRequirement(key="v", minimum=0.8),),
        ...     success_criterion=SuccessCriterion(metric_key="m", comparison=">=", threshold=0.5),
        ...     max_proposals=5,
        ...     max_attempts_per_hypothesis=2,
        ... )
        >>> check_plan_honours_charter(
        ...     plan_requirements=(ValidationRequirement(key="v", minimum=0.9),),
        ...     charter=charter,
        ... )
        >>> check_plan_honours_charter(
        ...     plan_requirements=(ValidationRequirement(key="v", minimum=0.4),),
        ...     charter=charter,
        ... )
        Traceback (most recent call last):
            ...
        aqrp.agents.errors.BarLoweredError: a plan asks for less validation ...
        >>> check_plan_honours_charter(plan_requirements=(), charter=charter)
        Traceback (most recent call last):
            ...
        aqrp.agents.errors.BarLoweredError: a plan omits a validation requirement ...
    """
    by_key = {requirement.key: requirement for requirement in plan_requirements}
    for required in charter.validation_requirements:
        offered = by_key.get(required.key)
        if offered is None:
            message = "a plan omits a validation requirement its charter declares"
            raise BarLoweredError(
                message,
                context={
                    "missing_key": required.key,
                    "charter_id": charter.charter_id,
                    "subject": subject,
                    "judgement_belongs_to": JUDGEMENT_LAYER,
                },
            )
        if not offered.is_at_least(required):
            message = "a plan asks for less validation than its charter declares"
            raise BarLoweredError(
                message,
                context={
                    "key": required.key,
                    "charter_minimum": required.minimum,
                    "plan_minimum": offered.minimum,
                    "charter_must_pass": required.must_pass,
                    "plan_must_pass": offered.must_pass,
                    "charter_id": charter.charter_id,
                    "subject": subject,
                },
            )

    if criterion is not None and not criterion.is_at_least(charter.success_criterion):
        message = "a plan uses an easier success criterion than its charter declares"
        raise BarLoweredError(
            message,
            context={
                "charter_criterion": charter.success_criterion.as_payload(),
                "plan_criterion": criterion.as_payload(),
                "charter_id": charter.charter_id,
                "subject": subject,
            },
        )


def check_trial_count_reported(*, reported: int, ledger: ProposalLedger) -> None:
    """Refuse a conclusion that under-reports what was tried.

    Args:
        reported: The trial count about to be recorded.
        ledger: The session's proposal ledger.

    Raises:
        HiddenSearchError: If the reported count is negative, or lower than the
            ledger's own count.

            A count **higher** than the ledger's is permitted: a caller who knows
            this session is one of several may honestly report a larger denominator,
            and the failure mode this guards against runs one way only.

    Example:
        >>> from aqrp.agents.enums import HypothesisKind
        >>> from aqrp.agents.hypothesis import Hypothesis
        >>> from aqrp.agents.proposal import ProposalLedger
        >>> ledger = ProposalLedger.of(
        ...     "as-1",
        ...     [
        ...         Hypothesis(kind=HypothesisKind.EFFECT_EXISTS, statement="a", metric_key="m"),
        ...         Hypothesis(kind=HypothesisKind.EFFECT_EXISTS, statement="b", metric_key="m"),
        ...     ],
        ... )
        >>> check_trial_count_reported(reported=2, ledger=ledger)
        >>> check_trial_count_reported(reported=1, ledger=ledger)
        Traceback (most recent call last):
            ...
        aqrp.agents.errors.HiddenSearchError: a conclusion reports fewer trials ...
    """
    if reported < 0:
        message = "a trial count cannot be negative"
        raise HiddenSearchError(message, context={"reported": reported})
    actual = ledger.trial_count
    if reported < actual:
        message = "a conclusion reports fewer trials than the proposal ledger holds"
        raise HiddenSearchError(
            message,
            context={
                "reported": reported,
                "ledger_trial_count": actual,
                "session_id": ledger.session_id,
                "judgement_belongs_to": JUDGEMENT_LAYER,
            },
        )


def check_attempts_remaining(
    *,
    hypothesis_id: str,
    ledger: ProposalLedger,
    charter: AgentCharter,
) -> bool:
    """Return whether this hypothesis may be run again under the charter.

    Args:
        hypothesis_id: The ``ah-`` identifier.
        ledger: The session's proposal ledger.
        charter: The bar.

    Returns:
        Whether the attempts so far are below the charter's
        ``max_attempts_per_hypothesis``.

        **This returns rather than raises**, and the distinction is deliberate:
        running out of attempts is not an error, it is a session doing what it was
        funded to do. The caller records
        :attr:`~aqrp.agents.enums.TerminationReason.ATTEMPTS_EXHAUSTED` and stops,
        exactly as Module 023 records budget exhaustion rather than raising it.

    Example:
        >>> from aqrp.agents.charter import (
        ...     AgentCharter,
        ...     SuccessCriterion,
        ...     ValidationRequirement,
        ... )
        >>> from aqrp.agents.enums import HypothesisKind
        >>> from aqrp.agents.hypothesis import Hypothesis
        >>> from aqrp.agents.proposal import ProposalLedger
        >>> charter = AgentCharter(
        ...     objective="o",
        ...     objective_key="k",
        ...     validation_requirements=(ValidationRequirement(key="v"),),
        ...     success_criterion=SuccessCriterion(metric_key="m", comparison=">=", threshold=0.0),
        ...     max_proposals=5,
        ...     max_attempts_per_hypothesis=1,
        ... )
        >>> hypothesis = Hypothesis(
        ...     kind=HypothesisKind.EFFECT_EXISTS, statement="s", metric_key="m"
        ... )
        >>> ledger = ProposalLedger.of("as-1", [hypothesis])
        >>> check_attempts_remaining(
        ...     hypothesis_id=hypothesis.hypothesis_id, ledger=ledger, charter=charter
        ... )
        True
    """
    return ledger.attempts_for(hypothesis_id) < charter.max_attempts_per_hypothesis


def check_hypothesis_unchanged(*, proposal: Proposal, hypothesis: Hypothesis) -> None:
    """Refuse an interpretation recorded against a hypothesis that moved.

    Args:
        proposal: The proposal as it was recorded, before the study ran.
        hypothesis: The hypothesis the interpretation is about.

    Raises:
        HypothesisError: If the fingerprints differ.

            The fingerprint was taken **before** any result existed. Adjusting the
            statement, the conditions or - most consequentially - the metric after
            seeing the outcome produces artefacts identical to those of an agent
            that had it right the first time, so this comparison is the only place
            the difference survives.

    Example:
        >>> from aqrp.agents.enums import HypothesisKind
        >>> from aqrp.agents.hypothesis import Hypothesis
        >>> from aqrp.agents.proposal import Proposal
        >>> original = Hypothesis(
        ...     kind=HypothesisKind.EFFECT_EXISTS, statement="s", metric_key="sharpe"
        ... )
        >>> proposal = Proposal(hypothesis=original, session_id="as-1", ordinal=0)
        >>> check_hypothesis_unchanged(proposal=proposal, hypothesis=original)
        >>> moved = Hypothesis(
        ...     kind=HypothesisKind.EFFECT_EXISTS, statement="s", metric_key="max_dd"
        ... )
        >>> check_hypothesis_unchanged(proposal=proposal, hypothesis=moved)
        Traceback (most recent call last):
            ...
        aqrp.agents.errors.HypothesisError: a hypothesis changed after it was proposed ...
    """
    proposed = proposal.hypothesis.hypothesis_id
    current = hypothesis.hypothesis_id
    if proposed != current:
        message = "a hypothesis changed after it was proposed"
        raise HypothesisError(
            message,
            context={
                "proposed_hypothesis_id": proposed,
                "current_hypothesis_id": current,
                "proposal_id": proposal.proposal_id,
                "judgement_belongs_to": JUDGEMENT_LAYER,
            },
        )


def check_conclusion_is_attributable(
    *,
    author: str,
    grounding: str,
    charter: AgentCharter,
    writes_knowledge: bool = False,
) -> None:
    """Refuse a conclusion that is unattributed, over-grounded or over-permitted.

    Args:
        author: Who is recorded as concluding it. Must name the agent.
        grounding: The memory grounding it would be written under.
        charter: The bar, which says how much weight the agent may claim.
        writes_knowledge: Whether this conclusion would reach the knowledge base.

    Raises:
        ForbiddenCapabilityError: If the author is blank, if the grounding is
            ``observed``, or if knowledge would be written under a charter that
            permits only memory.

            **An agent never witnesses its own conclusion.** ``OBSERVED`` means
            somebody saw it happen; an agent's finding is something it worked out,
            which is ``inferred``. Module 026's ``check_grounding`` already refuses
            an unwitnessed ``OBSERVED``, and this refuses the agent supplying itself
            as the witness.

    Example:
        >>> from aqrp.agents.charter import (
        ...     AgentCharter,
        ...     SuccessCriterion,
        ...     ValidationRequirement,
        ... )
        >>> charter = AgentCharter(
        ...     objective="o",
        ...     objective_key="k",
        ...     validation_requirements=(ValidationRequirement(key="v"),),
        ...     success_criterion=SuccessCriterion(metric_key="m", comparison=">=", threshold=0.0),
        ...     max_proposals=1,
        ...     max_attempts_per_hypothesis=1,
        ... )
        >>> check_conclusion_is_attributable(
        ...     author="agent:gap-hunter", grounding="inferred", charter=charter
        ... )
        >>> check_conclusion_is_attributable(
        ...     author="agent:gap-hunter", grounding="observed", charter=charter
        ... )
        Traceback (most recent call last):
            ...
        aqrp.agents.errors.ForbiddenCapabilityError: an agent cannot record its own ...
    """
    if not author.strip():
        message = "an agent conclusion must name its author"
        raise ForbiddenCapabilityError(
            message,
            context={
                "charter_id": charter.charter_id,
                "forbidden": list(FORBIDDEN_CAPABILITIES),
            },
        )
    if grounding.strip().lower() == "observed":
        message = "an agent cannot record its own conclusion as an observation"
        raise ForbiddenCapabilityError(
            message,
            context={
                "author": author,
                "grounding": grounding,
                "expected": "inferred",
                "judgement_belongs_to": JUDGEMENT_LAYER,
                "forbidden": list(FORBIDDEN_CAPABILITIES),
            },
        )
    if writes_knowledge and not charter.may_write_knowledge:
        message = "this charter does not permit the agent to write knowledge"
        raise ForbiddenCapabilityError(
            message,
            context={
                "author": author,
                "evidence_strength": charter.evidence_strength.value,
                "charter_id": charter.charter_id,
                "forbidden": list(FORBIDDEN_CAPABILITIES),
            },
        )


def check_evidence_strength_permitted(*, claimed: EvidenceStrength, charter: AgentCharter) -> None:
    """Refuse a claim stronger than the charter allows.

    Args:
        claimed: The strength the agent would claim.
        charter: The bar.

    Raises:
        ForbiddenCapabilityError: If the claim exceeds the charter's declared
            strength. The comparison is by explicit rank over three declared
            labels and **not** by arithmetic on a score: there is no number here to
            drift.
    """
    order = {
        EvidenceStrength.MEMORY_ONLY: 0,
        EvidenceStrength.PROVISIONAL: 1,
        EvidenceStrength.ASSERTED: 2,
    }
    if order[claimed] > order[charter.evidence_strength]:
        message = "an agent claimed more evidential weight than its charter permits"
        raise ForbiddenCapabilityError(
            message,
            context={
                "claimed": claimed.value,
                "permitted": charter.evidence_strength.value,
                "charter_id": charter.charter_id,
                "forbidden": list(FORBIDDEN_CAPABILITIES),
            },
        )


def verify_no_inference_surface(names: Iterable[str] | None = None) -> tuple[str, ...]:
    """Walk this package's public surface for a name claiming a forbidden capability.

    Args:
        names: The names to check. This package's ``__all__`` when omitted, which is
            what a caller wants; supplied explicitly by anything proving the check
            can fail.

    Returns:
        Every name inspected, sorted, so a caller can assert the check actually
        looked at something. A guard that silently inspected nothing would pass
        forever.

    Raises:
        ForbiddenCapabilityError: If any inspected name claims a forbidden
            capability.

    Example:
        >>> inspected = verify_no_inference_surface()
        >>> len(inspected) > 50
        True
        >>> verify_no_inference_surface(["rank_hypotheses"])
        Traceback (most recent call last):
            ...
        aqrp.agents.errors.ForbiddenCapabilityError: this package exposes a name...
        >>> verify_no_inference_surface(["trial_count"])
        ('trial_count',)
    """
    inspected: list[str] = []
    for name in sorted(_surface(names)):
        inspected.append(name)
        if name in PERMITTED_NAMES or name.rsplit(".", 1)[-1] in PERMITTED_NAMES:
            continue
        lowered = name.lower()
        for fragment in FORBIDDEN_NAME_FRAGMENTS:
            if fragment in lowered:
                message = (
                    "this package exposes a name that claims a capability Module 027 "
                    "does not have; proposing something is not choosing it"
                )
                raise ForbiddenCapabilityError(
                    message,
                    context={
                        "name": name,
                        "fragment": fragment,
                        "judgement_belongs_to": JUDGEMENT_LAYER,
                        "forbidden": list(FORBIDDEN_CAPABILITIES),
                    },
                )
    return tuple(inspected)


def _surface(names: Iterable[str] | None) -> set[str]:
    """Return every public name this package exposes, members included.

    Args:
        names: An explicit list, or ``None`` to read the package's own ``__all__``.

    Returns:
        The names. When reading the package, each exported class contributes its
        public members too, because a forbidden capability is at least as likely to
        arrive as ``AgentSession.rank_proposals`` as it is as a bare function.
    """
    if names is not None:
        return set(names)
    # Resolved through importlib rather than a static import: this is
    # self-inspection, and a static `import aqrp.agents` here would make `guard`
    # depend on the package `__init__` that imports `guard`.
    package = importlib.import_module("aqrp.agents")
    found: set[str] = set()
    for exported in getattr(package, "__all__", ()):
        found.add(exported)
        value = getattr(package, exported, None)
        if not inspect.isclass(value):
            continue
        for member in vars(value):
            if not member.startswith("_"):
                found.add(f"{exported}.{member}")
    return found
