"""Split rules: do these segments partition time, in order, with a gap?

A chronological split is three row ranges and two seams, and every way of getting
it wrong produces three perfectly ordinary segments. A validation segment before
its training segment is a study fitting on the future and measuring on the past,
and the number it reports looks exactly like an out-of-sample result. An overlap
of forty rows is forty observations the model was both fitted on and scored on.
A purge narrower than the label horizon is training rows whose targets were
computed from bars inside the following segment.

None of the three raises. None produces a hole. All three are visible only here.

**Time is never reshuffled.** There is no rule in this package that suggests
shuffling, stratifying or resampling a time series, and Module 017 offers no
option to. A random split of a time series is a model trained on tomorrow and
scored on yesterday, and the resulting metric is not a weaker estimate of
out-of-sample performance - it is an estimate of something else.

**Purge and embargo are checked against the horizon, not against a convention.**
The required width is a property of the labels the dataset actually holds. A
purge of five bars is generous for a one-bar label and a leak for a twenty-bar
one, and only the schema knows which this is.
"""

from __future__ import annotations

from itertools import pairwise
from typing import TYPE_CHECKING, Final

from aqrp.datasets.enums import SplitRole
from aqrp.validation.checks.support import MIN_ROWS_FOR_STEP
from aqrp.validation.enums import FindingCategory, RuleScope, Severity
from aqrp.validation.rules import ValidationRule

if TYPE_CHECKING:
    from aqrp.datasets.splits import SplitPlan
    from aqrp.validation.findings import ValidationFinding
    from aqrp.validation.rules import RuleContext

#: Share of a dataset's rows a split is expected to retain across its segments.
#: Below it, the purge and the embargo have taken more of the sample than a
#: reader looking at the dataset's row count would ever guess, which is worth
#: saying out loud rather than leaving in an arithmetic nobody does.
_MINIMUM_RETAINED_FRACTION: Final[float] = 0.5

__all__ = [
    "EmbargoRule",
    "EmptySegmentRule",
    "PurgeCoversHorizonRule",
    "SegmentOrderRule",
    "SegmentOverlapRule",
    "SplitCoverageRule",
    "split_rules",
]


class _SplitRule(ValidationRule):
    """Shared gate for the rules that read a resolved split plan."""

    category = FindingCategory.SPLIT
    severity = Severity.ERROR
    scope = RuleScope.SPLIT

    def applies(self, context: RuleContext) -> bool:
        """Return whether a resolved split exists over the whole dataset.

        Args:
            context: The dataset and the configuration.

        Returns:
            ``True`` when the dataset carries a split plan and the whole dataset
            is under validation. A split rule over a window would compare row
            indices from two different coordinate systems.
        """
        return context.is_full_range and context.dataset.split is not None

    @staticmethod
    def _plan(context: RuleContext) -> SplitPlan | None:
        """Return the dataset's resolved split plan.

        Args:
            context: The dataset and the configuration.

        Returns:
            The plan, or ``None`` when the dataset declares no split.
        """
        return context.dataset.split


class SegmentOrderRule(_SplitRule):
    """Train, then validation, then test."""

    rule_id = "SPLIT.OUT_OF_ORDER"
    name = "segments out of chronological order"
    description = (
        "Where all three roles are present, the training segment must precede the "
        "validation segment, which must precede the test segment. Any other order is a "
        "study fitted on the future and reported on the past, and the number it produces "
        "is indistinguishable from an honest out-of-sample result."
    )
    severity = Severity.FATAL

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report segments whose row ranges are not in role order.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per adjacent pair out of order.
        """
        plan = self._plan(context)
        if plan is None:
            return []
        segments = sorted(plan.segments, key=lambda segment: segment.role.order)
        findings: list[ValidationFinding] = []
        for earlier, later in pairwise(segments):
            if earlier.start_row <= later.start_row:
                continue
            findings.append(
                self.finding(
                    context,
                    message="a later segment begins before an earlier one",
                    expected=f"{earlier.role.value} starts before {later.role.value}",
                    observed=[earlier.start_row, later.start_row],
                    rows=(earlier.start_row, later.start_row),
                    metadata={
                        "earlier": earlier.describe(),
                        "later": later.describe(),
                    },
                )
            )
        return findings


class SegmentOverlapRule(_SplitRule):
    """No row may belong to two segments."""

    rule_id = "SPLIT.OVERLAP"
    name = "segments overlap"
    description = (
        "Segments must be disjoint. A row in both the training and the test segment is an "
        "observation the model was fitted on and then scored on, and it raises the "
        "reported metric by exactly as much as nobody can see."
    )
    severity = Severity.FATAL

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report overlapping segment row ranges.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per overlapping pair.
        """
        plan = self._plan(context)
        if plan is None or plan.is_disjoint:
            return []
        segments = sorted(plan.segments, key=lambda segment: segment.start_row)
        findings: list[ValidationFinding] = []
        for earlier, later in pairwise(segments):
            overlap = min(earlier.stop_row, later.stop_row) - max(
                earlier.start_row, later.start_row
            )
            if overlap <= 0:
                continue
            findings.append(
                self.finding(
                    context,
                    message="two split segments share rows",
                    expected="segments are disjoint",
                    observed=overlap,
                    occurrences=overlap,
                    rows=(max(earlier.start_row, later.start_row),),
                    metadata={
                        "roles": [earlier.role.value, later.role.value],
                        "overlapping_rows": overlap,
                    },
                )
            )
        return findings


class EmptySegmentRule(_SplitRule):
    """A segment must hold rows."""

    rule_id = "SPLIT.EMPTY_SEGMENT"
    name = "empty segment"
    description = (
        "Every declared segment must retain at least one row after its purge and embargo. "
        "An empty test segment produces a study that reports no out-of-sample result and "
        "says nothing about it."
    )

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report segments left with no rows.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per empty segment.
        """
        plan = self._plan(context)
        if plan is None:
            return []
        return [
            self.finding(
                context,
                message="a split segment retains no rows",
                expected="every declared segment retains at least one row",
                observed=0,
                metadata={
                    "role": segment.role.value,
                    "requested_rows": segment.requested_rows,
                    "purged_rows": segment.purged_rows,
                    "embargoed_rows": segment.embargoed_rows,
                },
            )
            for segment in plan
            if len(segment) <= 0
        ]


class PurgeCoversHorizonRule(_SplitRule):
    """The purge must be at least as wide as the label horizon."""

    rule_id = "LEAKAGE.INSUFFICIENT_PURGE"
    name = "purge narrower than the label horizon"
    description = (
        "The rows removed from the end of each segment must cover the furthest a label "
        "reads ahead. Otherwise the last training rows carry targets computed from bars "
        "inside the following segment: the model has seen the evaluation period, and "
        "nothing in the resulting equity curve, metric or report shows it."
    )
    category = FindingCategory.DATA_LEAKAGE
    severity = Severity.FATAL

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report a purge narrower than the dataset's label horizon.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding when the purge does not cover the horizon.
        """
        plan = self._plan(context)
        horizon = context.dataset.schema.horizon
        if plan is None or not horizon or plan.spec.purge_bars >= horizon:
            return []
        return [
            self.finding(
                context,
                message="the split's purge is narrower than the dataset's label horizon",
                expected=f"purge_bars >= {horizon}",
                observed=plan.spec.purge_bars,
                metadata={
                    "purge_bars": plan.spec.purge_bars,
                    "label_horizon": horizon,
                    "hint": f"set purge_bars to at least {horizon}",
                },
            )
        ]


class EmbargoRule(_SplitRule):
    """A labelled split should embargo the rows just after each seam."""

    rule_id = "LEAKAGE.INSUFFICIENT_EMBARGO"
    name = "embargo narrower than the label horizon"
    description = (
        "The rows removed from the start of each segment after the first should cover the "
        "label horizon. The observations immediately after a boundary overlap in time with "
        "the ones immediately before it, so a metric computed over them is not independent "
        "of the segment the model was fitted on. A warning rather than a fatal: a purge "
        "already removes the leaking side, and an embargo removes the correlated one."
    )
    category = FindingCategory.DATA_LEAKAGE
    severity = Severity.WARNING

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report an embargo narrower than the dataset's label horizon.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding when the embargo does not cover the horizon.
        """
        plan = self._plan(context)
        horizon = context.dataset.schema.horizon
        if (
            plan is None
            or not horizon
            or len(plan) < MIN_ROWS_FOR_STEP
            or plan.spec.embargo_bars >= horizon
        ):
            return []
        return [
            self.finding(
                context,
                message="the split's embargo is narrower than the dataset's label horizon",
                expected=f"embargo_bars >= {horizon}",
                observed=plan.spec.embargo_bars,
                confidence=0.9,
                metadata={
                    "embargo_bars": plan.spec.embargo_bars,
                    "label_horizon": horizon,
                    "segments": len(plan),
                },
            )
        ]


class SplitCoverageRule(_SplitRule):
    """A split should not silently discard most of the sample."""

    rule_id = "SPLIT.COVERAGE"
    name = "split retains few rows"
    description = (
        "The rows the segments retain, taken together, should be most of the dataset. A "
        "split whose purge and embargo consumed half the sample is a study reporting on a "
        "quarter of the history it recorded, and the row count in every other artefact is "
        "the full one."
    )
    severity = Severity.WARNING

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report a split retaining an unexpectedly small share of the rows.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding when the retained share falls below half.
        """
        plan = self._plan(context)
        if plan is None or not plan.rows:
            return []
        retained = plan.retained_rows / plan.rows
        if retained >= _MINIMUM_RETAINED_FRACTION:
            return []
        return [
            self.finding(
                context,
                message="the split's segments retain less than half the dataset's rows",
                expected="retained rows >= half the dataset",
                observed=round(retained, 6),
                confidence=0.9,
                metadata={
                    "retained_rows": plan.retained_rows,
                    "rows": plan.rows,
                    "purge_bars": plan.spec.purge_bars,
                    "embargo_bars": plan.spec.embargo_bars,
                    "segments": [segment.describe() for segment in plan],
                },
            )
        ]


class MissingSegmentRule(_SplitRule):
    """A declared split should carry the roles a study will ask it for."""

    rule_id = "SPLIT.ROLE_ORDER_INCOMPLETE"
    name = "split roles not contiguous in order"
    description = (
        "Where a split declares a validation segment it must also declare a training one, "
        "and where it declares a test segment it must declare both. A test segment with no "
        "training segment is a measurement of a model nothing fitted."
    )

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report a split missing a role an included later role implies.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per implied role that is absent.
        """
        plan = self._plan(context)
        if plan is None:
            return []
        present = {segment.role for segment in plan}
        required: set[SplitRole] = set()
        if SplitRole.TEST in present:
            required |= {SplitRole.TRAIN, SplitRole.VALIDATION}
        if SplitRole.VALIDATION in present:
            required |= {SplitRole.TRAIN}
        return [
            self.finding(
                context,
                message="the split declares a later role without the earlier one it implies",
                expected=f"a {role.value} segment",
                observed=None,
                metadata={
                    "declared_roles": sorted(item.value for item in present),
                    "missing_role": role.value,
                },
            )
            for role in sorted(required - present, key=lambda item: item.order)
        ]


def split_rules() -> tuple[ValidationRule, ...]:
    """Return one instance of every split and split-leakage rule.

    Returns:
        The rules, in declaration order.
    """
    return (
        SegmentOrderRule(),
        SegmentOverlapRule(),
        EmptySegmentRule(),
        PurgeCoversHorizonRule(),
        EmbargoRule(),
        SplitCoverageRule(),
        MissingSegmentRule(),
    )
