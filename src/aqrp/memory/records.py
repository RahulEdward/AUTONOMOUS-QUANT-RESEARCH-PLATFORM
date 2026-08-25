"""The seven structured records the contract requires, and the fields each one owes.

A lesson, a failure, a success, a decision, a question, a rejection and an
experience are all
:class:`~aqrp.memory.item.MemoryVersion` content underneath. What these records add
is the **shape**: a lesson that arrived as free text is a lesson whose limitations
nobody wrote down, and a limitation nobody wrote down is how a finding from one
run gets applied to a market it was never tested on.

So each record here is a frozen dataclass with named fields, a required minimum,
and a :meth:`to_content` that produces the mapping a version stores. Nothing here
is generated: every field is what a caller wrote.

**A success record does not mean "profitable strategy".** §11 says so in those
words and :class:`SuccessRecord` says it again in its docstring, because it is the
sentence most likely to be forgotten by whoever reads a listing of successes two
years from now. The record says a stated thing worked under stated conditions with
stated limitations. Nothing in this module - and nothing downstream that reads it -
may infer profitability, generality or a reason to do it again.

**A failure does not become a rule.** §11 again. One run failing is one run
failing, and :class:`FailureRecord` carries the context and the reproduction
information precisely so a later reader can ask whether the failure would still
happen rather than assuming it would.

**A decision is recorded, never made.** §12. :class:`DecisionRecord` holds the
statement, the alternatives, the chosen option, the rationale and the evidence
somebody cited. This module stores that; it does not choose.

**A question is not closed automatically.** §13. :class:`QuestionRecord` carries a
:class:`~aqrp.memory.enums.QuestionStatus` and a resolution reference, and a
memory answering the question does not move the status - somebody does, and the
ledger records who.

**A rejection is not a ranking.** :class:`RejectionRecord` says one thing was ruled
out, with the context, the evidence and the reason. It says nothing about what was
not ruled out, and there is no method anywhere that reads the rejections and returns
the survivors - elimination is still selection, and rev. §9 forbids this layer
performing
it.

**An experience carries no conclusion.** :class:`ExperienceRecord` holds what was
tried, under what conditions, and how it came out. Turning that into "so stop doing
it" is a :class:`LessonRecord`, written by somebody. The two are separate classes
precisely so that the step between them has to be taken deliberately by an author
rather than happening inside a constructor - rev. §6 is explicit that the caller
supplies
the conclusion.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.memory.enums import MemoryType, QuestionStatus, RejectionKind
from aqrp.memory.errors import MemorySpecError
from aqrp.memory.identity import canonical_payload
from aqrp.memory.serialization import require_text, sorted_mapping

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = [
    "DecisionRecord",
    "ExperienceRecord",
    "FailureRecord",
    "LessonRecord",
    "QuestionRecord",
    "RejectionRecord",
    "SuccessRecord",
]


@dataclass(frozen=True, slots=True, kw_only=True)
class LessonRecord:
    """Something learned, with the context and the limits of where it applies.

    §11 names four parts and this carries all four. ``limitations`` is the one that
    matters most and the one most likely to be skipped, so it is required: a lesson
    with no stated limits reads as a general truth, and it will be applied as one.

    Attributes:
        observation: What was learned, in the author's words.
        context: The circumstances it was learned in.
        applicability: Where the author believes it applies.
        limitations: Where the author believes it does not. Required.
        sources: What it came from, as opaque identifiers.

    Raises:
        MemorySpecError: If the observation or limitations are blank.

    Example:
        >>> lesson = LessonRecord(
        ...     observation="a short embargo leaks labels across folds",
        ...     context="EURUSD M5, 2019-2021, purged walk-forward",
        ...     applicability="any overlapping-label scheme on intraday bars",
        ...     limitations="not tested on daily bars or on non-overlapping labels",
        ... )
        >>> lesson.memory_type
        <MemoryType.LESSON: 'lesson'>
        >>> sorted(lesson.to_content())[:2]
        ['applicability', 'context']
    """

    observation: str
    context: str = ""
    applicability: str = ""
    limitations: str
    sources: tuple[str, ...] = ()

    #: The memory type a version built from this record carries.
    memory_type = MemoryType.LESSON

    def __post_init__(self) -> None:
        """Refuse a lesson that states no limits.

        Raises:
            MemorySpecError: If the observation or the limitations are blank. A
                lesson with no limitations is advice, and advice detached from the
                run that produced it is how a firm applies a finding to a market it
                was never tested on.
        """
        object.__setattr__(
            self,
            "observation",
            require_text(self.observation, field="observation", subject="a lesson"),
        )
        object.__setattr__(
            self,
            "limitations",
            require_text(self.limitations, field="limitations", subject="a lesson"),
        )

    def to_content(self) -> dict[str, Any]:
        """Return the mapping a memory version stores.

        Returns:
            The canonical content, keys sorted.
        """
        return sorted_mapping(
            {
                "observation": self.observation,
                "context": self.context,
                "applicability": self.applicability,
                "limitations": self.limitations,
                "sources": list(self.sources),
            }
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class FailureRecord:
    """Something that did not work, and what it would take to check.

    **A failure does not become a permanent rule.** §11 is explicit, and the fields
    here are chosen so a later reader can ask the question rather than assume the
    answer: ``reproduction`` says how to try it again, and ``observed_reason`` is
    empty unless somebody actually established one.

    Attributes:
        what_failed: What was tried.
        context: The circumstances.
        observed_reason: Why it failed, **where somebody established a reason**.
            Left empty otherwise, and never guessed at: a plausible cause recorded
            as an observed one is the most expensive kind of memory this store can
            hold.
        experiment_id: The experiment it happened in, as an opaque string.
        run_id: The run it happened in, as an opaque string.
        reproduction: What it would take to reproduce it.
        stated_confidence: How sure the author was, in their own words. Text, never
            a number.
        failure_kind: What kind of failure it was, in the author's words - "failed
            validation", "numerical instability", "data gap". Free text rather than
            an enumeration: research failures are open-ended, and a closed list
            would need an ``OTHER`` member that swallowed the interesting ones.
        triggering_conditions: What was true when it happened, where somebody
            established it. Distinct from ``context``, which is the setting: the
            setting is always there and the trigger is what the author believes
            was different.
        affected_component: What broke, as the author named it.
        source_artifact_id: The artifact the failure was seen in, as an opaque
            identifier from Modules 021-024. Never dereferenced here.
        stated_severity: How bad the author judged it, **in their own words**.
            Text, never a number and never a level this module assigns: a severity
            this package computed would be a judgement with no author, and a
            numeric one would be sorted.
        resolved: Whether somebody recorded that it was resolved. Defaults to
            ``False`` and is only ever set by a caller. Nothing here concludes a
            failure is fixed because a later run passed.
        resolution_reference: What resolved it, as an opaque identifier or a note.
            Required when ``resolved`` is set: a failure marked resolved with
            nothing naming the resolution is the record that stops a later reader
            checking.
        recurrence_count: How many times the author has seen it, as **the author
            counted**. This package never increments it and never scans the store
            for repeats - rev. §7 forbids repeated failures becoming rules, and an
            engine that maintained this number would be doing the counting half of
            exactly that.

    Raises:
        MemorySpecError: If what failed is blank, if the recurrence count is
            negative, or if the failure is marked resolved without naming what
            resolved it.

    Example:
        >>> failure = FailureRecord(
        ...     what_failed="ridge on 40 raw features",
        ...     context="EURUSD M5 2019-2021",
        ...     observed_reason="",
        ...     run_id="rr-118",
        ...     reproduction="seed 7, fold plan fp-3",
        ...     failure_kind="failed validation",
        ...     affected_component="feature pipeline",
        ...     stated_severity="blocks the study, not the platform",
        ... )
        >>> failure.has_observed_reason
        False
        >>> failure.is_resolved
        False
    """

    what_failed: str
    context: str = ""
    observed_reason: str = ""
    experiment_id: str = ""
    run_id: str = ""
    reproduction: str = ""
    stated_confidence: str = ""
    failure_kind: str = ""
    triggering_conditions: str = ""
    affected_component: str = ""
    source_artifact_id: str = ""
    stated_severity: str = ""
    resolved: bool = False
    resolution_reference: str = ""
    recurrence_count: int = 0

    #: The memory type a version built from this record carries.
    memory_type = MemoryType.FAILURE

    def __post_init__(self) -> None:
        """Refuse a failure that does not say what failed.

        Raises:
            MemorySpecError: If ``what_failed`` is blank, if ``recurrence_count``
                is negative, or if ``resolved`` is set without a
                ``resolution_reference``.
        """
        object.__setattr__(
            self,
            "what_failed",
            require_text(self.what_failed, field="what_failed", subject="a failure record"),
        )
        if self.recurrence_count < 0:
            message = "a failure record cannot recur a negative number of times"
            raise MemorySpecError(message, context={"recurrence_count": self.recurrence_count})
        if self.resolved and not self.resolution_reference.strip():
            message = "a failure marked resolved must name what resolved it"
            raise MemorySpecError(message, context={"what_failed": self.what_failed})

    @property
    def has_observed_reason(self) -> bool:
        """Return whether somebody established why it failed.

        Returns:
            Whether ``observed_reason`` carries anything. Exposed as a property so
            a reader can filter on it: "failures whose cause is known" and
            "failures we never explained" are different sets and the second one is
            usually the more interesting.
        """
        return bool(self.observed_reason.strip())

    @property
    def is_resolved(self) -> bool:
        """Return whether somebody recorded that this failure was resolved.

        Returns:
            ``resolved``, as the author set it. A property rather than a
            computation: there is nothing to compute, and the name exists so a
            call site reads as a lookup rather than as a question this module
            might answer for itself.
        """
        return self.resolved

    def to_content(self) -> dict[str, Any]:
        """Return the mapping a memory version stores.

        Returns:
            The canonical content, keys sorted.
        """
        return sorted_mapping(
            {
                "what_failed": self.what_failed,
                "context": self.context,
                "observed_reason": self.observed_reason,
                "experiment_id": self.experiment_id,
                "run_id": self.run_id,
                "reproduction": self.reproduction,
                "stated_confidence": self.stated_confidence,
                "failure_kind": self.failure_kind,
                "triggering_conditions": self.triggering_conditions,
                "affected_component": self.affected_component,
                "source_artifact_id": self.source_artifact_id,
                "stated_severity": self.stated_severity,
                "resolved": self.resolved,
                "resolution_reference": self.resolution_reference,
                "recurrence_count": self.recurrence_count,
            }
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class SuccessRecord:
    """Something that worked, under stated conditions, with stated limitations.

    **This does not mean "profitable strategy".** §11 of the module contract says
    so in those words, and it is repeated here because this is the record a reader
    is most likely to over-read. A success memory records that a stated thing
    behaved as intended in stated conditions. It is not a recommendation, not a
    ranking, not evidence of an edge, and not a reason to trade anything.

    Nothing in this module infers profitability or general validity from one, and
    nothing above it should either: ``conditions`` and ``limitations`` are required
    precisely so the record cannot be read without them.

    Attributes:
        what_succeeded: What worked.
        conditions: The exact conditions it worked under. Required.
        context: Anything else a reader needs.
        limitations: Where it is not known to hold. Required.
        experiment_id: The experiment, as an opaque string.
        run_id: The run, as an opaque string.
        stated_confidence: How sure the author was, in their own words.

    Raises:
        MemorySpecError: If what succeeded, the conditions or the limitations are
            blank.

    Example:
        >>> success = SuccessRecord(
        ...     what_succeeded="the purged split removed the label overlap",
        ...     conditions="20-bar embargo, 5 folds, EURUSD M5 2019-2021",
        ...     limitations="says nothing about returns; no costs were applied",
        ... )
        >>> success.memory_type
        <MemoryType.SUCCESS: 'success'>
    """

    what_succeeded: str
    conditions: str
    context: str = ""
    limitations: str
    experiment_id: str = ""
    run_id: str = ""
    stated_confidence: str = ""

    #: The memory type a version built from this record carries.
    memory_type = MemoryType.SUCCESS

    def __post_init__(self) -> None:
        """Refuse a success record that could be read as a recommendation.

        Raises:
            MemorySpecError: If what succeeded, the conditions or the limitations
                are blank. All three are required because a success with no
                conditions and no limits is exactly the shape of a claim somebody
                will act on, and §11 forbids this module producing one.
        """
        object.__setattr__(
            self,
            "what_succeeded",
            require_text(self.what_succeeded, field="what_succeeded", subject="a success record"),
        )
        object.__setattr__(
            self,
            "conditions",
            require_text(self.conditions, field="conditions", subject="a success record"),
        )
        object.__setattr__(
            self,
            "limitations",
            require_text(self.limitations, field="limitations", subject="a success record"),
        )

    def to_content(self) -> dict[str, Any]:
        """Return the mapping a memory version stores.

        Returns:
            The canonical content, keys sorted. It carries the contract's own
            warning under ``means``, so that a reader who found this record in an
            export - without this docstring anywhere near it - is told what it does
            not mean.
        """
        return sorted_mapping(
            {
                "what_succeeded": self.what_succeeded,
                "conditions": self.conditions,
                "context": self.context,
                "limitations": self.limitations,
                "experiment_id": self.experiment_id,
                "run_id": self.run_id,
                "stated_confidence": self.stated_confidence,
                "means": "a stated thing worked under stated conditions; not a profitable strategy",
            }
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class DecisionRecord:
    """A choice somebody made, what else was on the table, and why.

    §12: **the memory system records decisions; it does not make them.** There is
    no method here that weighs the alternatives, scores the options or recommends
    one, and there is no field for a computed preference.

    Attributes:
        statement: What was decided.
        alternatives: What else was considered. Recorded because a decision with
            no alternatives is indistinguishable from the absence of a choice.
        chosen: The option taken.
        rationale: Why.
        evidence_ids: What was cited, as opaque identifiers.
        author: Who decided.
        superseded_by: The decision that replaced this one, where one has.

    Raises:
        MemorySpecError: If the statement or the chosen option is blank.

    Example:
        >>> decision = DecisionRecord(
        ...     statement="which cross-validation scheme the programme uses",
        ...     alternatives=("k-fold", "purged k-fold", "walk-forward"),
        ...     chosen="purged k-fold",
        ...     rationale="overlapping labels make plain k-fold optimistic",
        ...     author="rk",
        ... )
        >>> decision.is_superseded
        False
    """

    statement: str
    alternatives: tuple[str, ...] = ()
    chosen: str
    rationale: str = ""
    evidence_ids: tuple[str, ...] = ()
    author: str = ""
    superseded_by: str = ""

    #: The memory type a version built from this record carries.
    memory_type = MemoryType.DECISION

    def __post_init__(self) -> None:
        """Refuse a decision that decides nothing.

        Raises:
            MemorySpecError: If the statement or the chosen option is blank.
        """
        object.__setattr__(
            self,
            "statement",
            require_text(self.statement, field="statement", subject="a decision record"),
        )
        object.__setattr__(
            self,
            "chosen",
            require_text(self.chosen, field="chosen", subject="a decision record"),
        )

    @property
    def is_superseded(self) -> bool:
        """Return whether a later decision replaced this one."""
        return bool(self.superseded_by.strip())

    def to_content(self) -> dict[str, Any]:
        """Return the mapping a memory version stores.

        Returns:
            The canonical content, keys sorted.
        """
        return sorted_mapping(
            {
                "statement": self.statement,
                "alternatives": list(self.alternatives),
                "chosen": self.chosen,
                "rationale": self.rationale,
                "evidence_ids": list(self.evidence_ids),
                "author": self.author,
                "superseded_by": self.superseded_by,
            }
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class QuestionRecord:
    """Something unresolved, and where it stands.

    §13: **do not automatically close questions.** Nothing here moves a status.
    Recording a memory that answers the question does not resolve it; somebody
    resolves it, names what answered it, and the ledger records who and when.

    Attributes:
        question: What is being asked.
        context: Why it is being asked.
        origin: What raised it - a run, an episode, a person - as an opaque string.
        related_ids: Memories bearing on it, as opaque identifiers.
        status: Where it stands.
        resolution_reference: What answered it. Required when the status is
            ``RESOLVED``: a resolution nobody can follow is a status change and not
            an answer.
        resolved_by: Who resolved it. Required when the status is ``RESOLVED``.

    Raises:
        MemorySpecError: If the question is blank, or the status is ``RESOLVED``
            with no reference and no resolver.

    Example:
        >>> question = QuestionRecord(question="does the embargo length matter below 20 bars?")
        >>> question.status
        <QuestionStatus.OPEN: 'open'>
        >>> question.is_open
        True
        >>> QuestionRecord(question="anything?", status=QuestionStatus.RESOLVED)
        Traceback (most recent call last):
        ...
        aqrp.memory.errors.MemorySpecError: a resolved question names what answered it...
    """

    question: str
    context: str = ""
    origin: str = ""
    related_ids: tuple[str, ...] = ()
    status: QuestionStatus = QuestionStatus.OPEN
    resolution_reference: str = ""
    resolved_by: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)

    #: The memory type a version built from this record carries.
    memory_type = MemoryType.QUESTION

    def __post_init__(self) -> None:
        """Refuse a question that resolves itself.

        Raises:
            MemorySpecError: If the question is blank, or the status is
                ``RESOLVED`` without both a resolution reference and a resolver.
                §13 forbids automatic closure, and a resolved question with neither
                is what automatic closure looks like after the fact.
        """
        object.__setattr__(
            self,
            "question",
            require_text(self.question, field="question", subject="a question record"),
        )
        canonical_payload(dict(self.metadata), field="question.metadata")
        if self.status is QuestionStatus.RESOLVED and not (
            self.resolution_reference.strip() and self.resolved_by.strip()
        ):
            message = (
                "a resolved question names what answered it and who resolved it; "
                "this module never closes a question on its own"
            )
            raise MemorySpecError(
                message,
                context={
                    "status": self.status.value,
                    "resolution_reference": self.resolution_reference,
                    "resolved_by": self.resolved_by,
                },
            )

    @property
    def is_open(self) -> bool:
        """Return whether the question is still awaiting an answer."""
        return self.status.is_open

    def with_status(
        self,
        status: QuestionStatus,
        *,
        resolution_reference: str = "",
        resolved_by: str = "",
    ) -> QuestionRecord:
        """Return a copy in a different state.

        Args:
            status: Where it stands now.
            resolution_reference: What answered it, for ``RESOLVED``.
            resolved_by: Who resolved it, for ``RESOLVED``.

        Returns:
            A new record. The memory version built from it is a new version naming
            the old one as parent, so the sequence of states a question passed
            through survives.

        Raises:
            MemorySpecError: If ``RESOLVED`` is claimed without a reference and a
                resolver.

        Example:
            >>> asked = QuestionRecord(question="does embargo length matter?")
            >>> asked.with_status(QuestionStatus.UNDER_INVESTIGATION).status
            <QuestionStatus.UNDER_INVESTIGATION: 'under_investigation'>
        """
        return QuestionRecord(
            question=self.question,
            context=self.context,
            origin=self.origin,
            related_ids=self.related_ids,
            status=status,
            resolution_reference=resolution_reference or self.resolution_reference,
            resolved_by=resolved_by or self.resolved_by,
            metadata=self.metadata,
        )

    def to_content(self) -> dict[str, Any]:
        """Return the mapping a memory version stores.

        Returns:
            The canonical content, keys sorted.
        """
        return sorted_mapping(
            {
                "question": self.question,
                "context": self.context,
                "origin": self.origin,
                "related_ids": list(self.related_ids),
                "status": self.status.value,
                "resolution_reference": self.resolution_reference,
                "resolved_by": self.resolved_by,
                "metadata": sorted_mapping(self.metadata),
            }
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class RejectionRecord:
    """Something that was ruled out, with the context, evidence and reason.

    rev. §9 of the module contract names five things a research programme rejects and
    four things a rejection must carry. All four are here and ``reason`` is
    required, because a rejection with no reason is the one that gets overturned by
    whoever finds it next - or, worse, is never revisited at all.

    **A rejection is a record, not a rule and not a ranking.** Recording that one
    configuration was ruled out says nothing about any other, and nothing in this
    package reads the rejections and returns what remains. Elimination is selection
    performed backwards, and rev. §9 forbids this layer performing it in either
    direction.

    Attributes:
        what_was_rejected: The thing ruled out, as the author described it.
            Required.
        rejection_kind: Which of rev. §9's five kinds of thing it was.
        context: The circumstances it was rejected in.
        evidence: What the author cited, as opaque identifiers - results, artifacts,
            other memories. Never dereferenced here.
        reason: Why it was ruled out, in the author's words. Required.
        source_result_id: The result the rejection came out of, as an opaque
            identifier.
        occurred_at: When it happened, **as the caller supplied it**. Empty when the
            caller supplied nothing; rev. §5 forbids this module reading a clock, so an
            absent timestamp stays absent rather than becoming now.
        stated_confidence: How sure the author was, in their own words. Text, never
            a number.

    Raises:
        MemorySpecError: If what was rejected, or the reason, is blank.

    Example:
        >>> rejection = RejectionRecord(
        ...     what_was_rejected="volatility-scaled sizing on the M5 book",
        ...     rejection_kind=RejectionKind.RESEARCH_DECISION,
        ...     context="EURUSD M5 2019-2021",
        ...     evidence=("rr-118", "art-42"),
        ...     reason="the scaling window was longer than the holding period",
        ... )
        >>> rejection.memory_type
        <MemoryType.REJECTION: 'rejection'>
        >>> rejection.has_evidence
        True
    """

    what_was_rejected: str
    rejection_kind: RejectionKind
    reason: str
    context: str = ""
    evidence: tuple[str, ...] = ()
    source_result_id: str = ""
    occurred_at: str = ""
    stated_confidence: str = ""

    #: The memory type a version built from this record carries.
    memory_type = MemoryType.REJECTION

    def __post_init__(self) -> None:
        """Refuse a rejection that does not say what, or does not say why.

        Raises:
            MemorySpecError: If ``what_was_rejected`` or ``reason`` is blank. The
                reason is required for the same argument that makes a lesson's
                limitations required: the field that is easiest to omit is the one a
                later reader most needs, and by the time they need it the author has
                moved on.
        """
        object.__setattr__(
            self,
            "what_was_rejected",
            require_text(
                self.what_was_rejected,
                field="what_was_rejected",
                subject="a rejection record",
            ),
        )
        object.__setattr__(
            self,
            "reason",
            require_text(self.reason, field="reason", subject="a rejection record"),
        )

    @property
    def has_evidence(self) -> bool:
        """Return whether the author cited anything.

        Returns:
            Whether ``evidence`` carries anything. Exposed so a reader can separate
            the rejections somebody supported from the ones somebody asserted, which
            are different kinds of record and are worth different amounts.
        """
        return bool(self.evidence)

    def to_content(self) -> dict[str, Any]:
        """Return the mapping a memory version stores.

        Returns:
            The canonical content, keys sorted.
        """
        return sorted_mapping(
            {
                "what_was_rejected": self.what_was_rejected,
                "rejection_kind": self.rejection_kind.value,
                "context": self.context,
                "evidence": list(self.evidence),
                "reason": self.reason,
                "source_result_id": self.source_result_id,
                "occurred_at": self.occurred_at,
                "stated_confidence": self.stated_confidence,
            }
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class ExperienceRecord:
    """Something the programme went through: what was tried, and how it came out.

    rev. §6 of the module contract is the clause this class exists for, and its whole
    point is the field that is **not** here. An experience says "experiment X
    produced instability under condition Y". It does not say "therefore remove
    feature X", it has nowhere to put that sentence, and there is no method on it
    that would produce one. The conclusion is a :class:`LessonRecord` an author
    writes, and the step between the two is taken by a person.

    Every identifier here is opaque. This module never dereferences a dataset
    version, never loads a model configuration and never re-runs an experiment;
    rev. §19 forbids all three, and the fields are strings for that reason rather than
    for convenience.

    Attributes:
        what_happened: The experience, as the author described it. Required.
        outcome: How it came out, in the author's words. Required - an experience
            with no outcome is an intention.
        conditions: What was true while it happened, as the author stated it.
        experiment_id: The experiment, as an opaque identifier.
        run_id: The research run, as an opaque identifier.
        dataset_id: The dataset, as an opaque identifier.
        dataset_version: The dataset version, as an opaque identifier.
        model_configuration_id: The model configuration, as an opaque identifier.
        strategy_id: The strategy, as an opaque identifier.
        artifact_ids: Artifacts produced or consulted, as opaque identifiers.
        occurred_at: When it happened, **as the caller supplied it**. Empty when the
            caller supplied nothing.

    Raises:
        MemorySpecError: If what happened, or the outcome, is blank.

    Example:
        >>> experience = ExperienceRecord(
        ...     what_happened="ran the ridge sweep over 40 raw features",
        ...     outcome="failed validation; drawdown rose and the feature drifted",
        ...     conditions="EURUSD M5 2019-2021, purged walk-forward",
        ...     experiment_id="ex-9",
        ...     dataset_version="ds-2021-04",
        ... )
        >>> experience.memory_type
        <MemoryType.EXPERIENCE: 'experience'>
        >>> "conclusion" in experience.to_content()
        False
    """

    what_happened: str
    outcome: str
    conditions: str = ""
    experiment_id: str = ""
    run_id: str = ""
    dataset_id: str = ""
    dataset_version: str = ""
    model_configuration_id: str = ""
    strategy_id: str = ""
    artifact_ids: tuple[str, ...] = ()
    occurred_at: str = ""

    #: The memory type a version built from this record carries.
    memory_type = MemoryType.EXPERIENCE

    def __post_init__(self) -> None:
        """Refuse an experience with no account of what happened or how it ended.

        Raises:
            MemorySpecError: If ``what_happened`` or ``outcome`` is blank.
        """
        object.__setattr__(
            self,
            "what_happened",
            require_text(
                self.what_happened,
                field="what_happened",
                subject="an experience record",
            ),
        )
        object.__setattr__(
            self,
            "outcome",
            require_text(self.outcome, field="outcome", subject="an experience record"),
        )

    def to_content(self) -> dict[str, Any]:
        """Return the mapping a memory version stores.

        Returns:
            The canonical content, keys sorted. There is no ``conclusion`` key and no
            code path that would fill one.
        """
        return sorted_mapping(
            {
                "what_happened": self.what_happened,
                "outcome": self.outcome,
                "conditions": self.conditions,
                "experiment_id": self.experiment_id,
                "run_id": self.run_id,
                "dataset_id": self.dataset_id,
                "dataset_version": self.dataset_version,
                "model_configuration_id": self.model_configuration_id,
                "strategy_id": self.strategy_id,
                "artifact_ids": list(self.artifact_ids),
                "occurred_at": self.occurred_at,
            }
        )
