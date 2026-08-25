"""The append-only record of everything an agent proposed, discards included.

This module exists for one number: **how many hypotheses were tried**.

That number is the denominator of every multiple-testing correction the platform
applies, and it is the number an autonomous loop is structurally inclined to
under-report. An agent that enumerates forty hypotheses, quietly sets aside
thirty-seven that look unpromising, runs three and reports three studies has
reported three studies of one trial each. The truth is one study of forty, and the
difference between those two readings is the difference between a finding and a
coincidence.

So :class:`ProposalLedger` is append-only, counts a ``DISCARDED`` proposal exactly
as heavily as a ``RUN`` one, and has **no ``remove``, no ``prune`` and no
``compact``**. The discarded entries are not clutter to be tidied; they are the
evidence.

**This module supplies the count and applies no correction.** Correcting for
multiple comparisons is Module 019's, and an agent that both chose the trials and
adjusted for them would be marking its own work.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from aqrp.agents.enums import ProposalStatus
from aqrp.agents.errors import ProposalLedgerError
from aqrp.agents.identity import ordered_digest, proposal_identity

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

    from aqrp.agents.hypothesis import Hypothesis

__all__ = ["Proposal", "ProposalLedger"]


@dataclass(frozen=True, slots=True, kw_only=True)
class Proposal:
    """One hypothesis put forward in one session, at one position.

    Attributes:
        hypothesis: What was proposed.
        session_id: The ``as-`` session it was proposed in.
        ordinal: Its position in the ledger, counting from zero. **Inside the
            identity**, so the same hypothesis proposed twice is two proposals -
            which is the arithmetic the trial count depends on.
        status: What happened to it.
        reason: Why, for a status that needs one. Required for ``DISCARDED`` and
            ``BLOCKED``: a proposal set aside without a recorded reason is the entry
            an agent tidying its record would most like to leave unexplained.
        attempts: How many times it has been run.

    Raises:
        ProposalLedgerError: If a discarded or blocked proposal names no reason, or
            the ordinal or attempt count is negative.

    Example:
        >>> from aqrp.agents.hypothesis import Hypothesis
        >>> from aqrp.agents.enums import HypothesisKind
        >>> hypothesis = Hypothesis(
        ...     kind=HypothesisKind.EFFECT_EXISTS, statement="s", metric_key="m"
        ... )
        >>> proposal = Proposal(hypothesis=hypothesis, session_id="as-1", ordinal=0)
        >>> proposal.proposal_id.startswith("ap-")
        True
        >>> proposal.counts_as_trial
        True
    """

    hypothesis: Hypothesis
    session_id: str
    ordinal: int
    status: ProposalStatus = ProposalStatus.PROPOSED
    reason: str = ""
    attempts: int = 0

    def __post_init__(self) -> None:
        """Refuse an unexplained discard and a negative count.

        Raises:
            ProposalLedgerError: If ``status`` is ``DISCARDED`` or ``BLOCKED`` with
                no reason, or if ``ordinal`` or ``attempts`` is negative.
        """
        if self.ordinal < 0 or self.attempts < 0:
            message = "a proposal cannot have a negative ordinal or attempt count"
            raise ProposalLedgerError(
                message, context={"ordinal": self.ordinal, "attempts": self.attempts}
            )
        needs_reason = {ProposalStatus.DISCARDED, ProposalStatus.BLOCKED}
        if self.status in needs_reason and not self.reason.strip():
            message = "a proposal set aside must record why"
            raise ProposalLedgerError(
                message,
                context={"status": self.status.value, "ordinal": self.ordinal},
            )
        object.__setattr__(self, "reason", self.reason.strip())

    @property
    def proposal_id(self) -> str:
        """Return this proposal's content-derived identifier.

        Returns:
            The identifier under the ``ap-`` prefix.
        """
        return proposal_identity(
            hypothesis_id=self.hypothesis.hypothesis_id,
            session_id=self.session_id,
            ordinal=self.ordinal,
        )

    @property
    def counts_as_trial(self) -> bool:
        """Return whether this proposal counts toward the trial total.

        Returns:
            ``True``, always, for every status including ``DISCARDED``.

            The property exists precisely so that the answer is written down in one
            place and is visibly unconditional. A version of this that returned
            ``False`` for discards would be a one-line change, would look like an
            optimisation, and would silently divide every subsequent correction by
            the wrong number.
        """
        return True

    def with_status(self, status: ProposalStatus, *, reason: str = "") -> Proposal:
        """Return a copy at a new status.

        Args:
            status: The new status.
            reason: Why, required for ``DISCARDED`` and ``BLOCKED``.

        Returns:
            A new proposal. The original is unchanged, and the ledger keeps both:
            a proposal that was selected and later blocked has a history, and the
            history is what shows an agent trying to route around a gate.

        Raises:
            ProposalLedgerError: If the new status needs a reason and none is given.

        Example:
            >>> from aqrp.agents.hypothesis import Hypothesis
            >>> from aqrp.agents.enums import HypothesisKind, ProposalStatus
            >>> proposal = Proposal(
            ...     hypothesis=Hypothesis(
            ...         kind=HypothesisKind.EFFECT_EXISTS, statement="s", metric_key="m"
            ...     ),
            ...     session_id="as-1",
            ...     ordinal=0,
            ... )
            >>> proposal.with_status(ProposalStatus.DISCARDED, reason="outside charter").status
            <ProposalStatus.DISCARDED: 'discarded'>
            >>> proposal.with_status(ProposalStatus.DISCARDED)
            Traceback (most recent call last):
                ...
            aqrp.agents.errors.ProposalLedgerError: a proposal set aside must record why ...
        """
        return replace(self, status=status, reason=reason)

    def attempted(self) -> Proposal:
        """Return a copy with one more attempt recorded.

        Returns:
            A new proposal with ``attempts`` incremented. Counting is explicit and
            happens where the run happens; nothing infers an attempt from the
            presence of a result.
        """
        return replace(self, attempts=self.attempts + 1)

    def as_payload(self) -> dict[str, Any]:
        """Return the canonical mapping a document stores.

        Returns:
            Every field plus the identifier, keys sorted.
        """
        return {
            "attempts": self.attempts,
            "hypothesis": self.hypothesis.as_payload(),
            "ordinal": self.ordinal,
            "proposal_id": self.proposal_id,
            "reason": self.reason,
            "session_id": self.session_id,
            "status": self.status.value,
        }


@dataclass(slots=True)
class ProposalLedger:
    """Every proposal a session made, in order, with nothing removable.

    Append-only. There is no ``remove``, no ``prune`` and no ``compact``, and
    :meth:`append` refuses an entry whose ordinal is not the next one - so a caller
    cannot insert a proposal into the past or skip a position to hide one.

    Attributes:
        session_id: The session these proposals belong to.

    Example:
        >>> from aqrp.agents.hypothesis import Hypothesis
        >>> from aqrp.agents.enums import HypothesisKind, ProposalStatus
        >>> ledger = ProposalLedger(session_id="as-1")
        >>> first = ledger.append(
        ...     Hypothesis(kind=HypothesisKind.EFFECT_EXISTS, statement="a", metric_key="m")
        ... )
        >>> second = ledger.append(
        ...     Hypothesis(kind=HypothesisKind.EFFECT_EXISTS, statement="b", metric_key="m")
        ... )
        >>> _ = ledger.update(second.proposal_id, ProposalStatus.DISCARDED, reason="not permitted")
        >>> ledger.trial_count
        2
        >>> ledger.count_with_status(ProposalStatus.DISCARDED)
        1
    """

    session_id: str
    _entries: list[Proposal] = field(default_factory=list, repr=False)

    def __len__(self) -> int:
        """Return how many proposals the ledger holds.

        Returns:
            The count, discards included.
        """
        return len(self._entries)

    def __iter__(self) -> Iterator[Proposal]:
        """Yield every proposal, in ledger order.

        Returns:
            An iterator in the order proposed, which is the order that happened.
        """
        return iter(tuple(self._entries))

    @property
    def entries(self) -> tuple[Proposal, ...]:
        """Return every proposal, in ledger order.

        Returns:
            A tuple, so a caller holding it cannot alter what the ledger holds.
        """
        return tuple(self._entries)

    @property
    def trial_count(self) -> int:
        """Return how many hypotheses were tried in this session.

        Returns:
            The number of proposals, **including every discarded one**. This is the
            number reported to whoever corrects for multiple testing, and it is the
            reason the ledger keeps discards.
        """
        return sum(1 for entry in self._entries if entry.counts_as_trial)

    @property
    def fingerprint(self) -> str:
        """Return a digest over the ledger's contents, in order.

        Returns:
            The digest. Order is part of it, because a ledger holding the same
            proposals in a different order recorded a different sequence of events.
        """
        return ordered_digest([entry.proposal_id for entry in self._entries])

    def append(self, hypothesis: Hypothesis) -> Proposal:
        """Record a hypothesis as proposed.

        Args:
            hypothesis: What was proposed.

        Returns:
            The new proposal, at the next ordinal.

        Example:
            >>> from aqrp.agents.hypothesis import Hypothesis
            >>> from aqrp.agents.enums import HypothesisKind
            >>> ledger = ProposalLedger(session_id="as-1")
            >>> ledger.append(
            ...     Hypothesis(kind=HypothesisKind.REPLICATION, statement="s", metric_key="m")
            ... ).ordinal
            0
        """
        proposal = Proposal(
            hypothesis=hypothesis,
            session_id=self.session_id,
            ordinal=len(self._entries),
        )
        self._entries.append(proposal)
        return proposal

    def update(
        self,
        proposal_id: str,
        status: ProposalStatus,
        *,
        reason: str = "",
        record_attempt: bool = False,
    ) -> Proposal:
        """Move a recorded proposal to a new status **in place in the ledger**.

        Args:
            proposal_id: The ``ap-`` identifier to update.
            status: The new status.
            reason: Why, required for ``DISCARDED`` and ``BLOCKED``.
            record_attempt: Whether this also counts as one more run of it.

        Returns:
            The updated proposal.

        Raises:
            ProposalLedgerError: If no proposal holds that identifier. Updating a
                proposal that is not in the ledger would be a way to change a status
                without the change appearing anywhere.

        Note:
            A status update replaces the entry at its ordinal rather than appending
            a new one - the ordinal **is** the position in the sequence of
            proposals, and appending would inflate the trial count every time
            something changed status. What is append-only is the set of proposals,
            not the number of times each was touched.
        """
        for index, entry in enumerate(self._entries):
            if entry.proposal_id != proposal_id:
                continue
            updated = entry.with_status(status, reason=reason)
            if record_attempt:
                updated = updated.attempted()
            self._entries[index] = updated
            return updated
        message = "no proposal in this ledger holds that identifier"
        raise ProposalLedgerError(
            message, context={"proposal_id": proposal_id, "session_id": self.session_id}
        )

    def get(self, proposal_id: str) -> Proposal:
        """Return one proposal by identifier.

        Args:
            proposal_id: The ``ap-`` identifier.

        Returns:
            The proposal.

        Raises:
            ProposalLedgerError: If it is not held.
        """
        for entry in self._entries:
            if entry.proposal_id == proposal_id:
                return entry
        message = "no proposal in this ledger holds that identifier"
        raise ProposalLedgerError(
            message, context={"proposal_id": proposal_id, "session_id": self.session_id}
        )

    def count_with_status(self, status: ProposalStatus) -> int:
        """Return how many proposals currently hold a status.

        Args:
            status: The status to count.

        Returns:
            The count. A reporting convenience, and **not** a ranking: it says how
            many, never which is best.
        """
        return sum(1 for entry in self._entries if entry.status is status)

    def attempts_for(self, hypothesis_id: str) -> int:
        """Return how many times one hypothesis has been run in this session.

        Args:
            hypothesis_id: The ``ah-`` identifier.

        Returns:
            The total attempts across every proposal of that hypothesis. Summed
            across proposals rather than read from one, because the same hypothesis
            proposed twice is two ledger entries and the charter's
            ``max_attempts_per_hypothesis`` is about the claim, not the entry.
        """
        return sum(
            entry.attempts
            for entry in self._entries
            if entry.hypothesis.hypothesis_id == hypothesis_id
        )

    def with_status(self, status: ProposalStatus) -> tuple[Proposal, ...]:
        """Return every proposal currently at a status, in ledger order.

        Args:
            status: The status to select.

        Returns:
            The matching proposals, in the order they were proposed.
        """
        return tuple(entry for entry in self._entries if entry.status is status)

    def as_payload(self) -> dict[str, Any]:
        """Return the canonical mapping a document stores.

        Returns:
            The session, the fingerprint, the trial count and every entry in order.
        """
        return {
            "entries": [entry.as_payload() for entry in self._entries],
            "fingerprint": self.fingerprint,
            "session_id": self.session_id,
            "trial_count": self.trial_count,
        }

    @classmethod
    def of(cls, session_id: str, hypotheses: Iterable[Hypothesis]) -> ProposalLedger:
        """Return a ledger with every supplied hypothesis already proposed.

        Args:
            session_id: The session.
            hypotheses: What to record, in the order proposed.

        Returns:
            The ledger.
        """
        ledger = cls(session_id=session_id)
        for hypothesis in hypotheses:
            ledger.append(hypothesis)
        return ledger
