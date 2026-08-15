"""Why an order was allowed, or was not - recorded so it can be checked later.

A risk engine that answers "rejected" has not done its job. The question a
researcher asks three weeks later is *which* limit, *how far* past it, and
*what* the portfolio looked like at the time, and none of those can be
reconstructed from a boolean.

Every decision therefore carries:

* the order, as proposed, frozen;
* the portfolio snapshot it was evaluated against, frozen;
* the **projected** portfolio - what the state would have been had the order
  filled - frozen;
* one :class:`RuleResult` per rule that was evaluated, each naming the rule, the
  unit, the current value, the projected value and the configured limit;
* the decision, and when it is a refusal, the rule that produced it.

**A refusal is data, not a failure.** It is appended to the audit trail and
counted. A strategy whose orders are mostly refused has told the researcher
something important, and an engine that dropped the refusals would present it as
a strategy that simply traded less - which is Module 013's rule for order
rejections, applied here for the same reason.

**Nothing in a decision is a live reference.** The snapshot and the projection
are frozen values, not views onto a mutable portfolio. A decision holding a
reference to the book would change its own history every time the next fill
arrived, and an audit trail whose past changes is not an audit trail.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from aqrp.portfolio.enums import OrderDirection, RiskState, RuleSeverity
from aqrp.portfolio.exposure import safe_ratio

if TYPE_CHECKING:
    from collections.abc import Iterator
    from datetime import datetime

    from aqrp.portfolio.snapshot import PortfolioSnapshot

__all__ = ["RiskAuditTrail", "RiskDecision", "RuleResult"]


@dataclass(frozen=True, slots=True, kw_only=True)
class RuleResult:
    """One rule's verdict on one order.

    Attributes:
        rule: The rule's identifier, matching the limit it enforces.
        passed: Whether the projected portfolio satisfies it.
        severity: What a breach does to the portfolio's state.
        unit: What the three numbers are measured in - ``fraction_of_equity``,
            ``fraction_of_gross``, ``multiple``, ``quantity``, ``currency`` or
            ``count``. Stated because the same limit name means different things
            in different units and a report that omitted it would be unreadable.
        current: The value before the order.
        projected: The value the order would produce.
        limit: The configured limit.
        measurable: Whether the rule could be evaluated at all. A stop-based
            rule against an order with no stop is *not measurable*, which is a
            third outcome and is neither a pass nor a breach.
        detail: What the rule wants a reader to know, free text.

    Example:
        >>> result = RuleResult(
        ...     rule="max_gross_exposure",
        ...     passed=False,
        ...     severity=RuleSeverity.RESTRICT,
        ...     unit="fraction_of_equity",
        ...     current=0.8,
        ...     projected=1.1,
        ...     limit=1.0,
        ... )
        >>> result.headroom
        -0.10000000000000009
        >>> result.utilisation
        1.1
    """

    rule: str
    passed: bool
    severity: RuleSeverity = RuleSeverity.RESTRICT
    unit: str = "fraction_of_equity"
    current: float = 0.0
    projected: float = 0.0
    limit: float = 0.0
    measurable: bool = True
    detail: str = ""

    @property
    def headroom(self) -> float:
        """Return how much room the limit still has after the order."""
        return self.limit - self.projected

    @property
    def utilisation(self) -> float:
        """Return the projected value as a share of the limit.

        Returns:
            The share, or ``0.0`` when the limit is not positive. This is what a
            warning band is measured against.
        """
        return safe_ratio(self.projected, self.limit)

    def is_warning(self, ratio: float) -> bool:
        """Return whether the order lands inside the warning band.

        Args:
            ratio: The share of a limit at which a warning is reported.

        Returns:
            Whether the rule passed but sits at or above the band. A breached
            rule is not also a warning - it has already produced the stronger
            state, and reporting both would double-count it.
        """
        return self.passed and self.measurable and self.utilisation >= ratio

    def to_dict(self) -> dict[str, object]:
        """Return the result as a JSON-serialisable mapping."""
        return {
            "rule": self.rule,
            "passed": self.passed,
            "measurable": self.measurable,
            "severity": str(self.severity),
            "unit": self.unit,
            "current": self.current,
            "projected": self.projected,
            "limit": self.limit,
            "headroom": self.headroom,
            "utilisation": self.utilisation,
            "detail": self.detail,
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class RiskDecision:
    """The whole reasoning behind allowing or refusing one order.

    Attributes:
        order_id: The order's identifier.
        symbol: The instrument.
        timestamp: When the decision was made, UTC.
        approved: Whether the order may proceed.
        direction: What the order would do to risk.
        state: The portfolio's risk state when the decision was made.
        results: Every rule evaluated, in evaluation order.
        rejection: The rule that refused it, ``None`` when approved.
        reason: A sentence naming why, empty when approved.
        snapshot: The portfolio as it was, frozen.
        projection: The portfolio as it would have been, as a mapping.

    Example:
        >>> from datetime import UTC, datetime
        >>> decision = RiskDecision(
        ...     order_id="o1",
        ...     symbol="ES",
        ...     timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        ...     approved=True,
        ...     direction=OrderDirection.INCREASING,
        ... )
        >>> decision.approved
        True
        >>> decision.breached_rule
        ''
    """

    order_id: str
    symbol: str
    timestamp: datetime
    approved: bool
    direction: OrderDirection = OrderDirection.NEUTRAL
    state: RiskState = RiskState.NORMAL
    results: tuple[RuleResult, ...] = ()
    rejection: RuleResult | None = None
    reason: str = ""
    snapshot: PortfolioSnapshot | None = None
    order: dict[str, object] = field(default_factory=dict)
    projection: dict[str, object] = field(default_factory=dict)

    @property
    def breached_rule(self) -> str:
        """Return the name of the rule that refused the order, or an empty string."""
        return "" if self.rejection is None else self.rejection.rule

    @property
    def evaluated(self) -> tuple[str, ...]:
        """Return every rule that was evaluated, in order."""
        return tuple(result.rule for result in self.results)

    @property
    def unmeasurable(self) -> tuple[str, ...]:
        """Return the rules that could not be evaluated, sorted.

        Returns:
            The rules whose inputs were missing - a stop-based limit against an
            order with no stop, a limit reading a total that a missing exchange
            rate left incomplete. Reported separately from failures because a
            rule that could not run has not passed.
        """
        return tuple(sorted(result.rule for result in self.results if not result.measurable))

    def warnings(self, ratio: float) -> tuple[str, ...]:
        """Return the rules the order lands inside the warning band of.

        Args:
            ratio: The share of a limit at which a warning is reported.

        Returns:
            The rule names, sorted.
        """
        return tuple(sorted(result.rule for result in self.results if result.is_warning(ratio)))

    def to_dict(self) -> dict[str, object]:
        """Return the decision as a JSON-serialisable mapping.

        Returns:
            Everything needed to re-derive the verdict without the portfolio
            that made it, which is what makes the trail auditable rather than
            merely voluminous.
        """
        return {
            "order_id": self.order_id,
            "symbol": self.symbol,
            "timestamp": self.timestamp.isoformat(),
            "approved": self.approved,
            "direction": str(self.direction),
            "state": str(self.state),
            "reason": self.reason,
            "breached_rule": self.breached_rule,
            "order": dict(self.order),
            "projection": dict(self.projection),
            "results": [result.to_dict() for result in self.results],
            "snapshot": None if self.snapshot is None else self.snapshot.to_dict(),
        }


class RiskAuditTrail:
    """Every decision the risk engine has made, in the order it made them.

    Example:
        >>> from datetime import UTC, datetime
        >>> trail = RiskAuditTrail()
        >>> trail.record(
        ...     RiskDecision(
        ...         order_id="o1",
        ...         symbol="ES",
        ...         timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        ...         approved=False,
        ...         reason="max_gross_exposure",
        ...         rejection=RuleResult(rule="max_gross_exposure", passed=False),
        ...     )
        ... )
        >>> trail.counts()
        {'evaluated': 1, 'approved': 0, 'rejected': 1}
        >>> trail.rejection_reasons()
        {'max_gross_exposure': 1}
    """

    __slots__ = ("_counts", "_decisions", "_reasons", "_retain")

    def __init__(self, *, retain: int | None = None) -> None:
        """Create an empty trail.

        Args:
            retain: How many decisions to keep, ``None`` for all of them. A run
                over ten million bars can produce millions of decisions, each
                holding a snapshot; a study that only wants the counts says so
                here rather than running out of memory. The counts are exact
                whatever is retained - they are accumulated, not derived from
                what is still held.
        """
        self._decisions: list[RiskDecision] = []
        self._retain = retain
        self._counts: dict[str, int] = {"evaluated": 0, "approved": 0, "rejected": 0}
        self._reasons: dict[str, int] = {}

    def __len__(self) -> int:
        """Return how many decisions are retained."""
        return len(self._decisions)

    def __iter__(self) -> Iterator[RiskDecision]:
        """Iterate the retained decisions in the order they were made."""
        return iter(self._decisions)

    def record(self, decision: RiskDecision) -> None:
        """Append one decision.

        Args:
            decision: The decision, already frozen.
        """
        self._counts["evaluated"] += 1
        self._counts["approved" if decision.approved else "rejected"] += 1
        if not decision.approved:
            rule = decision.breached_rule or decision.reason or "unspecified"
            self._reasons[rule] = self._reasons.get(rule, 0) + 1
        if self._retain is not None and len(self._decisions) >= self._retain:
            self._decisions.pop(0)
        self._decisions.append(decision)

    def decisions(self) -> tuple[RiskDecision, ...]:
        """Return the retained decisions, in the order they were made."""
        return tuple(self._decisions)

    def rejections(self) -> tuple[RiskDecision, ...]:
        """Return the retained refusals, in the order they were made."""
        return tuple(decision for decision in self._decisions if not decision.approved)

    def for_order(self, order_id: str) -> tuple[RiskDecision, ...]:
        """Return every retained decision about one order.

        Args:
            order_id: The order.

        Returns:
            The decisions, in the order they were made.
        """
        return tuple(decision for decision in self._decisions if decision.order_id == order_id)

    def counts(self) -> dict[str, int]:
        """Return how many orders were evaluated, approved and refused.

        Returns:
            The exact totals over the whole run, whatever the retention limit.
        """
        return dict(self._counts)

    def rejection_reasons(self) -> dict[str, int]:
        """Return how many refusals each rule accounted for.

        Returns:
            Rule to count, sorted by rule so the mapping is deterministic.
        """
        return dict(sorted(self._reasons.items()))

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"RiskAuditTrail({self.counts()})"
