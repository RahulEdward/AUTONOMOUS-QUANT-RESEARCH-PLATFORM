"""What happens to the part of an order a bar could not fill.

This module answers the question `PROJECT_STATUS.md` left open for Module 014.
The answer, in one sentence: **an unfilled remainder follows the order's time in
force, keeps its original terms, and is never re-priced.** The decision and the
alternatives are recorded in
``docs/adr/0020-a-partially-filled-remainder-follows-its-time-in-force.md``.

The mapping:

======  ================================================  ===================
TIF     Remainder                                          Enforced by
======  ================================================  ===================
GTC     rests, unchanged, until filled or cancelled        this module
DAY     rests until the end of the UTC calendar day        Module 013's expiry
IOC     cancelled on the bar it failed to fill on          this module
FOK     never partially fills at all                       this module
======  ================================================  ===================

Three things about that table are worth stating plainly, because each is a place
where a plausible alternative is wrong.

**The remainder is not re-priced.** A limit at 100 that filled half stays a limit
at 100. Re-pricing a resting order to the current market is a decision the
strategy did not make; an execution layer that made it would be testing a
different rule from the one submitted, and the difference would not appear
anywhere in the result.

**The remainder does not lose its place.** It keeps its submission sequence, so
two orders that could both fill on a bar fill in the same order on every replay
- which is what Module 013's order book exists to guarantee and what this must
not undermine.

**A cancelled remainder can never fill later.** Module 013 expires an IOC one bar
after activation, which is correct and is not sufficient: under same-bar fill
timing the engine runs a *second* matching pass at the same index, and a
remainder cancelled in the first pass would be offered the second. So the rule is
enforced here, at match time, by refusing an order that has already partially
filled - and the engine records the refusal in the ledger. Belt and braces, and
the braces are the ones that hold.

**Fill-or-kill is all-or-none, which Module 013 alone does not give.** The engine
expires an unfilled FOK after one bar, but nothing in it prevents a partial fill
first. :class:`TimeInForceRules` refuses the order outright the moment a bar
cannot absorb the whole of it, so no quantity ever trades - which is what
fill-or-kill means.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.domain.enums import TimeInForce
from aqrp.execution.enums import RemainderPolicy

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["DEFAULT_REMAINDER_POLICIES", "TimeInForceRules"]

#: How each time in force treats an unfilled remainder. This mapping *is* the
#: decision; everything else in the module applies it.
DEFAULT_REMAINDER_POLICIES: Mapping[TimeInForce, RemainderPolicy] = {
    TimeInForce.GTC: RemainderPolicy.REST,
    TimeInForce.DAY: RemainderPolicy.REST,
    TimeInForce.IOC: RemainderPolicy.CANCEL,
    TimeInForce.FOK: RemainderPolicy.REJECT_PARTIAL,
}


@dataclass(frozen=True, slots=True)
class TimeInForceRules:
    """Resolves a time in force to a remainder policy.

    A separate object rather than a function so that a venue whose behaviour
    differs can be modelled without rewriting the execution model - and so that
    the mapping in force appears in the run manifest, where two runs that
    treated an IOC differently can be told apart.

    Attributes:
        policies: The mapping. Defaults to
            :data:`DEFAULT_REMAINDER_POLICIES`; an override may change any
            entry, and every time in force must have one.

    Example:
        >>> rules = TimeInForceRules()
        >>> rules.policy_for(TimeInForce.IOC)
        <RemainderPolicy.CANCEL: 'cancel'>
        >>> rules.policy_for(TimeInForce.GTC)
        <RemainderPolicy.REST: 'rest'>
        >>> rules.permits_partial_fill(TimeInForce.FOK)
        False
    """

    policies: Mapping[TimeInForce, RemainderPolicy] = field(
        default_factory=lambda: dict(DEFAULT_REMAINDER_POLICIES)
    )

    def __post_init__(self) -> None:
        """Check that every time in force is covered.

        Raises:
            ExecutionConfigurationError: If a member has no policy. A partial
                mapping would silently fall back to resting, which is the
                permissive reading and the one that lets a cancelled remainder
                trade.
        """
        missing = [str(tif) for tif in TimeInForce if tif not in self.policies]
        if missing:
            from aqrp.execution.errors import (  # noqa: PLC0415 - local to the failure path
                ExecutionConfigurationError,
            )

            message = "every time in force needs a remainder policy"
            raise ExecutionConfigurationError(message, context={"missing": missing})

    def policy_for(self, time_in_force: TimeInForce) -> RemainderPolicy:
        """Return how a remainder under this time in force is treated.

        Args:
            time_in_force: The order's time in force.

        Returns:
            The policy.
        """
        return self.policies[time_in_force]

    def permits_partial_fill(self, time_in_force: TimeInForce) -> bool:
        """Return whether an order under this time in force may fill partly.

        Args:
            time_in_force: The order's time in force.

        Returns:
            ``False`` only for a policy of
            :attr:`~aqrp.execution.enums.RemainderPolicy.REJECT_PARTIAL`.
        """
        return self.policy_for(time_in_force) is not RemainderPolicy.REJECT_PARTIAL

    def cancels_remainder(self, time_in_force: TimeInForce) -> bool:
        """Return whether a remainder is cancelled rather than left resting.

        Args:
            time_in_force: The order's time in force.

        Returns:
            Whether the policy is
            :attr:`~aqrp.execution.enums.RemainderPolicy.CANCEL`.
        """
        return self.policy_for(time_in_force) is RemainderPolicy.CANCEL

    def fingerprint(self) -> dict[str, Any]:
        """Return the mapping in force, for the run manifest."""
        return {
            "time_in_force": {
                str(tif): str(self.policies[tif]) for tif in sorted(self.policies, key=str)
            },
            "day_boundary": "utc_calendar_day",
        }
