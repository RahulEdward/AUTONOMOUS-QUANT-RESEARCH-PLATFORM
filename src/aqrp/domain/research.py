"""Research sessions, knowledge and recorded failures.

These three models are what turn a sequence of runs into a research programme.

:class:`ResearchSession`
    A bounded stretch of work with a goal and a budget. Agents need budgets;
    so do people, and recording one makes "how much did answering this cost?"
    an answerable question.
:class:`KnowledgeRecord`
    A durable claim with its evidence and confidence. Knowledge is stored as
    claims rather than as raw results so it can be contradicted, superseded and
    reasoned over.
:class:`FailureRecord`
    Something that did not work, and why. **Negative results are first-class
    here.** They are the majority of what a research programme learns, and
    discarding them is how a firm pays repeatedly for the same lesson.

The stores that hold these arrive with Modules 018 and 019; the records
themselves live in the domain because every layer above needs to read one.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, ClassVar

from aqrp.core.clock import ensure_utc
from aqrp.core.errors import ValidationError
from aqrp.core.identifiers import content_id
from aqrp.domain.base import DomainModel
from aqrp.domain.enums import ExperimentStatus, MarketRegime

__all__ = ["FailureRecord", "KnowledgeRecord", "ResearchSession"]


@dataclass(frozen=True, slots=True, kw_only=True)
class ResearchSession(DomainModel):
    """A bounded stretch of research work with a goal and a budget.

    Attributes:
        session_id: Stable identifier.
        goal: What the session set out to establish. Mandatory: a session
            without a stated goal cannot be judged to have succeeded.
        status: Where the session stands.
        started_at: When work began, UTC.
        finished_at: When it ended, UTC.
        experiment_ids: Experiments run within the session.
        compute_budget_seconds: Wall-clock budget allotted.
        compute_used_seconds: Wall-clock consumed.
        max_experiments: Cap on how many experiments may be run.
        owner: Who or what is running the session - a person, or an agent
            identifier.
        conclusion: What the session concluded, written at the end.
        tags: Free-form labels.
        metadata: Free-form annotations; excluded from equality.

    Example:
        >>> from datetime import UTC, datetime
        >>> session = ResearchSession(
        ...     session_id="ses-1",
        ...     goal="Establish whether RSI reversion survives in FX majors.",
        ...     compute_budget_seconds=3600.0,
        ...     compute_used_seconds=900.0,
        ...     started_at=datetime(2026, 8, 3, tzinfo=UTC),
        ... )
        >>> round(session.budget_used_fraction, 2)
        0.25
        >>> session.is_within_budget
        True
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    session_id: str
    goal: str
    status: ExperimentStatus = ExperimentStatus.CREATED
    started_at: datetime | None = None
    finished_at: datetime | None = None
    experiment_ids: tuple[str, ...] = ()
    compute_budget_seconds: float = 0.0
    compute_used_seconds: float = 0.0
    max_experiments: int = 0
    owner: str = ""
    conclusion: str = ""
    tags: tuple[str, ...] = ()
    metadata: dict[str, str] = field(default_factory=dict, compare=False)

    def _normalise(self) -> None:
        """Canonicalise the text fields and the timestamps."""
        object.__setattr__(self, "goal", " ".join(self.goal.split()))
        object.__setattr__(self, "conclusion", " ".join(self.conclusion.split()))
        for name in ("started_at", "finished_at"):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, ensure_utc(value))

    def _validate(self) -> None:
        """Check identity, the goal, the budgets and the ordering.

        Raises:
            ValidationError: If the identifier or goal is empty, a budget is
                negative, the timestamps are out of order, or a completed
                session records no conclusion. The last is what stops a
                session's findings evaporating when the process exits.
        """
        if not self.session_id:
            message = "research session identifier must not be empty"
            raise ValidationError(message, context={"goal": self.goal[:60]})
        if not self.goal:
            message = "a research session must state its goal"
            raise ValidationError(message, context={"session_id": self.session_id})
        for name, value in (
            ("compute_budget_seconds", self.compute_budget_seconds),
            ("compute_used_seconds", self.compute_used_seconds),
            ("max_experiments", self.max_experiments),
        ):
            if value < 0:
                message = "research session budget cannot be negative"
                raise ValidationError(
                    message, context={"session_id": self.session_id, "field": name, "value": value}
                )
        if (
            self.started_at is not None
            and self.finished_at is not None
            and self.finished_at < self.started_at
        ):
            message = "research session ends before it starts"
            raise ValidationError(
                message,
                context={
                    "session_id": self.session_id,
                    "started_at": self.started_at.isoformat(),
                    "finished_at": self.finished_at.isoformat(),
                },
            )
        if self.status is ExperimentStatus.COMPLETED and not self.conclusion:
            message = "a completed research session must record its conclusion"
            raise ValidationError(message, context={"session_id": self.session_id})

    @property
    def budget_used_fraction(self) -> float:
        """Return the fraction of the compute budget consumed.

        Returns:
            The fraction, or ``0.0`` when no budget was set - an unbudgeted
            session is unbounded, not fully consumed.
        """
        if self.compute_budget_seconds <= 0:
            return 0.0
        return self.compute_used_seconds / self.compute_budget_seconds

    @property
    def is_within_budget(self) -> bool:
        """Return whether the session may continue consuming compute.

        An unbudgeted session is treated as within budget; the caller that
        cares about bounded autonomy is expected to set one.
        """
        if self.compute_budget_seconds <= 0:
            return True
        return self.compute_used_seconds < self.compute_budget_seconds

    @property
    def experiment_count(self) -> int:
        """Return how many experiments the session has run."""
        return len(self.experiment_ids)

    @property
    def has_capacity(self) -> bool:
        """Return whether another experiment may be started.

        Combines both limits: an agent must be stopped by whichever binds
        first, and checking only one is how an autonomous loop overruns.
        """
        if not self.is_within_budget:
            return False
        return self.max_experiments <= 0 or self.experiment_count < self.max_experiments

    @property
    def duration(self) -> timedelta | None:
        """Return how long the session ran, when both bounds are known."""
        if self.started_at is None or self.finished_at is None:
            return None
        return self.finished_at - self.started_at


@dataclass(frozen=True, slots=True, kw_only=True)
class KnowledgeRecord(DomainModel):
    """A durable claim, with the evidence that supports it.

    Attributes:
        record_id: Stable identifier; derived from the claim when omitted, so
            the same claim recorded twice does not become two facts.
        claim: What is asserted. The single most important field: it must be
            specific enough to be contradicted.
        confidence: How strongly the evidence supports it, in ``[0, 1]``.
        supporting_run_ids: Runs that support the claim.
        contradicting_run_ids: Runs that count against it. Recorded on the same
            record rather than elsewhere, so the counter-evidence cannot be
            read separately from the claim.
        regime: The market regime the claim is scoped to. Scoping matters: a
            claim true in a trending regime and false in a ranging one is not a
            general claim, and recording it as one is how a firm mis-trades a
            regime change.
        symbols: Instruments the claim covers.
        strategy_type: Strategy family the claim concerns, when it concerns one.
        created_at: When it was first recorded, UTC.
        updated_at: When the evidence last changed, UTC.
        superseded_by: The record that replaces this one, when superseded.
        tags: Free-form labels.
        evidence: Supporting figures. Excluded from equality.

    Example:
        >>> record = KnowledgeRecord(
        ...     claim="RSI(14) below 30 does not predict positive 5-bar returns in EURUSD.",
        ...     confidence=0.82,
        ...     supporting_run_ids=("run-1", "run-2"),
        ...     contradicting_run_ids=("run-9",),
        ... )
        >>> round(record.evidence_ratio, 3)
        0.667
        >>> record.is_contested
        True
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    claim: str
    confidence: float = 0.5
    supporting_run_ids: tuple[str, ...] = ()
    contradicting_run_ids: tuple[str, ...] = ()
    regime: MarketRegime = MarketRegime.UNKNOWN
    symbols: tuple[str, ...] = ()
    strategy_type: str = ""
    record_id: str = ""
    created_at: datetime | None = None
    updated_at: datetime | None = None
    superseded_by: str = ""
    tags: tuple[str, ...] = ()
    evidence: dict[str, Any] = field(default_factory=dict, compare=False)

    def _normalise(self) -> None:
        """Canonicalise the claim and symbols, and derive the identity."""
        object.__setattr__(self, "claim", " ".join(self.claim.split()))
        object.__setattr__(self, "symbols", tuple(s.strip().upper() for s in self.symbols))
        for name in ("created_at", "updated_at"):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, ensure_utc(value))
        if not self.record_id:
            object.__setattr__(
                self,
                "record_id",
                content_id(
                    {
                        "claim": self.claim,
                        "regime": str(self.regime),
                        "symbols": sorted(self.symbols),
                        "strategy_type": self.strategy_type,
                    },
                    prefix="kb",
                ),
            )

    def _validate(self) -> None:
        """Check the claim, the confidence and the evidence sets.

        Raises:
            ValidationError: If the claim is empty, confidence falls outside
                ``[0, 1]``, or a run appears as both supporting and
                contradicting. The last is a bookkeeping error that would make
                the evidence ratio meaningless.
        """
        if not self.claim:
            message = "a knowledge record must state a claim"
            raise ValidationError(message, context={"record_id": self.record_id})
        if not 0.0 <= self.confidence <= 1.0:
            message = "confidence must lie in [0, 1]"
            raise ValidationError(
                message, context={"record_id": self.record_id, "confidence": self.confidence}
            )
        overlap = set(self.supporting_run_ids) & set(self.contradicting_run_ids)
        if overlap:
            message = "a run cannot both support and contradict a claim"
            raise ValidationError(
                message, context={"record_id": self.record_id, "runs": sorted(overlap)}
            )

    @property
    def evidence_count(self) -> int:
        """Return how many runs bear on the claim, either way."""
        return len(self.supporting_run_ids) + len(self.contradicting_run_ids)

    @property
    def evidence_ratio(self) -> float:
        """Return the fraction of evidence that supports the claim.

        Returns:
            The fraction, or ``0.0`` when no evidence has been recorded - an
            unevidenced claim is not a supported one.
        """
        if self.evidence_count == 0:
            return 0.0
        return len(self.supporting_run_ids) / self.evidence_count

    @property
    def is_contested(self) -> bool:
        """Return whether any run contradicts the claim."""
        return bool(self.contradicting_run_ids)

    @property
    def is_current(self) -> bool:
        """Return whether the record has not been superseded."""
        return not self.superseded_by

    @property
    def is_regime_scoped(self) -> bool:
        """Return whether the claim is limited to a known market regime."""
        return self.regime is not MarketRegime.UNKNOWN


@dataclass(frozen=True, slots=True, kw_only=True)
class FailureRecord(DomainModel):
    """Something that did not work, recorded so it is not retried blindly.

    Attributes:
        failure_id: Stable identifier; derived from the content when omitted.
        subject: What was tried - a strategy, a feature, an approach.
        category: The kind of failure: ``overfit``, ``no_edge``,
            ``data_quality``, ``execution_cost``, ``implementation``.
        reason: Why it failed. Mandatory - an unexplained failure teaches
            nothing and will be repeated.
        run_ids: Runs that demonstrated the failure.
        experiment_id: The experiment it arose in.
        regime: Market regime it was observed in, when known.
        recoverable: Whether a variation might still work. Distinguishes "this
            idea is dead" from "this implementation was wrong", which are very
            different instructions to the next researcher.
        occurred_at: When it was observed, UTC.
        tags: Free-form labels.
        details: Supporting figures. Excluded from equality.

    Example:
        >>> failure = FailureRecord(
        ...     subject="momentum_v3",
        ...     category="overfit",
        ...     reason="Walk-forward efficiency 0.11 across 8 folds; in-sample only.",
        ...     run_ids=("run-4",),
        ... )
        >>> failure.is_dead_end
        True
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    subject: str
    category: str
    reason: str
    run_ids: tuple[str, ...] = ()
    experiment_id: str = ""
    regime: MarketRegime = MarketRegime.UNKNOWN
    recoverable: bool = False
    failure_id: str = ""
    occurred_at: datetime | None = None
    tags: tuple[str, ...] = ()
    details: dict[str, Any] = field(default_factory=dict, compare=False)

    def _normalise(self) -> None:
        """Canonicalise the text fields and derive the identity."""
        object.__setattr__(self, "subject", self.subject.strip())
        object.__setattr__(self, "category", self.category.strip().lower())
        object.__setattr__(self, "reason", " ".join(self.reason.split()))
        if self.occurred_at is not None:
            object.__setattr__(self, "occurred_at", ensure_utc(self.occurred_at))
        if not self.failure_id:
            object.__setattr__(
                self,
                "failure_id",
                content_id(
                    {
                        "subject": self.subject,
                        "category": self.category,
                        "reason": self.reason,
                        "regime": str(self.regime),
                    },
                    prefix="fail",
                ),
            )

    def _validate(self) -> None:
        """Check that the record names a subject, a category and a reason.

        Raises:
            ValidationError: If any of the three is empty. A failure record
                exists to stop the same thing being tried again, and it cannot
                do that without all three.
        """
        for name, value in (
            ("subject", self.subject),
            ("category", self.category),
            ("reason", self.reason),
        ):
            if not value:
                message = "a failure record must name its subject, category and reason"
                raise ValidationError(
                    message, context={"field": name, "failure_id": self.failure_id}
                )

    @property
    def is_dead_end(self) -> bool:
        """Return whether the approach should not be revisited.

        A non-recoverable failure is an instruction to the next researcher -
        human or agent - to spend the budget elsewhere.
        """
        return not self.recoverable
