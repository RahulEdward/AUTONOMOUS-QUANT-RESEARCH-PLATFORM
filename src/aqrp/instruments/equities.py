"""Turning corporate actions into adjustment factors.

This is the arithmetic half of the equity story: :mod:`aqrp.instruments.actions`
says what happened, and this module says what it does to a price.

Five of the seven price-affecting kinds are pure ratios and need nothing but the
action itself::

    split 2-for-1        price x 0.5     volume x 2
    reverse split 1-for-10  price x 10   volume x 0.1
    bonus issue 6-for-5  price x 5/6     volume x 6/5

The other two need the price at the time, which is what makes this module take a
series rather than only a schedule::

    cash dividend D, prior close P   price x (P - D) / P
    spin-off worth V, prior close P  price x (P - V) / P
    rights issue N-for-M at S        price x TERP / P,  volume x (M + N) / M

**Why the prior close and not the ex-date's open.** The dividend detaches
between the two, so the close *before* the ex-date is the last price that still
contains it. Using the ex-date's own open would divide by a price the
distribution has already left, which understates every correction by roughly the
yield - small per event, and cumulative over eighty quarters.

**Why ratios and not subtraction, by default.** A difference-adjusted equity
history reaches zero and goes below it: eighty quarters of dividends on a stock
that was $3 in 1998 is more than $3. A ratio adjustment cannot, because it
multiplies. :attr:`AdjustmentPolicy.dividend_method` allows the subtraction for
the studies that genuinely need absolute amounts, and the validation in
:mod:`aqrp.instruments.validation` reports the negative prices rather than
letting them through quietly.

**Nothing is guessed.** An action the module cannot correct - a dividend with no
prior bar, a rights issue with no subscription price - is *skipped* and recorded
as a :class:`~aqrp.instruments.audit.SkippedAction`. A pipeline that substituted
a plausible reference price would produce a series whose error is invisible and
permanent.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final

import numpy as np

from aqrp.core.errors import ValidationError
from aqrp.instruments.actions import ActionSchedule, CorporateAction, CorporateActionType
from aqrp.instruments.adjustment import (
    AdjustedSeries,
    AdjustmentFactor,
    AdjustmentMethod,
    AdjustmentSeries,
    as_utc_timestamp,
)
from aqrp.instruments.audit import (
    AdjustmentAudit,
    AdjustmentRecord,
    AdjustmentReport,
    SkippedAction,
)

if TYPE_CHECKING:
    from collections.abc import Callable
    from datetime import datetime

    from aqrp.domain.chunks import BarChunk

__all__ = [
    "AdjustmentPolicy",
    "EquityAdjustment",
    "adjust_for_actions",
    "factors_from_actions",
]

#: The stage name every record this module writes carries.
_STAGE: Final[str] = "corporate_action"

#: Below this the correction is not worth a factor. A dividend of one hundredth
#: of a basis point is a rounding artefact in a vendor file, and carrying a
#: factor for it costs a multiplication on every bar for no change in any price.
_MINIMUM_RELATIVE_CHANGE: Final[float] = 1e-9


@dataclass(frozen=True, slots=True)
class AdjustmentPolicy:
    """Which corrections to make, and how.

    Every field is a research decision rather than a preference, which is why
    they are stated here and recorded rather than hard-coded. A price-return
    study and a total-return study disagree about dividends; a study of
    dividend capture wants them off; a study of long-horizon compounding is
    meaningless without them.

    Attributes:
        adjust_splits: Correct splits, reverse splits and bonus issues. On by
            default and essentially never turned off: a series with an
            uncorrected split has a 50% return in it that never happened.
        adjust_dividends: Correct ordinary cash dividends, producing a
            total-return series. Off gives a price-return series, which is what
            a chart shows and what an index level usually means.
        adjust_special_dividends: Correct special dividends. Kept separate
            because a special is often a material share of the price and some
            conventions treat it as a capital event rather than income.
        adjust_rights: Correct rights issues to the theoretical ex-rights price.
        adjust_spinoffs: Correct spin-offs by the value distributed.
        adjust_volume: Scale historical volumes by the share-count change, so a
            turnover series is comparable across a split.
        dividend_method: Ratio or difference arithmetic for the
            value-distribution kinds. Splits are always ratios - there is no
            sensible difference form of "twice as many shares" - so this names
            the arithmetic used for *distributions* only, and that is what the
            resulting series' recorded method means. A history containing both a
            difference-adjusted dividend and a split is genuinely mixed, and the
            label says which half it describes rather than pretending otherwise.
        minimum_relative_change: Corrections smaller than this fraction of the
            reference price are skipped as noise.

    Example:
        >>> AdjustmentPolicy().total_return
        True
        >>> AdjustmentPolicy.price_return().adjust_dividends
        False
        >>> AdjustmentPolicy.price_return().adjust_splits
        True
    """

    adjust_splits: bool = True
    adjust_dividends: bool = True
    adjust_special_dividends: bool = True
    adjust_rights: bool = True
    adjust_spinoffs: bool = True
    adjust_volume: bool = True
    dividend_method: AdjustmentMethod = AdjustmentMethod.BACKWARD_RATIO
    minimum_relative_change: float = _MINIMUM_RELATIVE_CHANGE

    def __post_init__(self) -> None:
        """Validate the policy.

        Raises:
            ValidationError: If a forward method is requested, or if the noise
                threshold is outside ``[0, 1)``. A forward-adjusted series is
                produced by re-anchoring the result, not by computing different
                factors; see
                :meth:`~aqrp.instruments.adjustment.AdjustmentSeries.forward`.
        """
        if self.dividend_method.is_forward:
            message = "build factors with a backward method and call forward() on the series"
            raise ValidationError(message, context={"method": self.dividend_method.value})
        if not 0.0 <= self.minimum_relative_change < 1.0:
            message = "the noise threshold must be a fraction below one"
            raise ValidationError(
                message, context={"minimum_relative_change": self.minimum_relative_change}
            )

    @classmethod
    def price_return(cls) -> AdjustmentPolicy:
        """Return the policy that corrects capital events only.

        Returns:
            A policy with every dividend and distribution correction off, which
            reproduces the series a chart shows.
        """
        return cls(
            adjust_dividends=False,
            adjust_special_dividends=False,
            adjust_spinoffs=False,
        )

    @classmethod
    def none(cls) -> AdjustmentPolicy:
        """Return the policy that corrects nothing.

        Returns:
            A policy that leaves the printed prices alone. Useful as the control
            arm of a comparison, and as the explicit way to say "I want the
            traded prices" rather than simply not calling the module.
        """
        return cls(
            adjust_splits=False,
            adjust_dividends=False,
            adjust_special_dividends=False,
            adjust_rights=False,
            adjust_spinoffs=False,
            adjust_volume=False,
        )

    @property
    def total_return(self) -> bool:
        """Return whether the policy produces a total-return series."""
        return self.adjust_dividends and self.adjust_special_dividends

    def wants(self, kind: CorporateActionType) -> bool:
        """Return whether the policy corrects a kind of action.

        Args:
            kind: The action kind.

        Returns:
            ``True`` when the policy asks for it.
        """
        return _POLICY_FLAGS.get(kind, _never)(self)

    def describe(self) -> dict[str, Any]:
        """Return the policy as a JSON-ready mapping.

        Returns:
            Every field that changes a price.
        """
        return {
            "adjust_splits": self.adjust_splits,
            "adjust_dividends": self.adjust_dividends,
            "adjust_special_dividends": self.adjust_special_dividends,
            "adjust_rights": self.adjust_rights,
            "adjust_spinoffs": self.adjust_spinoffs,
            "adjust_volume": self.adjust_volume,
            "dividend_method": self.dividend_method.value,
            "minimum_relative_change": self.minimum_relative_change,
            "total_return": self.total_return,
        }


def _never(_: AdjustmentPolicy) -> bool:
    """Return ``False`` for a kind no policy flag governs.

    Args:
        _: The policy, ignored.

    Returns:
        ``False``. The default for the identity and terminal kinds, which change
        no price and are handled by :mod:`aqrp.instruments.identity`.
    """
    return False


#: Which policy flag governs each price-affecting kind. A table rather than a
#: chain of `if`s so that adding a kind is one line and cannot be forgotten in
#: one of two places.
_POLICY_FLAGS: Final[dict[CorporateActionType, Callable[[AdjustmentPolicy], bool]]] = {
    CorporateActionType.STOCK_SPLIT: lambda policy: policy.adjust_splits,
    CorporateActionType.REVERSE_SPLIT: lambda policy: policy.adjust_splits,
    CorporateActionType.BONUS_ISSUE: lambda policy: policy.adjust_splits,
    CorporateActionType.CASH_DIVIDEND: lambda policy: policy.adjust_dividends,
    CorporateActionType.SPECIAL_DIVIDEND: lambda policy: policy.adjust_special_dividends,
    CorporateActionType.RIGHTS_ISSUE: lambda policy: policy.adjust_rights,
    CorporateActionType.SPINOFF: lambda policy: policy.adjust_spinoffs,
}


@dataclass(frozen=True, slots=True)
class EquityAdjustment:
    """The factors a schedule produced, with the record of how.

    Attributes:
        series: The factors, ready to apply.
        audit: One record per factor built.
        skipped: Every action that produced no factor, with the reason.
        policy: The policy that produced them.

    Example:
        >>> EquityAdjustment().is_complete
        True
    """

    series: AdjustmentSeries = field(default_factory=AdjustmentSeries)
    audit: AdjustmentAudit = field(default_factory=AdjustmentAudit)
    skipped: tuple[SkippedAction, ...] = ()
    policy: AdjustmentPolicy = field(default_factory=AdjustmentPolicy)

    @property
    def is_complete(self) -> bool:
        """Return whether every action the policy asked for was corrected."""
        return not self.skipped

    def report(self, symbol: str, bars: int) -> AdjustmentReport:
        """Render the result as a report.

        Args:
            symbol: The instrument.
            bars: How many bars the series holds.

        Returns:
            The report.
        """
        return AdjustmentReport(
            symbol=symbol,
            audit=self.audit,
            skipped=self.skipped,
            bars=bars,
            method=self.series.method.value,
        )

    def describe(self) -> dict[str, Any]:
        """Return the result as a JSON-ready mapping.

        Returns:
            The policy, the factors, the audit and the skips.
        """
        return {
            "policy": self.policy.describe(),
            "adjustment": self.series.describe(),
            "audit": self.audit.describe(),
            "skipped": [skip.describe() for skip in self.skipped],
            "complete": self.is_complete,
        }


def factors_from_actions(
    schedule: ActionSchedule,
    chunk: BarChunk,
    policy: AdjustmentPolicy | None = None,
) -> EquityAdjustment:
    """Build the adjustment factors a schedule implies for a series.

    Args:
        schedule: The corporate actions. Only the price-affecting kinds are
            read; identity and terminal kinds are
            :mod:`aqrp.instruments.identity`'s subject.
        chunk: The unadjusted bars, used to find the reference price each
            value-distribution correction is measured against.
        policy: Which corrections to make; the total-return default when
            ``None``.

    Returns:
        The factors, the audit and the skips.

    Raises:
        ValidationError: If the bars are not in time order. A reference price
            found by binary search over unsorted timestamps is an arbitrary
            price, and every dividend correction would be wrong by an arbitrary
            amount.

    Example:
        >>> import numpy as np
        >>> from datetime import date
        >>> from aqrp.domain.chunks import BarChunk
        >>> stamps = np.array(["2026-05-29", "2026-06-01"], dtype="datetime64[ns]")
        >>> chunk = BarChunk.from_arrays(
        ...     stamps, [100.0, 50.0], [100.0, 50.0], [100.0, 50.0], [100.0, 50.0], [10.0, 20.0]
        ... )
        >>> schedule = ActionSchedule.of(
        ...     [
        ...         CorporateAction(
        ...             date(2026, 6, 1), CorporateActionType.STOCK_SPLIT, "ACME", terms_new=2.0
        ...         )
        ...     ]
        ... )
        >>> result = factors_from_actions(schedule, chunk)
        >>> len(result.series)
        1
        >>> round(result.series.factors[0].price_ratio, 6)
        0.5
        >>> result.is_complete
        True
    """
    rules = AdjustmentPolicy() if policy is None else policy
    if not chunk.is_sorted:
        message = "corporate-action adjustment needs a time-ordered series"
        raise ValidationError(message, context={"bars": len(chunk)})

    factors: list[AdjustmentFactor] = []
    records: list[AdjustmentRecord] = []
    skipped: list[SkippedAction] = []

    for action in schedule.price_affecting():
        if not rules.wants(action.kind):
            continue
        outcome = _factor_for(action, chunk, rules)
        if isinstance(outcome, SkippedAction):
            skipped.append(outcome)
            continue
        factor, reference = outcome
        factors.append(factor)
        records.append(
            AdjustmentRecord.from_factor(
                factor,
                stage=_STAGE,
                bars_affected=_bars_before(chunk, factor.effective),
                detail=(("reference_price", f"{reference:.10g}"),),
            )
        )

    method = rules.dividend_method if factors else AdjustmentMethod.NONE
    return EquityAdjustment(
        series=AdjustmentSeries.of(factors, method=method),
        audit=AdjustmentAudit(records=tuple(records)),
        skipped=tuple(skipped),
        policy=rules,
    )


def adjust_for_actions(
    chunk: BarChunk,
    schedule: ActionSchedule,
    policy: AdjustmentPolicy | None = None,
) -> tuple[AdjustedSeries, EquityAdjustment]:
    """Correct a price series for every action a policy asks for.

    Args:
        chunk: The unadjusted bars.
        schedule: The corporate actions.
        policy: Which corrections to make; the total-return default when
            ``None``.

    Returns:
        The adjusted series - which can recover the printed prices exactly - and
        the record of what was done.

    Raises:
        ValidationError: If the bars are not in time order.

    Example:
        >>> import numpy as np
        >>> from datetime import date
        >>> from aqrp.domain.chunks import BarChunk
        >>> stamps = np.array(["2026-05-29", "2026-06-01"], dtype="datetime64[ns]")
        >>> chunk = BarChunk.from_arrays(
        ...     stamps, [100.0, 50.0], [100.0, 50.0], [100.0, 50.0], [100.0, 50.0], [10.0, 20.0]
        ... )
        >>> schedule = ActionSchedule.of(
        ...     [
        ...         CorporateAction(
        ...             date(2026, 6, 1), CorporateActionType.STOCK_SPLIT, "ACME", terms_new=2.0
        ...         )
        ...     ]
        ... )
        >>> adjusted, result = adjust_for_actions(chunk, schedule)
        >>> adjusted.chunk.close.tolist()
        [50.0, 50.0]
        >>> adjusted.chunk.volume.tolist()
        [20.0, 20.0]
        >>> adjusted.unadjusted().close.tolist()
        [100.0, 50.0]
        >>> result.report("ACME", len(chunk)).is_complete
        True
    """
    result = factors_from_actions(schedule, chunk, policy)
    series = AdjustedSeries.raw(chunk)
    if result.series:
        series = series.apply(result.series)
    return (series, result)


def _factor_for(
    action: CorporateAction, chunk: BarChunk, policy: AdjustmentPolicy
) -> tuple[AdjustmentFactor, float] | SkippedAction:
    """Build the factor one action implies, or explain why it cannot be built.

    Args:
        action: The action.
        chunk: The unadjusted bars.
        policy: The policy.

    Returns:
        The factor and the reference price it was computed against, or a skip.
    """
    volume_ratio = action.share_ratio if policy.adjust_volume else 1.0

    if action.kind.adjusts_volume and action.kind is not CorporateActionType.RIGHTS_ISSUE:
        return (
            AdjustmentFactor(
                effective=action.effective,
                price_ratio=1.0 / action.share_ratio,
                volume_ratio=volume_ratio,
                reason=action.description(),
                source=action.action_id,
            ),
            action.share_ratio,
        )

    reference = _reference_price(action, chunk)
    if reference is None:
        return SkippedAction(
            action_id=action.action_id,
            kind=action.kind.value,
            ex_date=action.ex_date,
            symbol=action.symbol,
            reason=(
                "no bar before the ex-date and no reference price on the record, so the "
                "correction cannot be measured against anything"
            ),
        )

    adjusted_price = _adjusted_reference(action, reference)
    if adjusted_price <= 0:
        return SkippedAction(
            action_id=action.action_id,
            kind=action.kind.value,
            ex_date=action.ex_date,
            symbol=action.symbol,
            reason=(
                f"the correction is not smaller than the reference price "
                f"({reference:.6g}), which would put the whole earlier history at or "
                f"below zero"
            ),
        )

    change = abs(reference - adjusted_price) / reference
    if change < policy.minimum_relative_change:
        return SkippedAction(
            action_id=action.action_id,
            kind=action.kind.value,
            ex_date=action.ex_date,
            symbol=action.symbol,
            reason=f"the correction is {change:.3g} of the price, below the noise threshold",
        )

    if policy.dividend_method.is_ratio:
        return (
            AdjustmentFactor(
                effective=action.effective,
                price_ratio=adjusted_price / reference,
                volume_ratio=volume_ratio,
                reason=action.description(),
                source=action.action_id,
            ),
            reference,
        )
    return (
        AdjustmentFactor(
            effective=action.effective,
            price_offset=adjusted_price - reference,
            volume_ratio=volume_ratio,
            reason=action.description(),
            source=action.action_id,
        ),
        reference,
    )


def _adjusted_reference(action: CorporateAction, reference: float) -> float:
    """Return what the reference price becomes once the action has happened.

    Args:
        action: The action.
        reference: The last price that still contained the entitlement.

    Returns:
        The theoretical price immediately after. For a distribution this is the
        reference less the value distributed; for a rights issue it is the
        theoretical ex-rights price, the share-weighted average of the market
        price and the subscription price.
    """
    if action.kind is CorporateActionType.RIGHTS_ISSUE:
        held = action.terms_old
        issued = action.terms_new - action.terms_old
        return (held * reference + issued * action.subscription_price) / (held + issued)
    return reference - action.cash_amount


def _reference_price(action: CorporateAction, chunk: BarChunk) -> float | None:
    """Return the price a value-distribution correction is measured against.

    Args:
        action: The action.
        chunk: The unadjusted bars.

    Returns:
        The action's stated reference price where it has one, otherwise the last
        close strictly before the ex-date, otherwise ``None``.

    Strictly before, because the close *before* the ex-date is the last price
    that still contains the entitlement. The ex-date's own open has already lost
    it, and dividing by that understates every correction by roughly the yield.
    """
    if action.reference_price > 0:
        return action.reference_price
    position = _bars_before(chunk, action.effective)
    if position == 0:
        return None
    price = float(chunk.close[position - 1])
    return price if np.isfinite(price) and price > 0 else None


def _bars_before(chunk: BarChunk, moment: datetime) -> int:
    """Return how many bars open strictly before an instant.

    Args:
        chunk: The bars.
        moment: The instant.

    Returns:
        The count, which is also the row index of the first bar at or after it.
    """
    return int(np.searchsorted(chunk.timestamps, as_utc_timestamp(moment), side="left"))
