"""Reading a result against a criterion that was fixed before the run.

An :class:`Interpretation` is the only place this module says what a study showed,
and it says it by **arithmetic against a number somebody wrote down first**. The
criterion comes from the charter, the charter was fixed before the session started,
and its fingerprint is inside the interpretation's identity - so re-reading the same
result against a different criterion produces a *different interpretation* rather
than an update to the first one.

That is ADR-0038's fourth door. An agent that adjusts what counts as success after
seeing the outcome produces artefacts identical to one that had it right the first
time, and the only defence is to make the "before" version the only one that exists.

**``SUPPORTED`` does not mean true and does not mean profitable.** It means a stated
number cleared a stated threshold on one study. Module 026's ``SuccessRecord``
carries the same warning; it is repeated here because this is the module that
decides which one to write.

**Nothing here corrects for multiple testing.** The trial count travels with the
interpretation so that whoever does correct has a true denominator, and the
correction itself is Module 019's. An agent that both chose the trials and adjusted
for them would be marking its own work.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.agents.enums import InterpretationOutcome
from aqrp.agents.errors import HypothesisError
from aqrp.agents.identity import canonical_payload, interpretation_identity

if TYPE_CHECKING:
    from collections.abc import Mapping

    from aqrp.agents.charter import SuccessCriterion
    from aqrp.agents.proposal import Proposal

__all__ = ["Interpretation", "interpret_result"]


@dataclass(frozen=True, slots=True, kw_only=True)
class Interpretation:
    """What one study showed about one hypothesis, against one declared criterion.

    Attributes:
        proposal_id: The ``ap-`` proposal this interprets.
        hypothesis_id: The ``ah-`` hypothesis, **as it was proposed**.
        result_fingerprint: The research result read, from Module 023.
        criterion: The success criterion applied, from the charter.
        outcome: What it showed.
        observed_value: The metric value read, where one was present.
        trial_count: How many hypotheses the session had proposed when this was
            recorded, discards included. **Carried, never corrected.**
        notes: Anything a later reader needs, in the agent's words.
        evidence: Opaque identifiers - the run, the artefacts, the stages.

    Example:
        >>> from aqrp.agents.charter import SuccessCriterion
        >>> interpretation = Interpretation(
        ...     proposal_id="ap-1",
        ...     hypothesis_id="ah-1",
        ...     result_fingerprint="rr-1",
        ...     criterion=SuccessCriterion(
        ...         metric_key="statistics.sharpe", comparison=">=", threshold=0.5
        ...     ),
        ...     outcome=InterpretationOutcome.SUPPORTED,
        ...     observed_value=0.7,
        ...     trial_count=12,
        ... )
        >>> interpretation.interpretation_id.startswith("ai-")
        True
        >>> "not a claim that the effect persists" in interpretation.MEANS
        True
    """

    proposal_id: str
    hypothesis_id: str
    result_fingerprint: str
    criterion: SuccessCriterion
    outcome: InterpretationOutcome
    observed_value: float | None = None
    trial_count: int = 0
    notes: str = ""
    evidence: tuple[str, ...] = ()
    detail: Mapping[str, Any] = field(default_factory=dict)

    #: What a supported outcome does **not** mean, carried into every serialised
    #: record so a reader who finds one in an export is told without having to come
    #: back here. The same device Module 026's ``SuccessRecord`` uses, and for the
    #: same reason: this is the sentence most likely to be forgotten by whoever
    #: quotes an interpretation two years from now.
    MEANS = (
        "one stated metric cleared one stated threshold on one study under stated "
        "conditions; this is not a claim that the effect persists, that it survives "
        "costs it was not tested against, or that anything should be traded"
    )

    def __post_init__(self) -> None:
        """Refuse an interpretation that names nothing it interpreted.

        Raises:
            HypothesisError: If the proposal or hypothesis identifier is blank, or
                the trial count is negative.
        """
        for name in ("proposal_id", "hypothesis_id"):
            if not str(getattr(self, name)).strip():
                message = f"an interpretation needs a {name.replace('_', ' ')}"
                raise HypothesisError(message, context={"outcome": self.outcome.value})
        if self.trial_count < 0:
            message = "an interpretation cannot report a negative trial count"
            raise HypothesisError(message, context={"trial_count": self.trial_count})
        canonical_payload(dict(self.detail), field="detail")

    @property
    def interpretation_id(self) -> str:
        """Return this interpretation's content-derived identifier.

        Returns:
            The identifier under the ``ai-`` prefix, over the proposal, the result,
            the **criterion** and the outcome. The criterion is in it deliberately:
            an agent cannot arrive at a supported outcome by re-reading the same
            result against an easier test, because that produces a different record
            rather than a revised one.
        """
        return interpretation_identity(
            proposal_id=self.proposal_id,
            result_fingerprint=self.result_fingerprint,
            criterion_key=(
                f"{self.criterion.metric_key}{self.criterion.comparison}{self.criterion.threshold}"
            ),
            outcome=self.outcome.value,
        )

    def as_payload(self) -> dict[str, Any]:
        """Return the canonical mapping a document or memory record stores.

        Returns:
            Every field plus the identifier, keys sorted. The trial count is in it,
            because an outcome quoted without one is an outcome whose denominator a
            reader has to go and find, and :attr:`MEANS` is in it so the warning
            travels with the record rather than staying in this docstring.
        """
        return {
            "criterion": self.criterion.as_payload(),
            "detail": dict(self.detail),
            "evidence": list(self.evidence),
            "hypothesis_id": self.hypothesis_id,
            "interpretation_id": self.interpretation_id,
            "means": self.MEANS,
            "notes": self.notes,
            "observed_value": self.observed_value,
            "outcome": self.outcome.value,
            "proposal_id": self.proposal_id,
            "result_fingerprint": self.result_fingerprint,
            "trial_count": self.trial_count,
        }


def interpret_result(
    *,
    proposal: Proposal,
    criterion: SuccessCriterion,
    metrics: Mapping[str, float],
    result_fingerprint: str,
    trial_count: int,
    validation_passed: bool = True,
    notes: str = "",
    evidence: tuple[str, ...] = (),
) -> Interpretation:
    """Compare one result against the charter's criterion, and record what it showed.

    Args:
        proposal: What was run.
        criterion: The success criterion, **from the charter**. This function does
            not choose one and has no default.
        metrics: The metric values read from the research result.
        result_fingerprint: The result read.
        trial_count: The session's trial count, discards included.
        validation_passed: Whether the study cleared its validation gates. A study
            that did not says nothing about the hypothesis, and is recorded
            ``INVALIDATED`` rather than ``NOT_SUPPORTED`` - the difference matters,
            because "we tested it and it failed" and "the test was broken" lead to
            opposite next steps.
        notes: Anything a reader needs.
        evidence: Opaque identifiers for the run and its artefacts.

    Returns:
        The interpretation.

        Four outcomes and **no judgement beyond the comparison**: the criterion's
        metric is either present and clears the threshold (``SUPPORTED``), present
        and does not (``NOT_SUPPORTED``), absent (``INCONCLUSIVE``), or the study
        itself failed its gates (``INVALIDATED``).

        ``INCONCLUSIVE`` is **not a licence to widen anything.** An inconclusive
        study followed by a weaker one is door one, and the charter is what stops
        it.

    Example:
        >>> from aqrp.agents.charter import SuccessCriterion
        >>> from aqrp.agents.enums import HypothesisKind
        >>> from aqrp.agents.hypothesis import Hypothesis
        >>> from aqrp.agents.proposal import Proposal
        >>> proposal = Proposal(
        ...     hypothesis=Hypothesis(
        ...         kind=HypothesisKind.EFFECT_EXISTS,
        ...         statement="s",
        ...         metric_key="statistics.sharpe",
        ...     ),
        ...     session_id="as-1",
        ...     ordinal=0,
        ... )
        >>> criterion = SuccessCriterion(
        ...     metric_key="statistics.sharpe", comparison=">=", threshold=0.5
        ... )
        >>> interpret_result(
        ...     proposal=proposal,
        ...     criterion=criterion,
        ...     metrics={"statistics.sharpe": 0.7},
        ...     result_fingerprint="rr-1",
        ...     trial_count=3,
        ... ).outcome
        <InterpretationOutcome.SUPPORTED: 'supported'>
        >>> interpret_result(
        ...     proposal=proposal,
        ...     criterion=criterion,
        ...     metrics={"statistics.sharpe": 0.1},
        ...     result_fingerprint="rr-1",
        ...     trial_count=3,
        ... ).outcome
        <InterpretationOutcome.NOT_SUPPORTED: 'not_supported'>
        >>> interpret_result(
        ...     proposal=proposal,
        ...     criterion=criterion,
        ...     metrics={},
        ...     result_fingerprint="rr-1",
        ...     trial_count=3,
        ... ).outcome
        <InterpretationOutcome.INCONCLUSIVE: 'inconclusive'>
        >>> interpret_result(
        ...     proposal=proposal,
        ...     criterion=criterion,
        ...     metrics={"statistics.sharpe": 0.9},
        ...     result_fingerprint="rr-1",
        ...     trial_count=3,
        ...     validation_passed=False,
        ... ).outcome
        <InterpretationOutcome.INVALIDATED: 'invalidated'>
    """
    observed = metrics.get(criterion.metric_key)
    if not validation_passed:
        outcome = InterpretationOutcome.INVALIDATED
    elif observed is None:
        outcome = InterpretationOutcome.INCONCLUSIVE
    elif criterion.is_met(observed):
        outcome = InterpretationOutcome.SUPPORTED
    else:
        outcome = InterpretationOutcome.NOT_SUPPORTED

    return Interpretation(
        proposal_id=proposal.proposal_id,
        hypothesis_id=proposal.hypothesis.hypothesis_id,
        result_fingerprint=result_fingerprint,
        criterion=criterion,
        outcome=outcome,
        observed_value=observed,
        trial_count=trial_count,
        notes=notes,
        evidence=evidence,
    )
