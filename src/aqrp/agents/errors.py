"""Typed failures the agent layer raises.

Nine kinds. They are separated because the correct response to each differs, and
because the two that matter most - :class:`BarLoweredError` and
:class:`HiddenSearchError` - must never be catchable by the same clause a caller
uses to swallow a malformed charter.

**The base class is not called ``AgentError`` alone by accident.** Every class here
derives from :class:`~aqrp.core.errors.PlatformError`, so each carries a
machine-readable ``code`` and JSON-serialisable ``context`` - which for this module
is the difference between "the agent stopped" and "the agent stopped, here is the
charter it was operating under and the plan it tried to submit".

**A charter cannot be built, or was edited.** :class:`CharterError`. A charter with
no objective, no validation requirement, a non-positive proposal limit, or an
attempt to produce a variant that asks for less than the original. Raised at
construction, because a malformed charter that reached a digest would be a
fingerprint for a bar nobody agreed to.

**The bar was lowered.** :class:`BarLoweredError`, and this is the one the module
exists to raise. A plan whose validation section asks for less than the charter
declares, a success criterion loosened after a result was seen, or a requirement
dropped between one proposal and the next. It is **refused, never clamped**: an
agent whose weak plan was silently strengthened would produce a record showing it
had asked for the strong one.

**A search happened outside the optimiser.** :class:`HiddenSearchError`. Recording a
conclusion without a trial count, or a trial count lower than the proposals the
ledger holds. Module 021 records every candidate so that the multiple-testing
correction has a true denominator; an agent that under-reports its proposals defeats
that, and this is where the under-report is caught.

**A hypothesis moved.** :class:`HypothesisError`. An interpretation recorded against
a hypothesis whose fingerprint has changed since it was proposed, a hypothesis with
no statement, or one whose declared space is empty. §4 of the boundary: the
fingerprint is taken *before* the result exists, and the record is refused if it
moved afterwards.

**The loop was asked for an impossible transition.** :class:`AgentStateError`. A
phase transition the state machine does not have, work submitted to a terminated
session, or a terminal state asked to continue. Shaped after Module 023's
:class:`~aqrp.research.StateTransitionError` because the guarantee is the same: no
terminal state is ever left.

**The charter's limits ran out.** :class:`AgentBudgetError` - raised only when a
caller asks for work a terminated session cannot do. **Ordinary exhaustion is not an
error**: like Module 023's budget, running out of proposals stops the loop and is
*recorded* as a :class:`~aqrp.agents.enums.TerminationReason`, because a research
programme that stopped because it had done what it was funded to do has not failed.

**The ledger was asked to forget.** :class:`ProposalLedgerError`. An entry appended
out of sequence, an entry that would overwrite a recorded one, or a removal. The
proposal ledger is append-only for the same reason Module 026's is: the discarded
proposals are the ones that would otherwise vanish, and they are the ones that make
the trial count true.

**Something asked this module to think in a way it must not.**
:class:`ForbiddenCapabilityError`, raised by :mod:`aqrp.agents.guard`. Ranking
hypotheses, scoring proposals, selecting a best result, fitting a model to choose
what to run, calling a language model, or naming a method in a way that claims any
of those. The agent proposes and records; it does not rank what it proposed.
"""

from __future__ import annotations

from aqrp.core.errors import PlatformError

__all__ = [
    "AgentBudgetError",
    "AgentError",
    "AgentStateError",
    "BarLoweredError",
    "CharterError",
    "ForbiddenCapabilityError",
    "HiddenSearchError",
    "HypothesisError",
    "ProposalLedgerError",
]


class AgentError(PlatformError):
    """Base class for every failure originating in the agent layer.

    Catching this catches everything in the module, which is occasionally what a
    caller wants and is usually not: :class:`BarLoweredError` and
    :class:`HiddenSearchError` describe an agent that was about to produce a
    misleading research record, and an ``except AgentError: continue`` that
    swallowed one alongside a typo in a charter would be the single most expensive
    line in a research programme.
    """


class CharterError(AgentError):
    """A charter cannot be built from what was supplied, or was asked to weaken.

    A charter with no objective, no validation requirement, a non-positive
    proposal or attempt limit, or a variant that asks for less than the original.

    Raised at construction so a malformed charter never reaches a digest. A
    fingerprint over a bar nobody agreed to is worse than no fingerprint, because
    every plan the agent emits would carry it and look authorised.
    """


class BarLoweredError(AgentError):
    """A plan, criterion or requirement asks for less than the charter declares.

    **The refusal this module exists for.** An agent that runs a study, fails
    validation and then runs a slightly weaker study has optimised its way past the
    gate, and no individual step in that sequence looks wrong.

    It is refused and **never clamped**. Silently strengthening a weak plan would
    produce a record showing the agent had asked for the strong one, which is a
    worse outcome than the failure: the weak request is evidence, and repairing it
    destroys the evidence.

    A person may replace a charter. The thing operating under one may not edit it.
    """


class HiddenSearchError(AgentError):
    """A conclusion was recorded without a true count of what was tried.

    Recording an outcome with no trial count, or with a count lower than the
    proposals the ledger holds - including the proposals that were discarded before
    they ran, which are exactly the ones that would otherwise disappear.

    An agent that proposes forty hypotheses over a week and reports each result on
    its own has reported forty studies of one trial rather than one study of forty.
    Module 021 records every candidate so that every multiple-testing correction has
    a true denominator; this is where an agent that would under-report its own
    denominator is stopped.

    **This module supplies the number and does not apply the correction.** The
    correction is Module 019's.
    """


class HypothesisError(AgentError):
    """A hypothesis is malformed, or moved after it was proposed.

    A hypothesis with no statement, one whose declared proposal space is empty, or
    an interpretation recorded against a fingerprint that has changed since the
    proposal was made.

    The fingerprint is taken **before** any result exists. Adjusting the hypothesis,
    the metric or the success criterion after seeing the outcome produces artefacts
    identical to those of an agent that had it right the first time, so the only
    place the difference survives is here.
    """


class AgentStateError(AgentError):
    """The loop was asked for a transition its state machine does not have.

    Work submitted to a terminated session, a phase reached out of order, or a
    terminal state asked to continue.

    Shaped after Module 023's ``StateTransitionError`` because the guarantee is the
    same one: **no terminal state is ever left**, and every ending but a completed
    one carries a recorded reason.
    """


class AgentBudgetError(AgentError):
    """A caller asked a terminated session to do more work.

    **Ordinary exhaustion is not an error.** Running out of proposals, attempts or
    wall clock stops the loop and is *recorded* as a
    :class:`~aqrp.agents.enums.TerminationReason`, exactly as Module 023 records
    budget exhaustion rather than raising it: a research programme that stopped
    because it had done what it was funded to do has not failed, and a stack trace
    would say it had.

    This is raised only when a caller ignores that and asks for another step
    anyway.
    """


class ProposalLedgerError(AgentError):
    """The proposal ledger was asked to rewrite or forget.

    An entry appended out of sequence, an entry that would overwrite a recorded
    one, or a removal.

    Append-only for the same reason Module 026's ledger is, with one addition
    specific to this module: **the discarded proposals are the point**. A proposal
    the agent generated and rejected before running it still happened, still counts
    toward what was tried, and is precisely the entry an agent optimising its own
    record would want gone.
    """


class ForbiddenCapabilityError(AgentError):
    """Something asked this module to rank, score, select or learn.

    Raised by :mod:`aqrp.agents.guard`. Ranking hypotheses, scoring proposals,
    selecting a best result, fitting a model to choose what to run next, calling a
    language model, embedding anything, or exposing a public name that claims any of
    those.

    The agent proposes, submits, interprets against a criterion it was given, and
    records. **It does not rank what it proposed**, and the guard walks this
    package's own public surface to check that no name suggests otherwise.
    """
