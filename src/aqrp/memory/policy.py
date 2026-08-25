"""The rules one store operates under, named and fingerprinted.

§3 of this module's contract asks for a ``MemoryPolicy`` and §22 asks a snapshot to
capture the **policy version**. :class:`MemoryPolicy` is both: a small frozen record
of the decisions a store was configured with, and an identifier derived from them.

Four decisions, and each one is something a caller would otherwise have to
remember they had made:

* how many memories the bounded working set holds,
* what retention applies when a caller records one without saying,
* whether a retrieval may widen a scope when the *query* does not say
  (it may not - the field exists so the answer is written down rather than
  assumed),
* how many answers the store's own query cache remembers.

**The policy is in the cache key and in the snapshot fingerprint.** §24 requires a
cache to be invalidated by a policy change and §22 requires a snapshot to record
the policy version; both fall out of the identifier appearing in both places. A
store reconfigured with a smaller working set answers differently, and an answer
cached under the old configuration must not be reachable under the new one.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final

from aqrp.memory.errors import MemorySpecError
from aqrp.memory.identity import MEMORY_ENGINE_VERSION, MEMORY_SCHEMA_VERSION, policy_identity
from aqrp.memory.retention import MemoryRetentionPolicy
from aqrp.memory.serialization import (
    check_known_keys,
    field_bool,
    field_int,
    field_mapping,
    read_schema_version,
    stamp,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = [
    "DEFAULT_CACHE_CAPACITY",
    "DEFAULT_WORKING_CAPACITY",
    "MemoryPolicy",
]

#: How many memories a bounded working set holds by default. Small on purpose: §8
#: says working memory is bounded, and a default large enough that nobody ever hit
#: it would make the bound a decoration rather than a rule anyone had thought about.
DEFAULT_WORKING_CAPACITY: Final[int] = 64

#: How many distinct questions one store's cache remembers. Small on purpose: the
#: cache exists to make a repeated question cheap within one session, not to be a
#: second copy of the store.
DEFAULT_CACHE_CAPACITY: Final[int] = 128


@dataclass(frozen=True, slots=True, kw_only=True)
class MemoryPolicy:
    """The configuration one store runs under, as a fingerprinted value.

    Attributes:
        working_capacity: How many memories the bounded working set holds.
        default_retention: What applies to a memory recorded without a policy.
            Defaults to permanent, because the failure mode of keeping too much is
            an operator's problem and the failure mode of dropping too much is a
            research programme that cannot explain itself.
        allow_scope_inheritance: Whether a retrieval **may** widen a scope when the
            query asks it to. Defaults to ``True``, and setting it to ``False``
            makes :attr:`~aqrp.memory.query.MemoryFilter.include_ancestors` a
            refusal rather than a widening - which is what a caller wants in a
            store whose scopes carry a confidentiality meaning. It never causes
            widening on its own: §5 requires the query to ask.
        cache_capacity: How many answers the store's query cache remembers.
        label: A name for the configuration, for reports.
        metadata: Structured metadata. In the identity, because a policy is a
            configuration and two configurations that differ in any recorded way
            are two policies.

    Raises:
        MemorySpecError: If either capacity is not positive.

    Example:
        >>> policy = MemoryPolicy()
        >>> policy.policy_id.startswith("mg-")
        True
        >>> MemoryPolicy(working_capacity=8).policy_id == policy.policy_id
        False
    """

    working_capacity: int = DEFAULT_WORKING_CAPACITY
    default_retention: MemoryRetentionPolicy = field(
        default_factory=MemoryRetentionPolicy.permanent
    )
    allow_scope_inheritance: bool = True
    cache_capacity: int = DEFAULT_CACHE_CAPACITY
    label: str = "default"
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse a policy that could not run a store.

        Raises:
            MemorySpecError: If the working capacity or cache capacity is not
                positive. A zero-capacity working set that silently accepted writes
                would look like a working set and behave like a shredder.
        """
        if self.working_capacity <= 0:
            message = "a working set states a positive capacity; an unbounded one is not bounded"
            raise MemorySpecError(message, context={"working_capacity": self.working_capacity})
        if self.cache_capacity <= 0:
            message = "a memory cache states a positive capacity; an unbounded cache is a leak"
            raise MemorySpecError(message, context={"cache_capacity": self.cache_capacity})

    @property
    def policy_id(self) -> str:
        """Return the identifier of this configuration.

        Returns:
            The identifier under the ``mg-`` prefix. Carried into the cache key -
            §24 - and into the snapshot's logical fingerprint - §22 - so a
            reconfigured store never reads the previous configuration's answers and
            never claims a previous configuration's state.
        """
        return policy_identity(
            {
                "working_capacity": self.working_capacity,
                "default_retention": self.default_retention.fingerprint,
                "allow_scope_inheritance": self.allow_scope_inheritance,
                "cache_capacity": self.cache_capacity,
                "label": self.label,
                "metadata": dict(self.metadata),
            }
        )

    @property
    def engine_version(self) -> str:
        """Return the memory engine's version, for a snapshot's record."""
        return MEMORY_ENGINE_VERSION

    @property
    def schema_version(self) -> str:
        """Return the schema version, for a snapshot's record."""
        return MEMORY_SCHEMA_VERSION

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical, round-trippable form."""
        return stamp(
            {
                "working_capacity": self.working_capacity,
                "default_retention": self.default_retention.to_dict(),
                "allow_scope_inheritance": self.allow_scope_inheritance,
                "cache_capacity": self.cache_capacity,
                "label": self.label,
                "metadata": dict(self.metadata),
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> MemoryPolicy:
        """Rebuild a policy from its canonical form.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The reconstructed policy.

        Raises:
            MemorySpecError: If the schema version is unsupported, a key is
                unknown, or a capacity is not positive.

        Example:
            >>> policy = MemoryPolicy(label="tight", working_capacity=8)
            >>> MemoryPolicy.from_dict(policy.to_dict()) == policy
            True
        """
        read_schema_version(payload, record="policy")
        check_known_keys(
            payload,
            known=[
                "working_capacity",
                "default_retention",
                "allow_scope_inheritance",
                "cache_capacity",
                "label",
                "metadata",
            ],
            record="policy",
        )
        retention = payload.get("default_retention")
        return cls(
            working_capacity=field_int(
                payload, "working_capacity", default=DEFAULT_WORKING_CAPACITY
            ),
            default_retention=(
                MemoryRetentionPolicy.from_dict(retention)
                if isinstance(retention, dict)
                else MemoryRetentionPolicy.permanent()
            ),
            allow_scope_inheritance=field_bool(payload, "allow_scope_inheritance", default=True),
            cache_capacity=field_int(payload, "cache_capacity", default=DEFAULT_CACHE_CAPACITY),
            label=str(payload.get("label", "default")),
            metadata=field_mapping(payload, "metadata"),
        )

    def describe(self) -> dict[str, Any]:
        """Return the policy as a JSON-ready mapping, identifier included."""
        return {
            **self.to_dict(),
            "policy_id": self.policy_id,
            "engine_version": self.engine_version,
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.label} (working {self.working_capacity}, cache {self.cache_capacity})"
