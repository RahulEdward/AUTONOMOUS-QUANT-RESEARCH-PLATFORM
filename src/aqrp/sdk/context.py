"""Who is asking, and under what constraints.

One record. It travels with a call, is recorded on the answer's provenance, and
carries nothing the SDK decided for itself.

**Everything on it is the caller's.** The correlation identifier is theirs, the
actor label is theirs, the deadline is theirs, the metadata is theirs. There is
no field this package populates from the environment, no hostname, no process
id, no automatically generated trace id — because a value the SDK invented would
appear in a caller's audit log looking exactly like something they had chosen.

**The deadline is carried, not enforced by a background timer.** There is no
watchdog thread here and no cancellation machinery: :attr:`RequestContext.deadline_seconds`
is passed to whichever platform module accepts one, and is recorded either way.
A service that cannot honour it says so in its docstring rather than pretending.
Rule "no hidden background workers" is why.

``requested_at`` exists because an operator wants to know when a call was made.
**No digest reads it** — see :mod:`aqrp.sdk.identity`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.sdk.errors import SDKErrorCode, SDKRequestError

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime

__all__ = ["RequestContext"]


@dataclass(frozen=True, slots=True, kw_only=True)
class RequestContext:
    """The caller's own description of one call.

    Attributes:
        actor: Who is asking — a service name, a notebook, a user label. Free
            text, recorded and never interpreted. The SDK makes no authorisation
            decision on it; it is for attribution.
        correlation_id: The caller's identifier for the wider operation this
            call is part of, so an answer can be joined to whatever asked for
            it.
        deadline_seconds: How long the caller is prepared to wait. Passed
            through to platform modules that accept a deadline and recorded on
            the provenance regardless. **Not enforced by a timer here.**
        requested_at: When the caller made the call. Metadata; reaches no
            digest.
        metadata: Anything else the caller wants on the record.

    Raises:
        SDKRequestError: If the deadline is present and not positive.

    Example:
        >>> ctx = RequestContext(actor="research-notebook", correlation_id="study-14")
        >>> ctx.actor
        'research-notebook'
        >>> ctx.to_dict()["deadline_seconds"] is None
        True
        >>> RequestContext().is_anonymous
        True
    """

    actor: str = ""
    correlation_id: str = ""
    deadline_seconds: float | None = None
    requested_at: datetime | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Normalise the text fields and refuse an impossible deadline.

        Raises:
            SDKRequestError: If the deadline is present and not positive. A
                deadline of zero is refused rather than read as "no deadline",
                because the two readings are opposite.
        """
        object.__setattr__(self, "actor", self.actor.strip())
        object.__setattr__(self, "correlation_id", self.correlation_id.strip())
        if self.deadline_seconds is not None and self.deadline_seconds <= 0:
            message = "a request deadline must be positive; omit it to wait indefinitely"
            raise SDKRequestError(
                message,
                code=SDKErrorCode.REQUEST,
                context={"deadline_seconds": self.deadline_seconds},
            )
        object.__setattr__(
            self, "metadata", {str(key): self.metadata[key] for key in sorted(self.metadata)}
        )

    @property
    def is_anonymous(self) -> bool:
        """Return whether the caller declared who they are.

        Returns:
            ``True`` when no actor was named. Recorded rather than filled in:
            an attribution the SDK invented is worse than an absent one.
        """
        return not self.actor

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for this context.

        Returns:
            A JSON-ready mapping. An absent deadline is ``null``, never a
            default the caller did not choose.
        """
        return {
            "actor": self.actor,
            "correlation_id": self.correlation_id,
            "deadline_seconds": self.deadline_seconds,
            "requested_at": (None if self.requested_at is None else self.requested_at.isoformat()),
            "metadata": dict(self.metadata),
        }
