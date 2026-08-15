"""The limits themselves - one object, one question, one number each.

Every rule here reads a :class:`~aqrp.portfolio.projection.Projection` and
returns a :class:`~aqrp.portfolio.decision.RuleResult` naming its unit, the
current value, the projected value and the configured limit. That shape is what
makes a refusal auditable, and it is why the rules are objects rather than
branches inside one function: a branch cannot be tested on its own, cannot state
its own unit, and cannot appear in a decision's record.

**Every rule applies to risk-increasing orders only.** A reduction cannot
breach an exposure cap, a leverage cap, a concentration cap or a loss limit -
it moves all of them in the safe direction - and a rule that refused one would
trap the position that caused the breach. This mirrors Module 013's
``increases_exposure`` guard, and it is the property that makes a halt a circuit
breaker rather than a cage. Non-increasing orders are still *evaluated* and
still appear in the decision's record, marked as passing with the reason.

**Nothing is repaired and nothing is resized.** A rule refuses or permits; it
never returns "the largest size that would have passed". Silently shrinking an
order changes the rule being tested and makes the strategy's behaviour a
function of the risk configuration, which is exactly the coupling the whole
package exists to prevent.

**A rule that cannot be evaluated says so.** A stop-based limit against an order
with no stop is *unmeasurable* - neither a pass nor a breach - and the decision
records it as such. Treating it as a pass would let an unbounded-loss order
through a limit that exists to bound losses.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from aqrp.portfolio.decision import RuleResult
from aqrp.portfolio.enums import OrderDirection, RuleSeverity

if TYPE_CHECKING:
    from aqrp.portfolio.config import RiskLimits
    from aqrp.portfolio.projection import Projection

__all__ = [
    "RULE_ORDER",
    "CompleteValuationRule",
    "MarginRule",
    "MaxCapitalAllocationRule",
    "MaxConcentrationRule",
    "MaxDailyLossRule",
    "MaxDrawdownRule",
    "MaxGrossExposureRule",
    "MaxGroupExposureRule",
    "MaxInstrumentExposureRule",
    "MaxLeverageRule",
    "MaxNetExposureRule",
    "MaxOpenPositionsRule",
    "MaxOrderRiskRule",
    "MaxPortfolioRiskRule",
    "MaxPositionNotionalRule",
    "MaxPositionQuantityRule",
    "RiskRule",
    "build_rules",
]

#: Comparison tolerance, matching Module 013's, so a projected value that equals
#: its cap exactly is not refused by a rounding error in the last bit of a float.
TOLERANCE = 1e-9

#: What a non-increasing order's results say, so a reader of an audit trail can
#: tell a rule that was satisfied from one that was never in question.
_NOT_INCREASING = "the order does not increase risk"


@runtime_checkable
class RiskRule(Protocol):
    """Answers one question about a projected portfolio."""

    @property
    def rule(self) -> str:
        """Return the rule's identifier, matching the limit it enforces."""
        ...

    @property
    def severity(self) -> RuleSeverity:
        """Return what a breach does to the portfolio's state."""
        ...

    def evaluate(self, projection: Projection) -> RuleResult:
        """Return the verdict on one projected portfolio.

        Args:
            projection: The portfolio before and after the order.

        Returns:
            The result, always - a rule that declined to answer would leave the
            decision's record silent about a limit that was in force.
        """
        ...


def _passing(rule: str, severity: RuleSeverity, unit: str, limit: float) -> RuleResult:
    """Return the result a rule gives an order that does not increase risk.

    Args:
        rule: The rule's identifier.
        severity: The rule's severity.
        unit: The rule's unit.
        limit: The configured limit, so the record still shows what was in force.

    Returns:
        A passing result carrying the reason.
    """
    return RuleResult(
        rule=rule, passed=True, severity=severity, unit=unit, limit=limit, detail=_NOT_INCREASING
    )


@dataclass(frozen=True, slots=True)
class MarginRule:
    """Refuses an order the account cannot fund.

    The only rule here that is not a policy. An order consuming more margin than
    exists is not refused by a risk committee - it is rejected by the venue, and
    a backtest in which it fills is describing a market that does not exist.
    Always applied, whatever else is configured.

    Attributes:
        buffer: Fraction of free margin to hold back, in ``[0, 1)``.

    Example:
        >>> from aqrp.portfolio.projection import Projection
        >>> projection = Projection(
        ...     direction=OrderDirection.INCREASING,
        ...     equity=10_000.0,
        ...     projected_equity=10_000.0,
        ...     free_margin=1_000.0,
        ...     order_margin=1_500.0,
        ... )
        >>> MarginRule().evaluate(projection).passed
        False
    """

    buffer: float = 0.0

    @property
    def rule(self) -> str:
        """Return the rule's identifier."""
        return "margin"

    @property
    def severity(self) -> RuleSeverity:
        """Return what a breach does to the portfolio's state."""
        return RuleSeverity.RESTRICT

    def evaluate(self, projection: Projection) -> RuleResult:
        """Refuse an order whose requirement exceeds available margin.

        Args:
            projection: The portfolio before and after the order.

        Returns:
            The result, in currency units.
        """
        if projection.direction is not OrderDirection.INCREASING:
            return _passing(self.rule, self.severity, "currency", projection.free_margin)
        available = projection.free_margin * (1.0 - self.buffer)
        return RuleResult(
            rule=self.rule,
            passed=projection.order_margin <= available + TOLERANCE,
            severity=self.severity,
            unit="currency",
            current=projection.free_margin,
            projected=projection.order_margin,
            limit=available,
            detail=f"buffer {self.buffer:.4f} of free margin held back",
        )


@dataclass(frozen=True, slots=True)
class MaxPositionQuantityRule:
    """Caps the absolute size held in one instrument."""

    limit: float

    @property
    def rule(self) -> str:
        """Return the rule's identifier."""
        return "max_position_quantity"

    @property
    def severity(self) -> RuleSeverity:
        """Return what a breach does to the portfolio's state."""
        return RuleSeverity.RESTRICT

    def evaluate(self, projection: Projection) -> RuleResult:
        """Refuse an order that would leave too large a position.

        Args:
            projection: The portfolio before and after the order.

        Returns:
            The result, in contracts or lots.
        """
        if projection.direction is not OrderDirection.INCREASING:
            return _passing(self.rule, self.severity, "quantity", self.limit)
        projected = abs(projection.projected_instrument_quantity)
        return RuleResult(
            rule=self.rule,
            passed=projected <= self.limit + TOLERANCE,
            severity=self.severity,
            unit="quantity",
            current=abs(projection.instrument_quantity),
            projected=projected,
            limit=self.limit,
        )


@dataclass(frozen=True, slots=True)
class MaxPositionNotionalRule:
    """Caps the notional held in one instrument, in the account currency."""

    limit: float

    @property
    def rule(self) -> str:
        """Return the rule's identifier."""
        return "max_position_notional"

    @property
    def severity(self) -> RuleSeverity:
        """Return what a breach does to the portfolio's state."""
        return RuleSeverity.RESTRICT

    def evaluate(self, projection: Projection) -> RuleResult:
        """Refuse an order that would leave too large a notional.

        Args:
            projection: The portfolio before and after the order.

        Returns:
            The result, in currency units.
        """
        if projection.direction is not OrderDirection.INCREASING:
            return _passing(self.rule, self.severity, "currency", self.limit)
        return RuleResult(
            rule=self.rule,
            passed=projection.projected_instrument_gross <= self.limit + TOLERANCE,
            severity=self.severity,
            unit="currency",
            current=projection.instrument_gross,
            projected=projection.projected_instrument_gross,
            limit=self.limit,
        )


@dataclass(frozen=True, slots=True)
class MaxInstrumentExposureRule:
    """Caps one instrument's exposure as a fraction of equity."""

    limit: float

    @property
    def rule(self) -> str:
        """Return the rule's identifier."""
        return "max_instrument_exposure"

    @property
    def severity(self) -> RuleSeverity:
        """Return what a breach does to the portfolio's state."""
        return RuleSeverity.RESTRICT

    def evaluate(self, projection: Projection) -> RuleResult:
        """Refuse an order that would over-expose one instrument.

        Args:
            projection: The portfolio before and after the order.

        Returns:
            The result, as a fraction of equity.
        """
        if projection.direction is not OrderDirection.INCREASING:
            return _passing(self.rule, self.severity, "fraction_of_equity", self.limit)
        return RuleResult(
            rule=self.rule,
            passed=projection.projected_instrument_fraction <= self.limit + TOLERANCE,
            severity=self.severity,
            unit="fraction_of_equity",
            current=projection.instrument_fraction,
            projected=projection.projected_instrument_fraction,
            limit=self.limit,
        )


@dataclass(frozen=True, slots=True)
class MaxGroupExposureRule:
    """Caps one declared group's exposure as a fraction of equity."""

    limit: float

    @property
    def rule(self) -> str:
        """Return the rule's identifier."""
        return "max_group_exposure"

    @property
    def severity(self) -> RuleSeverity:
        """Return what a breach does to the portfolio's state."""
        return RuleSeverity.RESTRICT

    def evaluate(self, projection: Projection) -> RuleResult:
        """Refuse an order that would over-expose one group.

        Args:
            projection: The portfolio before and after the order.

        Returns:
            The result, as a fraction of equity. An instrument whose group was
            never declared aggregates under ``unknown``, so a portfolio that
            capped its groups without classifying its instruments discovers that
            it has one very large group rather than silently having none.
        """
        if projection.direction is not OrderDirection.INCREASING:
            return _passing(self.rule, self.severity, "fraction_of_equity", self.limit)
        return RuleResult(
            rule=self.rule,
            passed=projection.projected_group_fraction <= self.limit + TOLERANCE,
            severity=self.severity,
            unit="fraction_of_equity",
            current=projection.group_fraction,
            projected=projection.projected_group_fraction,
            limit=self.limit,
            detail=f"group {projection.group}",
        )


@dataclass(frozen=True, slots=True)
class MaxGrossExposureRule:
    """Caps total absolute exposure as a fraction of equity."""

    limit: float

    @property
    def rule(self) -> str:
        """Return the rule's identifier."""
        return "max_gross_exposure"

    @property
    def severity(self) -> RuleSeverity:
        """Return what a breach does to the portfolio's state."""
        return RuleSeverity.RESTRICT

    def evaluate(self, projection: Projection) -> RuleResult:
        """Refuse an order that would over-expose the whole book.

        Args:
            projection: The portfolio before and after the order.

        Returns:
            The result, as a fraction of equity.
        """
        if projection.direction is not OrderDirection.INCREASING:
            return _passing(self.rule, self.severity, "fraction_of_equity", self.limit)
        return RuleResult(
            rule=self.rule,
            passed=projection.projected_gross_fraction <= self.limit + TOLERANCE,
            severity=self.severity,
            unit="fraction_of_equity",
            current=projection.gross_fraction,
            projected=projection.projected_gross_fraction,
            limit=self.limit,
        )


@dataclass(frozen=True, slots=True)
class MaxNetExposureRule:
    """Caps absolute net exposure as a fraction of equity."""

    limit: float

    @property
    def rule(self) -> str:
        """Return the rule's identifier."""
        return "max_net_exposure"

    @property
    def severity(self) -> RuleSeverity:
        """Return what a breach does to the portfolio's state."""
        return RuleSeverity.RESTRICT

    def evaluate(self, projection: Projection) -> RuleResult:
        """Refuse an order that would leave the book too directional.

        Args:
            projection: The portfolio before and after the order.

        Returns:
            The result, as a fraction of equity. Absolute on purpose: a book net
            short by twice its capital is as directional as one net long by
            twice, and a signed comparison would let one of them through.
        """
        if projection.direction is not OrderDirection.INCREASING:
            return _passing(self.rule, self.severity, "fraction_of_equity", self.limit)
        return RuleResult(
            rule=self.rule,
            passed=projection.projected_net_fraction <= self.limit + TOLERANCE,
            severity=self.severity,
            unit="fraction_of_equity",
            current=projection.net_fraction,
            projected=projection.projected_net_fraction,
            limit=self.limit,
        )


@dataclass(frozen=True, slots=True)
class MaxLeverageRule:
    """Caps gross notional as a multiple of equity.

    Distinct from :class:`MarginRule`: margin asks whether the account *can*
    fund the position, this asks whether it *should*. An account at thirty times
    leverage is fully funded right up to the moment it is not.
    """

    limit: float

    @property
    def rule(self) -> str:
        """Return the rule's identifier."""
        return "max_leverage"

    @property
    def severity(self) -> RuleSeverity:
        """Return what a breach does to the portfolio's state."""
        return RuleSeverity.RESTRICT

    def evaluate(self, projection: Projection) -> RuleResult:
        """Refuse an order that would breach the leverage cap.

        Args:
            projection: The portfolio before and after the order.

        Returns:
            The result, as a multiple of equity. A projected equity of zero or
            below fails rather than dividing: an insolvent account has no
            meaningful leverage, and it certainly may not take on more.
        """
        if projection.direction is not OrderDirection.INCREASING:
            return _passing(self.rule, self.severity, "multiple", self.limit)
        if projection.projected_equity <= 0:
            return RuleResult(
                rule=self.rule,
                passed=False,
                severity=self.severity,
                unit="multiple",
                current=projection.gross_fraction,
                projected=0.0,
                limit=self.limit,
                detail="equity is not positive, so leverage is undefined",
            )
        return RuleResult(
            rule=self.rule,
            passed=projection.projected_gross_fraction <= self.limit + TOLERANCE,
            severity=self.severity,
            unit="multiple",
            current=projection.gross_fraction,
            projected=projection.projected_gross_fraction,
            limit=self.limit,
        )


@dataclass(frozen=True, slots=True)
class MaxCapitalAllocationRule:
    """Caps committed margin as a fraction of equity."""

    limit: float

    @property
    def rule(self) -> str:
        """Return the rule's identifier."""
        return "max_capital_allocation"

    @property
    def severity(self) -> RuleSeverity:
        """Return what a breach does to the portfolio's state."""
        return RuleSeverity.RESTRICT

    def evaluate(self, projection: Projection) -> RuleResult:
        """Refuse an order that would commit too much of the account.

        Args:
            projection: The portfolio before and after the order.

        Returns:
            The result, as a fraction of equity.
        """
        if projection.direction is not OrderDirection.INCREASING:
            return _passing(self.rule, self.severity, "fraction_of_equity", self.limit)
        return RuleResult(
            rule=self.rule,
            passed=projection.projected_allocation <= self.limit + TOLERANCE,
            severity=self.severity,
            unit="fraction_of_equity",
            current=projection.allocation,
            projected=projection.projected_allocation,
            limit=self.limit,
        )


@dataclass(frozen=True, slots=True)
class MaxOpenPositionsRule:
    """Caps how many positions may be open at once."""

    limit: int

    @property
    def rule(self) -> str:
        """Return the rule's identifier."""
        return "max_open_positions"

    @property
    def severity(self) -> RuleSeverity:
        """Return what a breach does to the portfolio's state."""
        return RuleSeverity.RESTRICT

    def evaluate(self, projection: Projection) -> RuleResult:
        """Refuse an order that would open one position too many.

        Args:
            projection: The portfolio before and after the order.

        Returns:
            The result, as a count. Adding to an instrument already held is
            permitted under netting: it opens no new position. Under hedging it
            does open one, which is the model's defining behaviour and is
            projected as such.
        """
        if projection.direction is not OrderDirection.INCREASING:
            return _passing(self.rule, self.severity, "count", float(self.limit))
        return RuleResult(
            rule=self.rule,
            passed=projection.projected_open_positions <= self.limit,
            severity=self.severity,
            unit="count",
            current=float(projection.open_positions),
            projected=float(projection.projected_open_positions),
            limit=float(self.limit),
        )


@dataclass(frozen=True, slots=True)
class MaxConcentrationRule:
    """Caps the largest instrument's share of gross exposure.

    Formula: ``max(|exposure_i|) / sum(|exposure_i|)``, over the *projected*
    book. Taken over every instrument rather than only the one being traded,
    because an order that reduces the largest position raises the share of
    whichever becomes largest.
    """

    limit: float

    @property
    def rule(self) -> str:
        """Return the rule's identifier."""
        return "max_concentration"

    @property
    def severity(self) -> RuleSeverity:
        """Return what a breach does to the portfolio's state."""
        return RuleSeverity.RESTRICT

    def evaluate(self, projection: Projection) -> RuleResult:
        """Refuse an order that would concentrate the book too far.

        Args:
            projection: The portfolio before and after the order.

        Returns:
            The result, as a fraction of gross exposure.
        """
        if projection.direction is not OrderDirection.INCREASING:
            return _passing(self.rule, self.severity, "fraction_of_gross", self.limit)
        return RuleResult(
            rule=self.rule,
            passed=projection.projected_concentration <= self.limit + TOLERANCE,
            severity=self.severity,
            unit="fraction_of_gross",
            current=projection.concentration,
            projected=projection.projected_concentration,
            limit=self.limit,
        )


@dataclass(frozen=True, slots=True)
class MaxOrderRiskRule:
    """Caps what one order may lose if its stop is reached.

    Unmeasurable for an order with no stop. That is reported rather than passed:
    an order whose loss is unbounded has not satisfied a limit on losses, and a
    rule that let it through would make a book of unprotected positions look
    compliant.
    """

    limit: float

    @property
    def rule(self) -> str:
        """Return the rule's identifier."""
        return "max_order_risk"

    @property
    def severity(self) -> RuleSeverity:
        """Return what a breach does to the portfolio's state."""
        return RuleSeverity.RESTRICT

    def evaluate(self, projection: Projection) -> RuleResult:
        """Refuse an order risking too much of the account.

        Args:
            projection: The portfolio before and after the order.

        Returns:
            The result, as a fraction of equity, or an unmeasurable result when
            the order declared no usable stop.
        """
        if projection.direction is not OrderDirection.INCREASING:
            return _passing(self.rule, self.severity, "fraction_of_equity", self.limit)
        fraction = projection.order_risk_fraction
        if fraction is None:
            return RuleResult(
                rule=self.rule,
                passed=False,
                measurable=False,
                severity=self.severity,
                unit="fraction_of_equity",
                limit=self.limit,
                detail="the order declares no stop, so its risk cannot be measured",
            )
        return RuleResult(
            rule=self.rule,
            passed=fraction <= self.limit + TOLERANCE,
            severity=self.severity,
            unit="fraction_of_equity",
            current=0.0,
            projected=fraction,
            limit=self.limit,
        )


@dataclass(frozen=True, slots=True)
class MaxPortfolioRiskRule:
    """Caps what the whole book plus the order may lose if every stop is reached.

    Unmeasurable when any held position has no stop: the total would be a sum
    over the protected positions only, and comparing that against a limit on the
    portfolio's risk would pass a book whose unprotected half is unbounded.
    """

    limit: float

    @property
    def rule(self) -> str:
        """Return the rule's identifier."""
        return "max_portfolio_risk"

    @property
    def severity(self) -> RuleSeverity:
        """Return what a breach does to the portfolio's state."""
        return RuleSeverity.RESTRICT

    def evaluate(self, projection: Projection) -> RuleResult:
        """Refuse an order that would put too much of the account at risk.

        Args:
            projection: The portfolio before and after the order.

        Returns:
            The result, as a fraction of equity, or an unmeasurable result
            naming the positions whose risk is unbounded.
        """
        if projection.direction is not OrderDirection.INCREASING:
            return _passing(self.rule, self.severity, "fraction_of_equity", self.limit)
        if projection.unprotected or projection.order_risk is None:
            missing = list(projection.unprotected)
            if projection.order_risk is None:
                missing.append("the proposed order")
            return RuleResult(
                rule=self.rule,
                passed=False,
                measurable=False,
                severity=self.severity,
                unit="fraction_of_equity",
                current=projection.open_risk,
                limit=self.limit,
                detail=f"no stop declared for {', '.join(missing)}",
            )
        return RuleResult(
            rule=self.rule,
            passed=projection.portfolio_risk_fraction <= self.limit + TOLERANCE,
            severity=self.severity,
            unit="fraction_of_equity",
            current=projection.open_risk,
            projected=projection.portfolio_risk_fraction,
            limit=self.limit,
        )


@dataclass(frozen=True, slots=True)
class MaxDailyLossRule:
    """Halts new risk once the day's loss passes a threshold.

    A circuit breaker rather than a position limit. It does not close what is
    open - liquidating on a threshold is a strategy decision - it refuses to
    add. Reducing orders continue to pass, which is what makes it a brake rather
    than a trap.
    """

    limit: float

    @property
    def rule(self) -> str:
        """Return the rule's identifier."""
        return "max_daily_loss"

    @property
    def severity(self) -> RuleSeverity:
        """Return what a breach does to the portfolio's state."""
        return RuleSeverity.HALT

    def evaluate(self, projection: Projection) -> RuleResult:
        """Refuse new risk once the day's loss passes the threshold.

        Args:
            projection: The portfolio before and after the order.

        Returns:
            The result, as a fraction of the day's starting equity. The order's
            own effect is not projected into it: filling an order does not
            realise a loss, so the current figure *is* the projected one, and
            pretending otherwise would be assuming a price move.
        """
        if projection.direction is not OrderDirection.INCREASING:
            return _passing(self.rule, self.severity, "fraction_of_day_open", self.limit)
        return RuleResult(
            rule=self.rule,
            passed=projection.daily_loss_fraction < self.limit,
            severity=self.severity,
            unit="fraction_of_day_open",
            current=projection.daily_loss_fraction,
            projected=projection.daily_loss_fraction,
            limit=self.limit,
        )


@dataclass(frozen=True, slots=True)
class MaxDrawdownRule:
    """Halts new risk once the fall from peak equity passes a threshold."""

    limit: float

    @property
    def rule(self) -> str:
        """Return the rule's identifier."""
        return "max_drawdown"

    @property
    def severity(self) -> RuleSeverity:
        """Return what a breach does to the portfolio's state."""
        return RuleSeverity.HALT

    def evaluate(self, projection: Projection) -> RuleResult:
        """Refuse new risk past the drawdown threshold.

        Args:
            projection: The portfolio before and after the order.

        Returns:
            The result, as a fraction of the peak equity.
        """
        if projection.direction is not OrderDirection.INCREASING:
            return _passing(self.rule, self.severity, "fraction_of_peak", self.limit)
        return RuleResult(
            rule=self.rule,
            passed=projection.drawdown_fraction < self.limit,
            severity=self.severity,
            unit="fraction_of_peak",
            current=projection.drawdown_fraction,
            projected=projection.drawdown_fraction,
            limit=self.limit,
        )


@dataclass(frozen=True, slots=True)
class CompleteValuationRule:
    """Refuses new risk while any position cannot be valued.

    A limit checked against a total that is missing a position is not a limit.
    Rather than let every exposure rule pass on an understated figure, this rule
    refuses the increase once and names the instruments involved - so the
    refusal points at the missing exchange rate instead of at a limit that was
    never really tested.
    """

    @property
    def rule(self) -> str:
        """Return the rule's identifier."""
        return "complete_valuation"

    @property
    def severity(self) -> RuleSeverity:
        """Return what a breach does to the portfolio's state."""
        return RuleSeverity.RESTRICT

    def evaluate(self, projection: Projection) -> RuleResult:
        """Refuse an increase while the book is not fully valuable.

        Args:
            projection: The portfolio before and after the order.

        Returns:
            The result, as a count of unvaluable positions.
        """
        if projection.direction is not OrderDirection.INCREASING:
            return _passing(self.rule, self.severity, "count", 0.0)
        complete = projection.valuation_complete and projection.order_valuable
        detail = (
            "" if complete else "an exchange rate is missing, so the exposure totals are incomplete"
        )
        return RuleResult(
            rule=self.rule,
            passed=complete,
            severity=self.severity,
            unit="count",
            current=0.0 if projection.valuation_complete else 1.0,
            projected=0.0 if complete else 1.0,
            limit=0.0,
            detail=detail,
        )


#: Which limit builds which rule, and the order the rules are evaluated in.
#:
#: A table rather than a chain of conditionals for two reasons. It is the single
#: place the evaluation order is written, so a reader can see it without tracing
#: fifteen branches; and an architecture test walks it against
#: :class:`~aqrp.portfolio.config.RiskLimits`, so a limit added to the
#: configuration without a rule to enforce it fails the build instead of
#: silently doing nothing - which is the one failure mode of a risk
#: configuration that nobody notices, because the symptom is that everything
#: passes.
#:
#: Ordered from the loss limits that halt, through leverage and exposure, to the
#: shape-of-the-book limits - so the first refusal a decision reports is the most
#: fundamental one rather than an arbitrary one. The margin and valuation rules
#: are prepended by :func:`build_rules`: neither is optional.
RULE_ORDER: tuple[tuple[str, Any], ...] = (
    ("max_daily_loss", MaxDailyLossRule),
    ("max_drawdown", MaxDrawdownRule),
    ("max_leverage", MaxLeverageRule),
    ("max_gross_exposure", MaxGrossExposureRule),
    ("max_net_exposure", MaxNetExposureRule),
    ("max_instrument_exposure", MaxInstrumentExposureRule),
    ("max_group_exposure", MaxGroupExposureRule),
    ("max_position_quantity", MaxPositionQuantityRule),
    ("max_position_notional", MaxPositionNotionalRule),
    ("max_open_positions", MaxOpenPositionsRule),
    ("max_concentration", MaxConcentrationRule),
    ("max_capital_allocation", MaxCapitalAllocationRule),
    ("max_order_risk", MaxOrderRiskRule),
    ("max_portfolio_risk", MaxPortfolioRiskRule),
)


def build_rules(limits: RiskLimits) -> tuple[RiskRule, ...]:
    """Return the rules a configuration puts in force, in evaluation order.

    Args:
        limits: The configured limits.

    Returns:
        The rules. Ordered from the arithmetic that no policy can override
        (margin, valuation) through the loss limits that halt, to the exposure
        limits that restrict - so the first refusal a decision reports is the
        most fundamental one rather than an arbitrary one.

        A limit left unset produces no rule and appears nowhere in a decision's
        record, which is how an audit trail shows what a run was actually
        operating under rather than what it could have been.

    Example:
        >>> from aqrp.portfolio.config import RiskLimits
        >>> [rule.rule for rule in build_rules(RiskLimits())]
        ['margin', 'complete_valuation']
        >>> [rule.rule for rule in build_rules(RiskLimits(max_leverage=3.0))]
        ['margin', 'complete_valuation', 'max_leverage']
    """
    rules: list[RiskRule] = [MarginRule(limits.margin_buffer)]
    if limits.require_complete_valuation:
        rules.append(CompleteValuationRule())
    for name, construct in RULE_ORDER:
        limit = getattr(limits, name)
        if limit is not None:
            rules.append(construct(limit))
    return tuple(rules)
