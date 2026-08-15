"""What the portfolio permits right now, derived from what it is right now.

A limit is checked against a *projected* portfolio when an order arrives. That
is not the whole story, because a portfolio can breach a limit with no order at
all: prices move, equity falls, and a book that was at ninety per cent of its
gross exposure cap this morning is at a hundred and ten per cent this afternoon
having traded nothing. The state assessment is what notices.

**States are a deterministic function of the snapshot and the limits.** There is
no hysteresis, no timer and no memory: two portfolios with equal snapshots and
equal limits are in the same state, always. Hysteresis would be defensible and
it would also make the state depend on the path taken to reach it, which is a
property a reproducible engine should not acquire without being asked.

**A halt is caused only by a loss limit.** The daily loss and the drawdown are
the two limits whose breach says something about the account rather than about
the shape of the book, and they are the two that stop new risk outright. Every
other breach restricts - risk-increasing orders are refused, reductions and
protective exits continue - because a book that is too concentrated needs to be
*reduced*, and a state that refused the reduction would be actively harmful.

**A warning refuses nothing.** It exists so a study can measure how long a run
spent near its limits, which an equity curve does not show and which is often
the difference between a strategy that was well sized and one that was lucky.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from aqrp.portfolio.enums import RiskState
from aqrp.portfolio.exposure import safe_ratio

if TYPE_CHECKING:
    from aqrp.portfolio.config import RiskLimits
    from aqrp.portfolio.snapshot import PortfolioSnapshot

__all__ = ["StateAssessment", "assess"]


@dataclass(frozen=True, slots=True, kw_only=True)
class StateAssessment:
    """The portfolio's state and the limits that produced it.

    Attributes:
        state: What the portfolio currently permits.
        breached: The limits currently exceeded, sorted.
        warnings: The limits inside the warning band, sorted. A breached limit
            is not also listed here - it has already produced the stronger
            state.
        measurements: Every limit that was checked, mapped to
            ``(current, limit)``, in sorted key order. Present so an audit
            record can show a limit was checked and passed rather than only
            that it did not fail.

    Example:
        >>> assessment = StateAssessment(state=RiskState.HALTED, breached=("max_drawdown",))
        >>> assessment.state.blocks_increases
        True
    """

    state: RiskState = RiskState.NORMAL
    breached: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    measurements: tuple[tuple[str, float, float], ...] = ()

    def to_dict(self) -> dict[str, object]:
        """Return the assessment as a JSON-serialisable mapping."""
        return {
            "state": str(self.state),
            "breached": list(self.breached),
            "warnings": list(self.warnings),
            "measurements": {
                name: {"current": current, "limit": limit}
                for name, current, limit in self.measurements
            },
        }


def assess(snapshot: PortfolioSnapshot, limits: RiskLimits) -> StateAssessment:
    """Return the state a snapshot puts the portfolio in.

    Args:
        snapshot: The portfolio as it is.
        limits: The limits in force.

    Returns:
        The assessment. A portfolio with no limits configured is always
        :attr:`~aqrp.portfolio.enums.RiskState.NORMAL`: there is nothing to be
        past.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.portfolio.config import RiskLimits
        >>> from aqrp.portfolio.snapshot import PortfolioSnapshot
        >>> snapshot = PortfolioSnapshot(
        ...     timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        ...     index=0,
        ...     initial_capital=100_000.0,
        ...     balance=100_000.0,
        ...     equity=100_000.0,
        ... )
        >>> assess(snapshot, RiskLimits()).state
        <RiskState.NORMAL: 'normal'>
    """
    measurements: list[tuple[str, float, float]] = []
    halting: list[str] = []
    restricting: list[str] = []
    warning: list[str] = []

    for name, current, limit, halts in _measure(snapshot, limits):
        measurements.append((name, current, limit))
        if current > limit:
            (halting if halts else restricting).append(name)
        elif safe_ratio(current, limit) >= limits.warning_ratio:
            warning.append(name)

    if limits.require_complete_valuation and not snapshot.exposure.is_complete:
        restricting.append("complete_valuation")
        measurements.append(("complete_valuation", float(len(snapshot.exposure.unvaluable)), 0.0))

    breached = tuple(sorted(halting + restricting))
    if halting:
        state = RiskState.HALTED
    elif restricting:
        state = RiskState.RESTRICTED
    elif warning:
        state = RiskState.WARNING
    else:
        state = RiskState.NORMAL

    return StateAssessment(
        state=state,
        breached=breached,
        warnings=tuple(sorted(warning)),
        measurements=tuple(sorted(measurements)),
    )


def _measure(
    snapshot: PortfolioSnapshot, limits: RiskLimits
) -> tuple[tuple[str, float, float, bool], ...]:
    """Return every configured limit's current value.

    Args:
        snapshot: The portfolio as it is.
        limits: The limits in force.

    Returns:
        One ``(name, current, limit, halts)`` entry per **configured** limit, in
        a fixed order. Limits left unset produce no entry, so an audit record
        shows what a run was operating under rather than what it could have
        been.

        Every value here can drift without an order: prices move and equity
        falls, so a book inside its caps this morning can be past them this
        afternoon having traded nothing. ``max_position_quantity`` is absent for
        exactly that reason - a quantity cannot drift, so it is only ever an
        order-time rule.
    """
    exposure = snapshot.exposure
    equity = snapshot.equity
    candidates: tuple[tuple[str, float, float | None, bool], ...] = (
        (
            "max_drawdown",
            0.0 if snapshot.drawdown is None else snapshot.drawdown.fraction,
            limits.max_drawdown if snapshot.drawdown is not None else None,
            True,
        ),
        (
            "max_daily_loss",
            0.0 if snapshot.daily is None else snapshot.daily.loss_fraction,
            limits.max_daily_loss if snapshot.daily is not None else None,
            True,
        ),
        ("max_leverage", exposure.gross_leverage, limits.max_leverage, False),
        ("max_gross_exposure", exposure.gross_leverage, limits.max_gross_exposure, False),
        ("max_net_exposure", exposure.net_leverage, limits.max_net_exposure, False),
        (
            "max_instrument_exposure",
            max(
                (safe_ratio(value, equity) for value in exposure.gross_by_instrument.values()),
                default=0.0,
            ),
            limits.max_instrument_exposure,
            False,
        ),
        (
            "max_group_exposure",
            max(
                (safe_ratio(abs(value), equity) for value in exposure.by_group.values()),
                default=0.0,
            ),
            limits.max_group_exposure,
            False,
        ),
        (
            "max_position_notional",
            max(exposure.gross_by_instrument.values(), default=0.0),
            limits.max_position_notional,
            False,
        ),
        (
            "max_concentration",
            exposure.largest_instrument_fraction,
            limits.max_concentration,
            False,
        ),
        (
            "max_open_positions",
            float(snapshot.open_positions),
            None if limits.max_open_positions is None else float(limits.max_open_positions),
            False,
        ),
        (
            "max_capital_allocation",
            0.0 if snapshot.margin is None else snapshot.margin.utilisation,
            limits.max_capital_allocation if snapshot.margin is not None else None,
            False,
        ),
    )
    return tuple(
        (name, current, limit, halts)
        for name, current, limit, halts in candidates
        if limit is not None
    )
