"""How long a memory is kept, and what it takes to say it has expired.

§14 of this module's contract asks for six retention kinds and one property that
matters more than any of them: **expiration must be deterministic from the supplied
policy and state**. Nothing here reads a clock, looks at an environment variable or
consults anything that could differ between two machines. A policy plus a
:class:`RetentionState` produce a :class:`RetentionDecision`, and the same pair
produces the same decision in any year on any machine, which is what makes a
retention sweep replayable.

**The state is passed in, always.** :class:`RetentionState` carries the moment to
evaluate against, the sessions and runs that have ended, and the bounded groups
with their members already in eviction order. A sweep that called
``datetime.now()`` for itself would give a different answer on every replay, and
the difference would be invisible: the expired set would simply be larger, and
nobody would be able to say why.

**Expiry marks; it does not delete.** A memory whose policy is met becomes
``EXPIRED`` and stays in the store. §14 says so in those words, and the reason is
the one that runs through this whole module: a research programme that cannot see
what it used to hold cannot explain why it did what it did. Removing an expired
memory is a separate, explicit act - see
:meth:`~aqrp.memory.consolidation.MemoryConsolidator.archive`.

**The bounded kinds evict by the same rule working memory does.** Priority first,
then the caller's declared sequence, then the identity as a tie-break. §8 fixes
that ordering for working memory and this reuses it deliberately: two eviction
rules would eventually disagree, and the disagreement would show up as a memory
that expired in one place and not the other.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from aqrp.memory.enums import MemoryPriority, RetentionKind
from aqrp.memory.errors import RetentionError
from aqrp.memory.identity import retention_identity
from aqrp.memory.serialization import (
    check_known_keys,
    field_int,
    field_str,
    read_schema_version,
    stamp,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

__all__ = [
    "BoundedCandidate",
    "MemoryRetentionPolicy",
    "RetentionDecision",
    "RetentionState",
    "eviction_key",
    "plan_bounded_expiry",
]


def eviction_key(
    *, priority: MemoryPriority, sequence: int, version_id: str
) -> tuple[int, int, str]:
    """Return the sort key that decides what goes first under pressure.

    §8 of the contract fixes this ordering: priority, then explicit recency, then a
    deterministic identity tie-break. It is the only eviction rule in the module -
    working memory and the bounded retention kinds both use it - because two rules
    would eventually disagree about one memory and neither answer would be wrong.

    Args:
        priority: The caller's declared handling priority.
        sequence: The caller's declared recency ordinal. Not a clock: §8 says
            *explicit* recency, and a counter the caller maintains is reproducible
            from the caller's own record of what it did.
        version_id: The version identifier, as the final tie-break. Present so the
            ordering is **total**: two memories with equal priority and equal
            sequence would otherwise be evicted in whatever order the underlying
            dictionary happened to yield, which is a different answer on a
            different day.

    Returns:
        A tuple that sorts smallest-first, where smallest is evicted first.

    Example:
        >>> low = eviction_key(priority=MemoryPriority.LOW, sequence=9, version_id="mv-a")
        >>> high = eviction_key(priority=MemoryPriority.HIGH, sequence=1, version_id="mv-b")
        >>> low < high
        True
    """
    return (priority.rank, sequence, version_id)


@dataclass(frozen=True, slots=True, kw_only=True)
class RetentionDecision:
    """What a policy said about one memory, and why.

    Attributes:
        expired: Whether the policy's condition has been met.
        reason: Why, in one line. Populated whether or not the memory expired,
            because "kept, because the policy is permanent" and "kept, because the
            session it is bound to is still open" are different facts and a sweep
            that reported only the expired set would lose both.
        policy_fingerprint: The identifier of the policy that decided.

    Example:
        >>> decision = RetentionDecision(
        ...     expired=False, reason="permanent", policy_fingerprint="mt-1"
        ... )
        >>> bool(decision)
        False
    """

    expired: bool
    reason: str
    policy_fingerprint: str

    def __bool__(self) -> bool:
        """Return whether the memory expired."""
        return self.expired

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical, round-trippable form."""
        return {
            "expired": self.expired,
            "reason": self.reason,
            "policy_fingerprint": self.policy_fingerprint,
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class RetentionState:
    """The world a retention policy is evaluated against, supplied by the caller.

    Every field here is something the caller knows and this module does not. That
    is the design: §14 requires expiry to be deterministic, and the only way to get
    that is to make the inputs explicit rather than ambient.

    Attributes:
        at: The moment to evaluate against. Required, and never defaulted to the
            current time - a sweep whose answer depended on when it was run would
            produce a different expired set on every replay of the same history.
        ended_sessions: The sessions that have finished.
        ended_runs: The runs that have finished.
        over_bound: The ``mv-`` identifiers the caller has determined fall outside
            a bounded-count or bounded-size policy, computed by
            :func:`plan_bounded_expiry` so that the rule lives in one place.

    Raises:
        RetentionError: If ``at`` is naive. A naive instant is an instant in an
            unstated timezone, and comparing one against a stored UTC timestamp is
            wrong by however many hours the writer's machine happened to be from
            Greenwich.

    Example:
        >>> from datetime import UTC, datetime
        >>> state = RetentionState(at=datetime(2026, 1, 1, tzinfo=UTC), ended_runs=("rr-1",))
        >>> "rr-1" in state.ended_runs
        True
    """

    at: datetime
    ended_sessions: tuple[str, ...] = ()
    ended_runs: tuple[str, ...] = ()
    over_bound: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """Refuse a state whose moment has no timezone.

        Raises:
            RetentionError: If ``at`` is naive.
        """
        if self.at.tzinfo is None:
            message = "a retention state states its moment in UTC; a naive instant is ambiguous"
            raise RetentionError(message, context={"at": self.at.isoformat()})

    @property
    def moment(self) -> datetime:
        """Return the evaluation moment in UTC."""
        return self.at.astimezone(UTC)


@dataclass(frozen=True, slots=True, kw_only=True)
class MemoryRetentionPolicy:
    """How long one memory is kept, and what ends it.

    Attributes:
        kind: What ends the memory.
        ttl_seconds: The lifetime, for ``TTL``.
        max_count: The ceiling, for ``BOUNDED_COUNT``.
        max_bytes: The ceiling, for ``BOUNDED_SIZE``, measured over the canonical
            JSON of the stored content.
        lifecycle_reference: The session or run the policy is bound to, for
            ``SESSION`` and ``RUN``.
        bound_key: The group the bounded kinds count or measure within. Two
            independent bounded sets with different keys never evict each other,
            which is what stops one noisy episode emptying another's working set.

    Raises:
        RetentionError: If the kind needs a bound and none was given, or needs a
            lifecycle reference and none was given.

    Example:
        >>> MemoryRetentionPolicy.permanent().kind
        <RetentionKind.PERMANENT: 'permanent'>
        >>> MemoryRetentionPolicy.ttl(3600).ttl_seconds
        3600
        >>> MemoryRetentionPolicy(kind=RetentionKind.TTL)
        Traceback (most recent call last):
        ...
        aqrp.memory.errors.RetentionError: a ttl retention policy states its bound...
    """

    kind: RetentionKind = RetentionKind.PERMANENT
    ttl_seconds: int = 0
    max_count: int = 0
    max_bytes: int = 0
    lifecycle_reference: str = ""
    bound_key: str = ""

    def __post_init__(self) -> None:
        """Refuse a policy that could never do what it says.

        Raises:
            RetentionError: If a bounded kind carries no positive bound, or a
                lifecycle-bound kind names no session or run. Refused rather than
                defaulted: a ``TTL`` policy with no lifetime that quietly became
                permanent is indistinguishable afterwards from one somebody chose,
                and §14 requires the expiry to follow from the policy.
        """
        if self.kind.needs_bound and self._bound() <= 0:
            message = f"a {self.kind.value} retention policy states its bound"
            raise RetentionError(
                message,
                context={
                    "kind": self.kind.value,
                    "ttl_seconds": self.ttl_seconds,
                    "max_count": self.max_count,
                    "max_bytes": self.max_bytes,
                },
            )
        if self.kind.needs_lifecycle_reference and not self.lifecycle_reference.strip():
            message = (
                f"a {self.kind.value} retention policy names the {self.kind.value} it ends with"
            )
            raise RetentionError(message, context={"kind": self.kind.value})

    def _bound(self) -> int:
        """Return the numeric bound this kind uses.

        Returns:
            The lifetime, count or size, or zero for the kinds that have none.
        """
        if self.kind is RetentionKind.TTL:
            return self.ttl_seconds
        if self.kind is RetentionKind.BOUNDED_COUNT:
            return self.max_count
        if self.kind is RetentionKind.BOUNDED_SIZE:
            return self.max_bytes
        return 0

    @classmethod
    def permanent(cls) -> MemoryRetentionPolicy:
        """Return the policy that never expires.

        Returns:
            A ``PERMANENT`` policy. The default everywhere a policy is optional,
            because the failure mode of keeping too much is an operator's problem
            and the failure mode of dropping too much is a research programme that
            cannot explain itself.

        Example:
            >>> MemoryRetentionPolicy.permanent().is_permanent
            True
        """
        return cls(kind=RetentionKind.PERMANENT)

    @classmethod
    def ttl(cls, seconds: int) -> MemoryRetentionPolicy:
        """Return a policy that expires a stated time after recording.

        Args:
            seconds: The lifetime.

        Returns:
            A ``TTL`` policy.

        Raises:
            RetentionError: If the lifetime is not positive.

        Example:
            >>> MemoryRetentionPolicy.ttl(60).kind
            <RetentionKind.TTL: 'ttl'>
        """
        return cls(kind=RetentionKind.TTL, ttl_seconds=seconds)

    @classmethod
    def for_session(cls, session_id: str) -> MemoryRetentionPolicy:
        """Return a policy that expires when a named session ends.

        Args:
            session_id: The session, as an opaque string.

        Returns:
            A ``SESSION`` policy.

        Raises:
            RetentionError: If the session is not named.

        Example:
            >>> MemoryRetentionPolicy.for_session("s-1").lifecycle_reference
            's-1'
        """
        return cls(kind=RetentionKind.SESSION, lifecycle_reference=session_id)

    @classmethod
    def for_run(cls, run_id: str) -> MemoryRetentionPolicy:
        """Return a policy that expires when a named run ends.

        Args:
            run_id: The run, as an opaque string.

        Returns:
            A ``RUN`` policy.

        Raises:
            RetentionError: If the run is not named.

        Example:
            >>> MemoryRetentionPolicy.for_run("rr-1").kind
            <RetentionKind.RUN: 'run'>
        """
        return cls(kind=RetentionKind.RUN, lifecycle_reference=run_id)

    @classmethod
    def bounded_count(cls, maximum: int, *, bound_key: str = "") -> MemoryRetentionPolicy:
        """Return a policy that keeps at most a stated number of memories.

        Args:
            maximum: The ceiling.
            bound_key: The group counted within.

        Returns:
            A ``BOUNDED_COUNT`` policy.

        Raises:
            RetentionError: If the ceiling is not positive.

        Example:
            >>> MemoryRetentionPolicy.bounded_count(20, bound_key="run-7").max_count
            20
        """
        return cls(kind=RetentionKind.BOUNDED_COUNT, max_count=maximum, bound_key=bound_key)

    @classmethod
    def bounded_size(cls, maximum_bytes: int, *, bound_key: str = "") -> MemoryRetentionPolicy:
        """Return a policy that keeps memories within a stated size.

        Args:
            maximum_bytes: The ceiling, over the canonical JSON of the content.
            bound_key: The group measured within.

        Returns:
            A ``BOUNDED_SIZE`` policy.

        Raises:
            RetentionError: If the ceiling is not positive.

        Example:
            >>> MemoryRetentionPolicy.bounded_size(4096).max_bytes
            4096
        """
        return cls(kind=RetentionKind.BOUNDED_SIZE, max_bytes=maximum_bytes, bound_key=bound_key)

    @property
    def is_permanent(self) -> bool:
        """Return whether this policy ever expires anything."""
        return self.kind is RetentionKind.PERMANENT

    @property
    def fingerprint(self) -> str:
        """Return the identifier of this policy.

        Returns:
            The identifier under the ``mt-`` prefix. In the version identity,
            because a memory kept forever and the same memory kept for an hour are
            two records of two different intentions - and because a policy that
            could be changed on a stored version would make §14's determinism a
            convention rather than a property.
        """
        return retention_identity(
            kind=self.kind.value,
            ttl_seconds=self.ttl_seconds,
            max_count=self.max_count,
            max_bytes=self.max_bytes,
            lifecycle_reference=self.lifecycle_reference,
            bound_key=self.bound_key,
        )

    def expires_at(self, created_at: datetime) -> datetime | None:
        """Return when a memory recorded at a given moment expires.

        Args:
            created_at: When the memory was recorded.

        Returns:
            The expiry instant for a ``TTL`` policy, and ``None`` for every other
            kind - not because they never expire, but because their expiry is not a
            time. A caller that treated ``None`` as "never" would be wrong about
            four of the six kinds, which is why this returns ``None`` rather than a
            far-future date.

        Example:
            >>> from datetime import UTC, datetime
            >>> start = datetime(2026, 1, 1, tzinfo=UTC)
            >>> MemoryRetentionPolicy.ttl(60).expires_at(start).minute
            1
            >>> MemoryRetentionPolicy.permanent().expires_at(start) is None
            True
        """
        if self.kind is not RetentionKind.TTL:
            return None
        moment = created_at if created_at.tzinfo is not None else created_at.replace(tzinfo=UTC)
        return moment.astimezone(UTC) + timedelta(seconds=self.ttl_seconds)

    def evaluate(
        self, state: RetentionState, *, created_at: datetime, version_id: str = ""
    ) -> RetentionDecision:
        """Return whether one memory has expired under this policy, and why.

        Args:
            state: The world to evaluate against, supplied by the caller.
            created_at: When the memory was recorded.
            version_id: The memory's version identifier, needed only by the bounded
                kinds, which are decided by :func:`plan_bounded_expiry` and passed
                in through :attr:`RetentionState.over_bound`.

        Returns:
            The decision, carrying a reason either way.

        Example:
            >>> from datetime import UTC, datetime
            >>> start = datetime(2026, 1, 1, tzinfo=UTC)
            >>> later = datetime(2026, 1, 2, tzinfo=UTC)
            >>> policy = MemoryRetentionPolicy.ttl(60)
            >>> policy.evaluate(RetentionState(at=later), created_at=start).expired
            True
            >>> policy.evaluate(RetentionState(at=start), created_at=start).expired
            False
            >>> session = MemoryRetentionPolicy.for_session("s-1")
            >>> session.evaluate(
            ...     RetentionState(at=later, ended_sessions=("s-1",)), created_at=start
            ... ).reason
            'the session it is bound to has ended'
        """
        if self.kind is RetentionKind.PERMANENT:
            return self._decision(expired=False, reason="the policy is permanent")
        if self.kind is RetentionKind.SESSION:
            ended = self.lifecycle_reference in state.ended_sessions
            return self._decision(
                expired=ended,
                reason=(
                    "the session it is bound to has ended"
                    if ended
                    else "the session it is bound to is still open"
                ),
            )
        if self.kind is RetentionKind.RUN:
            ended = self.lifecycle_reference in state.ended_runs
            return self._decision(
                expired=ended,
                reason=(
                    "the run it is bound to has ended"
                    if ended
                    else "the run it is bound to is still open"
                ),
            )
        if self.kind is RetentionKind.TTL:
            deadline = self.expires_at(created_at)
            elapsed = deadline is not None and state.moment >= deadline
            return self._decision(
                expired=elapsed,
                reason=(
                    "the stated lifetime has elapsed"
                    if elapsed
                    else "the stated lifetime has not elapsed"
                ),
            )
        outside = bool(version_id) and version_id in state.over_bound
        return self._decision(
            expired=outside,
            reason=(
                "it falls outside the stated bound"
                if outside
                else "it falls within the stated bound"
            ),
        )

    def _decision(self, *, expired: bool, reason: str) -> RetentionDecision:
        """Return a decision stamped with this policy's identifier.

        Args:
            expired: Whether the condition was met.
            reason: Why.

        Returns:
            The decision.
        """
        return RetentionDecision(
            expired=expired, reason=reason, policy_fingerprint=self.fingerprint
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical, round-trippable form."""
        return stamp(
            {
                "kind": self.kind.value,
                "ttl_seconds": self.ttl_seconds,
                "max_count": self.max_count,
                "max_bytes": self.max_bytes,
                "lifecycle_reference": self.lifecycle_reference,
                "bound_key": self.bound_key,
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> MemoryRetentionPolicy:
        """Rebuild a policy from its canonical form.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The reconstructed policy.

        Raises:
            MemorySpecError: If the schema version is unsupported or a key is
                unknown.
            RetentionError: If the stored kind is not a member of the vocabulary,
                or the stored policy is one that could never expire anything.

        Example:
            >>> policy = MemoryRetentionPolicy.ttl(30)
            >>> MemoryRetentionPolicy.from_dict(policy.to_dict()) == policy
            True
        """
        read_schema_version(payload, record="retention")
        check_known_keys(
            payload,
            known=[
                "kind",
                "ttl_seconds",
                "max_count",
                "max_bytes",
                "lifecycle_reference",
                "bound_key",
            ],
            record="retention",
        )
        raw = field_str(payload, "kind", default=RetentionKind.PERMANENT.value)
        try:
            kind = RetentionKind(raw)
        except ValueError as exc:
            message = "stored retention kind is not a member of the vocabulary"
            raise RetentionError(
                message,
                context={"value": raw, "known": [member.value for member in RetentionKind]},
                cause=exc,
            ) from exc
        return cls(
            kind=kind,
            ttl_seconds=field_int(payload, "ttl_seconds"),
            max_count=field_int(payload, "max_count"),
            max_bytes=field_int(payload, "max_bytes"),
            lifecycle_reference=field_str(payload, "lifecycle_reference"),
            bound_key=field_str(payload, "bound_key"),
        )

    def describe(self) -> dict[str, Any]:
        """Return the policy as a JSON-ready mapping, fingerprint included."""
        return {**self.to_dict(), "fingerprint": self.fingerprint}

    def __str__(self) -> str:
        """Return a compact human rendering."""
        if self.kind is RetentionKind.TTL:
            return f"ttl:{self.ttl_seconds}s"
        if self.kind.needs_lifecycle_reference:
            return f"{self.kind.value}:{self.lifecycle_reference}"
        if self.kind is RetentionKind.BOUNDED_COUNT:
            return f"bounded_count:{self.max_count}"
        if self.kind is RetentionKind.BOUNDED_SIZE:
            return f"bounded_size:{self.max_bytes}"
        return self.kind.value


@dataclass(frozen=True, slots=True, kw_only=True)
class BoundedCandidate:
    """One member of a bounded group, with everything needed to order it.

    Attributes:
        version_id: The memory version.
        priority: Its declared handling priority.
        sequence: Its declared recency ordinal.
        size_bytes: The size of its canonical content, for ``BOUNDED_SIZE``.

    Example:
        >>> candidate = BoundedCandidate(version_id="mv-1", priority=MemoryPriority.LOW, sequence=3)
        >>> candidate.order
        (1, 3, 'mv-1')
    """

    version_id: str
    priority: MemoryPriority = MemoryPriority.NORMAL
    sequence: int = 0
    size_bytes: int = 0

    @property
    def order(self) -> tuple[int, int, str]:
        """Return this candidate's eviction key."""
        return eviction_key(
            priority=self.priority, sequence=self.sequence, version_id=self.version_id
        )


def plan_bounded_expiry(
    policy: MemoryRetentionPolicy, candidates: Iterable[BoundedCandidate]
) -> tuple[str, ...]:
    """Return which members of a bounded group fall outside the bound.

    The bounded kinds are properties of a *set* rather than of one memory, so they
    are decided here and handed to :meth:`MemoryRetentionPolicy.evaluate` through
    :attr:`RetentionState.over_bound`. Keeping the rule in one function is what
    stops two implementations of "which ones go" drifting apart.

    Args:
        policy: A ``BOUNDED_COUNT`` or ``BOUNDED_SIZE`` policy.
        candidates: Every memory sharing the policy's bound key.

    Returns:
        The identifiers outside the bound, sorted. The group is ordered by
        :func:`eviction_key` - priority, then declared sequence, then identity - and
        the ones that go are taken from the front, which is the same rule working
        memory evicts by.

    Raises:
        RetentionError: If the policy is not one of the two bounded kinds. Asking
            a TTL policy which of a group falls outside a bound is a question with
            no answer, and returning an empty tuple would look like "none of them".

    Example:
        >>> policy = MemoryRetentionPolicy.bounded_count(2)
        >>> group = [
        ...     BoundedCandidate(version_id="mv-a", priority=MemoryPriority.LOW, sequence=1),
        ...     BoundedCandidate(version_id="mv-b", priority=MemoryPriority.HIGH, sequence=2),
        ...     BoundedCandidate(version_id="mv-c", priority=MemoryPriority.NORMAL, sequence=3),
        ... ]
        >>> plan_bounded_expiry(policy, group)
        ('mv-a',)
    """
    if policy.kind not in {RetentionKind.BOUNDED_COUNT, RetentionKind.BOUNDED_SIZE}:
        message = "only a bounded retention policy can say which members fall outside a bound"
        raise RetentionError(message, context={"kind": policy.kind.value})
    ordered = sorted(candidates, key=lambda candidate: candidate.order)
    if policy.kind is RetentionKind.BOUNDED_COUNT:
        surplus = len(ordered) - policy.max_count
        outside = ordered[:surplus] if surplus > 0 else []
        return tuple(sorted(candidate.version_id for candidate in outside))
    total = sum(candidate.size_bytes for candidate in ordered)
    outside_by_size: list[BoundedCandidate] = []
    for candidate in ordered:
        if total <= policy.max_bytes:
            break
        outside_by_size.append(candidate)
        total -= candidate.size_bytes
    return tuple(sorted(candidate.version_id for candidate in outside_by_size))
