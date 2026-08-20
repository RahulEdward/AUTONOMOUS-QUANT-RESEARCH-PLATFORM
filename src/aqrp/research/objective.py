"""What the study is trying to find out, written down before it runs.

One frozen value. It is small on purpose: a question, what was expected, why it is
worth asking, and the criteria by which the plan's author said the question would
be answered.

**The success criteria are recorded and never evaluated here.** They are sentences
a person wrote - "the Sharpe ratio net of costs exceeds the benchmark's on both
out-of-sample folds" - and this module has no opinion about whether they were met.
It cannot: forming one would mean reading a result, comparing it against a
threshold and reporting a verdict, which is three of the capabilities
:mod:`aqrp.research.guard` exists to refuse. What the orchestrator *can* do is
carry them into the record beside the results, so that the person reading the
record six months later is comparing the outcome against the criteria that were
written before the work rather than the ones that occurred to them afterwards.

A plan that wants the *run* to stop when a measured value crosses a line declares a
:class:`~aqrp.research.stopping.PlanCondition`, which is a different object with a
different job: it is machine-evaluated, it names the stage and the metric it reads,
and the comparison and the threshold both come from the plan.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from aqrp.research.errors import ResearchPlanError
from aqrp.research.identity import plan_identity
from aqrp.utils.hashing import hash_value

__all__ = ["ResearchObjective"]


@dataclass(frozen=True, slots=True, kw_only=True)
class ResearchObjective:
    """The stated purpose of one study.

    Attributes:
        question: What the study is trying to find out. Required: a study with no
            stated question cannot be compared with another, cannot be judged
            against its own hypothesis, and is the form every post-hoc
            rationalisation takes.
        hypothesis: What was expected, ideally written before the work. Recorded
            verbatim and never checked against the outcome by this module.
        rationale: Why the question is worth asking.
        success_criteria: How the plan's author said the question would be
            answered. Recorded, carried into the Module 022 record, and evaluated
            by nothing in this package.

    Raises:
        ResearchPlanError: If the question is blank.

    Example:
        >>> objective = ResearchObjective(question="does the 20/50 cross survive costs?")
        >>> objective.plan_id.startswith("rp-")
        True
        >>> objective.plan_id == ResearchObjective(
        ...     question="does the 20/50 cross survive costs?", rationale="reviewer asked"
        ... ).plan_id
        True
    """

    question: str
    hypothesis: str = ""
    rationale: str = ""
    success_criteria: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """Validate the objective where it is written.

        Raises:
            ResearchPlanError: If the question is blank.
        """
        if not self.question.strip():
            message = "a research plan must state what it is trying to find out"
            raise ResearchPlanError(message, context={"field": "question"})

    @property
    def plan_id(self) -> str:
        """Return the identifier of the research question.

        Returns:
            The ``rp-`` identifier, over the question and the hypothesis alone. The
            rationale and the success criteria are excluded deliberately: two plans
            asking one question are versions of one study, and rewriting the
            justification does not make it a different question.
        """
        return plan_identity(objective=self.question, hypothesis=self.hypothesis)

    def identity_payload(self) -> dict[str, Any]:
        """Return the canonical payload the plan version covers.

        Returns:
            Every field. Unlike :attr:`plan_id`, the plan *version* does cover the
            rationale and the criteria: they are part of the written specification,
            and a plan whose stated criteria changed is a plan that changed.
        """
        return {
            "hypothesis": self.hypothesis,
            "question": self.question,
            "rationale": self.rationale,
            "success_criteria": list(self.success_criteria),
        }

    def fingerprint(self) -> str:
        """Return the digest of the whole objective."""
        return hash_value({"kind": "research-objective", **self.identity_payload()})

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view.

        Returns:
            The objective, its question identifier and its fingerprint, plus the
            standing note that the criteria are recorded and not evaluated.
        """
        return {
            "fingerprint": self.fingerprint(),
            "note": (
                "success criteria are recorded verbatim and evaluated by nothing in "
                "this module; a machine-checked stopping rule is a PlanCondition"
            ),
            "plan_id": self.plan_id,
            **self.identity_payload(),
        }

    def lines(self) -> tuple[str, ...]:
        """Return the operator-readable rendering, one field per line."""
        rendered = [
            f"question   {self.question}",
            f"plan       {self.plan_id}",
        ]
        if self.hypothesis:
            rendered.append(f"hypothesis {self.hypothesis}")
        if self.rationale:
            rendered.append(f"rationale  {self.rationale}")
        rendered.extend(f"criterion  {item}" for item in self.success_criteria)
        return tuple(rendered)

    def __str__(self) -> str:
        """Render the objective as its question."""
        return self.question
