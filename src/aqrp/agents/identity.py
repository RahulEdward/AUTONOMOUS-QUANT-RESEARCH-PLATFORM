"""Content-derived identity for everything the agent layer records.

Seven registers, every one a digest of the thing it names. **No clock, no random
token, no process identifier and no hostname reaches any of them**, which is the
same rule Modules 022 to 026 hold and matters more here than anywhere: an agent
whose action identifiers moved between runs would be an agent whose research could
not be replayed, and replay is the only way anybody checks an autonomous loop.

| Prefix | Register | Derived from |
|---|---|---|
| ``ag-`` | agent | name, charter, proposal strategy |
| ``ac-`` | charter | objective, requirements, criterion, limits, permissions |
| ``ah-`` | hypothesis | kind, statement, conditions, metric, declared space |
| ``ap-`` | proposal | hypothesis, session, ordinal |
| ``aa-`` | action | session, kind, ordinal, subject, detail |
| ``as-`` | session | agent, charter, objective key |
| ``ai-`` | interpretation | proposal, result fingerprint, criterion, outcome |

The **engine and schema versions are folded into every one**, so a record written by
a build that computes digests differently never shares an identifier with one
written by this build.

**The charter fingerprint is inside the agent identity, and the agent identity is
inside the session identity.** That chain is deliberate and is the mechanism behind
ADR-0038's first refusal: a charter cannot be edited, because editing it produces a
different charter, therefore a different agent, therefore a different session. There
is no path by which the same session identifier spans two different bars.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from aqrp.agents.errors import AgentError
from aqrp.core.errors import SerializationError
from aqrp.utils.hashing import canonical_json, hash_value

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

__all__ = [
    "ACTION_ID_PREFIX",
    "AGENT_ENGINE_VERSION",
    "AGENT_ID_PREFIX",
    "AGENT_SCHEMA_VERSION",
    "CHARTER_ID_PREFIX",
    "HYPOTHESIS_ID_PREFIX",
    "INTERPRETATION_ID_PREFIX",
    "PROPOSAL_ID_PREFIX",
    "SESSION_ID_PREFIX",
    "SUPPORTED_SCHEMA_VERSIONS",
    "action_identity",
    "agent_identity",
    "canonical_payload",
    "charter_identity",
    "hypothesis_identity",
    "interpretation_identity",
    "ordered_digest",
    "proposal_identity",
    "session_identity",
]

#: The agent layer's own version. Bumped when a change to this package could alter
#: the identifier an unchanged input derives.
AGENT_ENGINE_VERSION: Final[str] = "1.0.0"

#: The schema version stamped on every serialised agent document and folded into
#: every identifier.
AGENT_SCHEMA_VERSION: Final[str] = "1.0.0"

#: Every schema version this build can read.
SUPPORTED_SCHEMA_VERSIONS: Final[tuple[str, ...]] = (AGENT_SCHEMA_VERSION,)

#: Prefix on every agent identifier.
AGENT_ID_PREFIX: Final[str] = "ag-"

#: Prefix on every charter identifier.
CHARTER_ID_PREFIX: Final[str] = "ac-"

#: Prefix on every hypothesis identifier.
HYPOTHESIS_ID_PREFIX: Final[str] = "ah-"

#: Prefix on every proposal identifier.
PROPOSAL_ID_PREFIX: Final[str] = "ap-"

#: Prefix on every recorded-action identifier.
ACTION_ID_PREFIX: Final[str] = "aa-"

#: Prefix on every session identifier.
SESSION_ID_PREFIX: Final[str] = "as-"

#: Prefix on every interpretation identifier.
INTERPRETATION_ID_PREFIX: Final[str] = "ai-"


def canonical_payload(value: Any, *, field: str = "payload") -> Any:
    """Return a value proven to be canonically serialisable.

    Args:
        value: The candidate.
        field: The field name, for the error message.

    Returns:
        The value unchanged, once it has round-tripped through canonical JSON.

    Raises:
        AgentError: If the value cannot be canonically serialised. Refused here
            rather than at write time, because a value that cannot be serialised
            cannot be fingerprinted, and an agent record without a fingerprint is
            an action nobody can cite.

    Example:
        >>> canonical_payload({"b": 1, "a": 2})
        {'b': 1, 'a': 2}
        >>> canonical_payload(object())
        Traceback (most recent call last):
            ...
        aqrp.agents.errors.AgentError: an agent payload must be canonically ...
    """
    try:
        canonical_json(value)
    except (SerializationError, TypeError, ValueError) as exc:
        message = "an agent payload must be canonically serialisable"
        raise AgentError(message, context={"field": field, "problem": str(exc)}) from exc
    return value


def _digest(prefix: str, payload: Mapping[str, Any]) -> str:
    """Return a prefixed digest over a payload, stamped with engine and schema.

    Args:
        prefix: The register's prefix.
        payload: The identity-bearing mapping.

    Returns:
        The identifier, with both versions folded in so a record written under a
        schema this build reads differently never shares an identifier with one
        written under this schema.
    """
    stamped = {
        "engine": AGENT_ENGINE_VERSION,
        "schema": AGENT_SCHEMA_VERSION,
        **payload,
    }
    return f"{prefix}{hash_value(stamped)}"


def charter_identity(payload: Mapping[str, Any]) -> str:
    """Return the identifier of one charter.

    Args:
        payload: The charter's canonical form - its objective, every validation
            requirement, the success criterion, the limits and the permissions.

    Returns:
        The identifier under the ``ac-`` prefix.

        **This is the fingerprint of the bar.** It is folded into the agent
        identity and through it into the session identity, so weakening any part of
        a charter produces a different charter, a different agent and a different
        session. Two sessions cannot share an identifier and disagree about what
        counts as passing.

    Raises:
        AgentError: If the payload is not canonically serialisable.

    Example:
        >>> charter_identity({"objective": "does X hold on Y"}).startswith("ac-")
        True
    """
    return _digest(CHARTER_ID_PREFIX, {"charter": canonical_payload(payload, field="charter")})


def agent_identity(*, name: str, charter_id: str, strategy: str) -> str:
    """Return the identifier of one agent.

    Args:
        name: What the agent is called, as declared.
        charter_id: The ``ac-`` identifier of the charter it operates under.
        strategy: The name of its proposal strategy.

    Returns:
        The identifier under the ``ag-`` prefix. The charter is inside it, so "the
        same agent under a weaker charter" is not expressible.

    Example:
        >>> agent_identity(name="a", charter_id="ac-1", strategy="s").startswith("ag-")
        True
    """
    return _digest(
        AGENT_ID_PREFIX,
        {"name": name, "charter": charter_id, "strategy": strategy},
    )


def session_identity(*, agent_id: str, charter_id: str, objective_key: str) -> str:
    """Return the identifier of one research session.

    Args:
        agent_id: The ``ag-`` identifier of the agent running it.
        charter_id: The ``ac-`` identifier of the charter.
        objective_key: The caller's key for what this session is for, which is what
            separates two sessions of the same agent under the same charter.

    Returns:
        The identifier under the ``as-`` prefix. **No clock**: a session replayed
        from the same stores under the same charter carries the same identifier,
        which is what makes a replay comparable to the original rather than merely
        similar to it.

    Example:
        >>> session_identity(agent_id="ag-1", charter_id="ac-1", objective_key="k").startswith(
        ...     "as-"
        ... )
        True
    """
    return _digest(
        SESSION_ID_PREFIX,
        {"agent": agent_id, "charter": charter_id, "objective": objective_key},
    )


def hypothesis_identity(
    *,
    kind: str,
    statement: str,
    conditions: Mapping[str, Any],
    metric_key: str,
    space_key: str = "",
) -> str:
    """Return the identifier of one hypothesis.

    Args:
        kind: The member of :class:`~aqrp.agents.enums.HypothesisKind`, as a value.
        statement: What is claimed, in the proposer's words.
        conditions: The stated conditions it is claimed under.
        metric_key: The metric the claim is about.
        space_key: The declared space it was drawn from, where there was one.

    Returns:
        The identifier under the ``ah-`` prefix.

        **The metric is inside it.** Changing which metric a hypothesis is about
        produces a different hypothesis, which is how "we were always looking at
        Sharpe" is prevented from being said about a study that was designed around
        drawdown.

    Raises:
        AgentError: If the conditions are not canonically serialisable.

    Example:
        >>> first = hypothesis_identity(
        ...     kind="effect_exists", statement="s", conditions={}, metric_key="sharpe"
        ... )
        >>> second = hypothesis_identity(
        ...     kind="effect_exists", statement="s", conditions={}, metric_key="max_dd"
        ... )
        >>> first == second
        False
    """
    return _digest(
        HYPOTHESIS_ID_PREFIX,
        {
            "kind": kind,
            "statement": statement,
            "conditions": canonical_payload(conditions, field="conditions"),
            "metric": metric_key,
            "space": space_key,
        },
    )


def proposal_identity(*, hypothesis_id: str, session_id: str, ordinal: int) -> str:
    """Return the identifier of one proposal.

    Args:
        hypothesis_id: The ``ah-`` identifier proposed.
        session_id: The ``as-`` session it was proposed in.
        ordinal: Its position in that session's proposal ledger, counting from
            zero.

    Returns:
        The identifier under the ``ap-`` prefix. The ordinal is inside it, so the
        same hypothesis proposed twice in one session is two proposals - which is
        the arithmetic the trial count depends on.

    Example:
        >>> first = proposal_identity(hypothesis_id="ah-1", session_id="as-1", ordinal=0)
        >>> second = proposal_identity(hypothesis_id="ah-1", session_id="as-1", ordinal=1)
        >>> first == second
        False
    """
    return _digest(
        PROPOSAL_ID_PREFIX,
        {"hypothesis": hypothesis_id, "session": session_id, "ordinal": ordinal},
    )


def action_identity(
    *,
    session_id: str,
    kind: str,
    ordinal: int,
    subject_id: str = "",
    detail: Mapping[str, Any] | None = None,
) -> str:
    """Return the identifier of one recorded action.

    Args:
        session_id: The ``as-`` session it happened in.
        kind: The member of :class:`~aqrp.agents.enums.ActionKind`, as a value.
        ordinal: Its position in the action ledger, counting from zero.
        subject_id: What it was about - a proposal, a plan, a result.
        detail: Anything else the action carries.

    Returns:
        The identifier under the ``aa-`` prefix. The ordinal is in it, so the same
        action taken twice is two entries and the ledger cannot be compacted by
        deduplication.

    Raises:
        AgentError: If the detail is not canonically serialisable.

    Example:
        >>> action_identity(session_id="as-1", kind="proposed", ordinal=0).startswith("aa-")
        True
    """
    return _digest(
        ACTION_ID_PREFIX,
        {
            "session": session_id,
            "kind": kind,
            "ordinal": ordinal,
            "subject": subject_id,
            "detail": canonical_payload(dict(detail or {}), field="detail"),
        },
    )


def interpretation_identity(
    *,
    proposal_id: str,
    result_fingerprint: str,
    criterion_key: str,
    outcome: str,
) -> str:
    """Return the identifier of one interpretation.

    Args:
        proposal_id: The ``ap-`` proposal interpreted.
        result_fingerprint: The fingerprint of the research result read.
        criterion_key: The success criterion applied, **as the charter declared
            it**.
        outcome: The member of
            :class:`~aqrp.agents.enums.InterpretationOutcome`, as a value.

    Returns:
        The identifier under the ``ai-`` prefix.

        **All four are in it, the criterion included.** Re-interpreting the same
        result against a different criterion produces a different interpretation
        rather than an update to the first one, so an agent cannot arrive at a
        supported outcome by changing what it was measuring against.

    Example:
        >>> interpretation_identity(
        ...     proposal_id="ap-1",
        ...     result_fingerprint="rf",
        ...     criterion_key="c",
        ...     outcome="supported",
        ... ).startswith("ai-")
        True
    """
    return _digest(
        INTERPRETATION_ID_PREFIX,
        {
            "proposal": proposal_id,
            "result": result_fingerprint,
            "criterion": criterion_key,
            "outcome": outcome,
        },
    )


def ordered_digest(values: Sequence[str]) -> str:
    """Return a digest over a sequence, order included.

    Args:
        values: The values, in the order that matters.

    Returns:
        The digest. Used for ledger fingerprints, where the order **is** the
        content: a ledger holding the same entries in a different order recorded a
        different sequence of events.

    Example:
        >>> ordered_digest(["a", "b"]) == ordered_digest(["b", "a"])
        False
    """
    return hash_value(
        {
            "engine": AGENT_ENGINE_VERSION,
            "schema": AGENT_SCHEMA_VERSION,
            "values": list(values),
        }
    )
