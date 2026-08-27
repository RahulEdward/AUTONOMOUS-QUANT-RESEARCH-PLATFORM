"""Research orchestration, knowledge, memory and agents: the autonomy layer's face.

Four services fronting Modules 023, 025, 026 and 027 — the four furthest from
the data and the four where an SDK could do the most damage by being helpful.

**Orchestration executes a plan and does not discover one.**
:class:`ResearchService` runs the plan it is handed, one call at a time. There is
no method that builds a plan, extends one, or reruns a failed stage with
different parameters.

**Knowledge is stored and not concluded.** :class:`KnowledgeService` reads and
writes records. It draws no inference from what it holds, which is a prohibition
the import checker cannot see and Module 025's own guard enforces.

**Memory remembers and does not decide.** :class:`MemoryService` recalls in the
order Module 026 returns, and there is no relevance ranking here — an agent
acting on a silently-ordered view of memory produces reasoning that looks sound
and rests on a selection nobody recorded.

**An agent proposes and cannot lower the bar.** :class:`AgentService` steps a
loop the caller drives. It does not run one to completion, does not retry a
cycle, and cannot relax a charter.

**The loop is the caller's.** Module 027's agent is a state machine somebody
steps, deliberately, so that a partially-run agent is a first-class object rather
than a process somebody killed. :meth:`AgentService.run_cycle` steps it once.
There is no ``run_until``, no ``run_forever`` and no background driver — rule 7
(*no autonomous research loops*) is enforced by there being nothing here that
loops.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, ClassVar

from aqrp.research import ResearchOrchestrator
from aqrp.sdk.capabilities import Capability
from aqrp.sdk.services.base import Service

if TYPE_CHECKING:
    from collections.abc import Sequence

    from aqrp.agents import AgentSession, ResearchAgent
    from aqrp.knowledge import (
        KnowledgeItem,
        KnowledgeQuery,
        KnowledgeResult,
        KnowledgeSnapshot,
        KnowledgeStore,
    )
    from aqrp.memory import MemoryItem, MemoryQuery, MemoryResult, MemorySnapshot, MemoryStore
    from aqrp.research import ResearchContext, ResearchPlan, ResearchResult, StageGraph
    from aqrp.sdk.results import Response

__all__ = ["AgentService", "KnowledgeService", "MemoryService", "ResearchService"]


class ResearchService(Service):
    """Run a declared research plan. Module 023's public face.

    Delegates to :class:`aqrp.research.ResearchOrchestrator`. The orchestrator
    *executes a plan and does not discover one*: it runs the stages the plan
    names, in the order the plan states, and records what happened.

    This service adds a request identity and nothing else. It has no plan
    builder, no stage generator and no retry — a stage that failed is a fact the
    caller reads and acts on.
    """

    NAME: ClassVar[str] = "research"
    CAPABILITY: ClassVar[Capability] = Capability.RESEARCH
    DELEGATES_TO: ClassVar[tuple[str, ...]] = ("aqrp.research",)

    def __init__(self, *, orchestrator: ResearchOrchestrator | None = None, **kwargs: Any) -> None:
        """Construct the service over an orchestrator.

        Args:
            orchestrator: The orchestrator to front. A default one when
                omitted; a caller with their own stage registry or checkpoint
                store passes theirs.
            **kwargs: Passed to :class:`~aqrp.sdk.services.base.Service`.
        """
        super().__init__(**kwargs)
        self._orchestrator = orchestrator if orchestrator is not None else ResearchOrchestrator()

    def validate(self, plan: ResearchPlan) -> Response[StageGraph]:
        """Check a plan is runnable, without running it.

        Args:
            plan: The plan to check.

        Returns:
            The resolved stage graph, so a caller can see the order their plan
            actually implies before committing to it.

        Raises:
            SDKCapabilityError: If research orchestration is not available here.
            SDKValidationError: If the plan is not runnable.
        """
        return self._delegate(
            "validate",
            lambda: self._orchestrator.validate(plan),
            arguments={"plan": _label(plan)},
        )

    def run(
        self,
        plan: ResearchPlan,
        context: ResearchContext | None = None,
        *,
        attempt: int = 1,
        input_artifacts: Sequence[Any] = (),
        pause_after: Sequence[str] = (),
    ) -> Response[ResearchResult]:
        """Run exactly the plan the caller declared.

        Args:
            plan: The plan. Passed through unchanged — the SDK adds no stage,
                removes none and reorders none.
            context: The research context.
            attempt: Which attempt this is. **The caller's number**: this
                service does not retry, so it never increments one itself.
            input_artifacts: Artefacts to seed the run with.
            pause_after: Stage names to pause after, so a caller can inspect
                mid-plan.

        Returns:
            The result, carrying Module 023's own run identity.

        Raises:
            SDKCapabilityError: If research orchestration is not available here.
            SDKValidationError: If the plan is rejected.
            SDKExecutionError: If a stage fails and the plan does not tolerate
                it.
        """
        return self._delegate(
            "run",
            lambda: self._orchestrator.run(
                plan,
                context,
                attempt=attempt,
                input_artifacts=tuple(input_artifacts),
                pause_after=tuple(pause_after),
            ),
            arguments={
                "plan": _label(plan),
                "attempt": attempt,
                "pause_after": list(pause_after),
            },
        )


class KnowledgeService(Service):
    """Read and write knowledge records. Module 025's public face.

    Delegates to a caller-supplied :class:`aqrp.knowledge.KnowledgeStore`. The
    store is supplied rather than constructed because it holds state and a
    location; an SDK that built an in-memory one per call would silently discard
    everything written to it.

    **It stores and does not conclude.** There is no method here that summarises
    what the base holds, infers a claim from several records, or reports a
    consensus. Module 025's own guard enforces that inside the package; this
    service simply offers no surface for it.
    """

    NAME: ClassVar[str] = "knowledge"
    CAPABILITY: ClassVar[Capability] = Capability.KNOWLEDGE
    DELEGATES_TO: ClassVar[tuple[str, ...]] = ("aqrp.knowledge",)

    def __init__(self, *, store: KnowledgeStore | None = None, **kwargs: Any) -> None:
        """Construct the service over a knowledge store.

        Args:
            store: The store to front. Required for any operation; a service
                constructed without one raises
                :class:`~aqrp.sdk.errors.SDKConfigurationError` when used, which
                is better than silently writing into a store that vanishes.
            **kwargs: Passed to :class:`~aqrp.sdk.services.base.Service`.
        """
        super().__init__(**kwargs)
        self._store = store

    def put(self, item: KnowledgeItem) -> Response[KnowledgeItem]:
        """Store a knowledge item exactly as supplied.

        Args:
            item: The item. Passed through unchanged.

        Returns:
            What the store returned, carrying Module 025's own identity.

        Raises:
            SDKConfigurationError: If no store was supplied.
            SDKCapabilityError: If knowledge is not available here.
            SDKValidationError: If the item is rejected.
        """
        store = self._require_store("put")
        return self._delegate("put", lambda: store.put_item(item), arguments={"item": _label(item)})

    def get(self, item_id: str) -> Response[KnowledgeItem]:
        """Fetch one knowledge item by identifier.

        Args:
            item_id: The item's identifier.

        Returns:
            The item.

        Raises:
            SDKConfigurationError: If no store was supplied.
            SDKNotFoundError: If no such item exists.
        """
        store = self._require_store("get")
        return self._delegate(
            "get", lambda: store.get_item(item_id), arguments={"item_id": item_id}
        )

    def query(self, request: KnowledgeQuery) -> Response[KnowledgeResult]:
        """Run a declared query against the store.

        Args:
            request: Module 025's own query object. The filter is the caller's;
                this service adds none and reorders nothing.

        Returns:
            The result, in the store's own order.

        Raises:
            SDKConfigurationError: If no store was supplied.
            SDKCapabilityError: If knowledge is not available here.
        """
        store = self._require_store("query")
        return self._delegate(
            "query", lambda: store.query(request), arguments={"request": _label(request)}
        )

    def snapshot(self, version_ids: Sequence[str] | None = None) -> Response[KnowledgeSnapshot]:
        """Take a snapshot of the store's current state.

        Args:
            version_ids: Which versions to include; all of them when omitted.

        Returns:
            The snapshot, carrying Module 025's own snapshot identity.

        Raises:
            SDKConfigurationError: If no store was supplied.
        """
        store = self._require_store("snapshot")
        return self._delegate(
            "snapshot",
            lambda: store.snapshot(None if version_ids is None else list(version_ids)),
            arguments={"version_ids": None if version_ids is None else list(version_ids)},
        )

    def _require_store(self, operation: str) -> KnowledgeStore:
        """Return the store, refusing to proceed without one.

        Args:
            operation: What was attempted, for the error message.

        Returns:
            The store.

        Raises:
            SDKConfigurationError: If none was supplied.
        """
        return _require(
            self._store, service=self.NAME, operation=operation, what="a KnowledgeStore"
        )


class MemoryService(Service):
    """Read and write memories. Module 026's public face.

    Delegates to a caller-supplied :class:`aqrp.memory.MemoryStore`.

    **It remembers and does not decide.** :meth:`recall` returns what Module 026
    returns, in Module 026's order. There is no relevance ranking here, no
    re-sorting and no summarisation, because a silently-ordered view of memory
    produces downstream reasoning that looks sound and rests on a selection
    nobody recorded.

    Module 026's ``recall`` takes a ``reason``, and this service requires the
    caller to supply it rather than defaulting one: a retrieval with no stated
    purpose is a retrieval nobody can audit.
    """

    NAME: ClassVar[str] = "memory"
    CAPABILITY: ClassVar[Capability] = Capability.MEMORY
    DELEGATES_TO: ClassVar[tuple[str, ...]] = ("aqrp.memory",)

    def __init__(self, *, store: MemoryStore | None = None, **kwargs: Any) -> None:
        """Construct the service over a memory store.

        Args:
            store: The store to front.
            **kwargs: Passed to :class:`~aqrp.sdk.services.base.Service`.
        """
        super().__init__(**kwargs)
        self._store = store

    def put(self, item: MemoryItem) -> Response[MemoryItem]:
        """Store a memory exactly as supplied.

        Args:
            item: The memory. Passed through unchanged, including its declared
                grounding — the SDK never promotes an inferred memory to an
                observed one.

        Returns:
            What the store returned.

        Raises:
            SDKConfigurationError: If no store was supplied.
            SDKValidationError: If the memory is rejected.
        """
        store = self._require_store("put")
        return self._delegate("put", lambda: store.put_item(item), arguments={"item": _label(item)})

    def get(self, item_id: str) -> Response[MemoryItem]:
        """Fetch one memory by identifier.

        Args:
            item_id: The memory's identifier.

        Returns:
            The memory.

        Raises:
            SDKConfigurationError: If no store was supplied.
            SDKNotFoundError: If no such memory exists.
        """
        store = self._require_store("get")
        return self._delegate(
            "get", lambda: store.get_item(item_id), arguments={"item_id": item_id}
        )

    def recall(self, request: MemoryQuery, *, reason: str) -> Response[MemoryResult]:
        """Recall memories matching a declared query.

        Args:
            request: Module 026's own query. The filter is the caller's.
            reason: Why the recall is happening. **Required** — Module 026
                accepts an empty one and this service does not, because a
                retrieval with no stated purpose is one nobody can audit later.

        Returns:
            The result, in Module 026's own order. Not re-ranked.

        Raises:
            SDKConfigurationError: If no store was supplied.
            SDKRequestError: If no reason is given.
        """
        store = self._require_store("recall")
        if not reason.strip():
            _refuse(
                "a memory recall must state its reason",
                service=self.NAME,
                operation="recall",
            )
        return self._delegate(
            "recall",
            lambda: store.recall(request, reason=reason),
            arguments={"request": _label(request), "reason": reason},
        )

    def snapshot(self, version_ids: Sequence[str] | None = None) -> Response[MemorySnapshot]:
        """Take a snapshot of the store's current state.

        Args:
            version_ids: Which versions to include; all of them when omitted.

        Returns:
            The snapshot, carrying Module 026's own snapshot identity.

        Raises:
            SDKConfigurationError: If no store was supplied.
        """
        store = self._require_store("snapshot")
        return self._delegate(
            "snapshot",
            lambda: store.snapshot(None if version_ids is None else list(version_ids)),
            arguments={"version_ids": None if version_ids is None else list(version_ids)},
        )

    def _require_store(self, operation: str) -> MemoryStore:
        """Return the store, refusing to proceed without one.

        Args:
            operation: What was attempted, for the error message.

        Returns:
            The store.

        Raises:
            SDKConfigurationError: If none was supplied.
        """
        return _require(self._store, service=self.NAME, operation=operation, what="a MemoryStore")


class AgentService(Service):
    """Step a research agent, one cycle at a time. Module 027's public face.

    Delegates to :class:`aqrp.agents.ResearchAgent`. The agent is a state machine
    the caller steps — deliberately, so that a partially-run agent is a
    first-class object rather than a process somebody killed.

    **There is no loop here.** :meth:`run_cycle` advances the agent once and
    returns the outcome. There is no ``run_until``, no ``run_to_completion``, no
    scheduler and no background driver. Rule 7 is enforced structurally: an SDK
    that offered a loop would be the autonomous research runner, and Module 027's
    charter — immutable, fingerprinted into every plan, refusing a plan that asks
    for less validation than it declares — exists precisely so that the loop's
    bounds are somebody's stated decision.

    **The charter is the agent's, and cannot be relaxed here.** Nothing in this
    service accepts a charter override, a budget extension or a validation
    waiver.
    """

    NAME: ClassVar[str] = "agents"
    CAPABILITY: ClassVar[Capability] = Capability.AGENTS
    DELEGATES_TO: ClassVar[tuple[str, ...]] = ("aqrp.agents",)

    def new_session(self, agent: ResearchAgent) -> Response[AgentSession]:
        """Open a session for an agent.

        Args:
            agent: The caller's configured agent, charter included.

        Returns:
            The session, which the caller holds and steps.

        Raises:
            SDKCapabilityError: If agents are not available here.
            SDKExecutionError: If the session cannot be opened.
        """
        return self._delegate("new_session", agent.new_session, arguments={"agent": _label(agent)})

    def run_cycle(self, agent: ResearchAgent, session: AgentSession) -> Response[Any]:
        """Advance an agent by exactly one cycle.

        Args:
            agent: The agent.
            session: The session to advance. Module 027 owns the state; this
                service holds none of it between calls.

        Returns:
            The cycle outcome, carrying whatever Module 027 recorded — the
            proposals it made, and the ones it discarded, because a trial count
            that omits discarded proposals defeats every correction downstream.

        Raises:
            SDKCapabilityError: If agents are not available here.
            SDKValidationError: If the charter refuses the cycle.
            SDKExecutionError: If the cycle fails.
        """
        return self._delegate(
            "run_cycle",
            lambda: agent.run_cycle(session),
            arguments={"agent": _label(agent), "session": _label(session)},
        )


def _label(value: object) -> str:
    """Return a stable short label for an object, for a request identity.

    Args:
        value: The object.

    Returns:
        Its own identity where it publishes one, and its type name otherwise.
    """
    for attribute in ("identity", "fingerprint", "digest", "item_id", "session_id", "plan_id"):
        found = getattr(value, attribute, None)
        if found:
            return str(found)
    return type(value).__name__


def _require[T](value: T | None, *, service: str, operation: str, what: str) -> T:
    """Return a required collaborator, refusing to proceed without it.

    Args:
        value: The collaborator, or ``None``.
        service: The service's public name, for the error.
        operation: The method being attempted.
        what: What is missing, for the error message.

    Returns:
        The collaborator.

    Raises:
        SDKConfigurationError: If it is absent. Refused rather than substituted
            with an empty in-memory stand-in, because writing into a store that
            silently vanishes is worse than not writing at all.
    """
    if value is None:
        from aqrp.sdk.errors import SDKConfigurationError, SDKErrorCode  # noqa: PLC0415

        message = f"this {service} service was constructed without {what}"
        raise SDKConfigurationError(
            message,
            code=SDKErrorCode.CONFIGURATION,
            context={"service": service, "operation": operation, "required": what},
        )
    return value


def _refuse(message: str, *, service: str, operation: str) -> None:
    """Raise a request error for a malformed call.

    Args:
        message: What is wrong.
        service: The service's public name.
        operation: The method being attempted.

    Raises:
        SDKRequestError: Always.
    """
    from aqrp.sdk.errors import SDKErrorCode, SDKRequestError  # noqa: PLC0415

    raise SDKRequestError(
        message,
        code=SDKErrorCode.REQUEST,
        context={"service": service, "operation": operation},
    )
