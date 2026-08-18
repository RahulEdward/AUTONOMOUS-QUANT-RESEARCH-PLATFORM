"""Anomaly rules, and the sentence they all exist under.

**An anomaly is not proof of bad data.** A twelve-sigma return is what an index
does when a war starts; a fiftyfold volume is what an expiry looks like; a
hundred identical closes is what an illiquid instrument does in August. Each of
these is also what a corrupt file looks like, and nothing in the numbers
separates the two. A validator that decided would be wrong about exactly the
sessions a study most wants to keep.

So every rule in this file reports under the ``ANOMALY`` category, at a warning,
with a confidence below 1.0 and with the threshold that produced it in the
finding's metadata. None of them is fatal, none of them refuses a dataset under
any built-in profile, and the report presents them in their own bucket so that a
reader can see them as the judgements they are.

**A price discontinuity is classified, not merely measured.** A step of thirty
per cent between two consecutive closes has four common explanations - a
declared corporate action, a contract roll, a bad tick that reverses on the next
bar, and a genuine market gap - and the rule says which of them the dataset's own
metadata supports. That is the difference between a finding a person can close in
ten seconds and one that costs an afternoon.

**Nothing here is fitted.** Every threshold is a default in
:class:`~aqrp.validation.settings.Thresholds` that a caller may change and that
the report records. None was chosen by measuring anything, and choosing one by
measuring a strategy's returns is forbidden by this package's boundary.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from aqrp.validation.checks.support import MIN_ROWS_FOR_INTERVAL, MIN_ROWS_FOR_STEP, longest_run
from aqrp.validation.enums import FindingCategory, RuleScope, Severity
from aqrp.validation.findings import rows_from_mask
from aqrp.validation.rules import ValidationRule
from aqrp.validation.settings import MINIMUM_MEANINGFUL_RETURN_STD

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from aqrp.validation.findings import ValidationFinding
    from aqrp.validation.rules import RuleContext

__all__ = [
    "ConstantPriceRunRule",
    "ExtremeRangeRule",
    "ExtremeReturnRule",
    "ExtremeVolumeRule",
    "PriceDiscontinuityRule",
    "SuspectedBadTickRule",
    "anomaly_rules",
]


class _StatisticalRule(ValidationRule):
    """Shared gate for the rules that threshold against a series' own moments."""

    category = FindingCategory.ANOMALY
    severity = Severity.WARNING
    scope = RuleScope.VALUES

    def applies(self, context: RuleContext) -> bool:
        """Return whether the window is long enough for a distribution.

        Args:
            context: The dataset and the configuration.

        Returns:
            ``True`` when the window holds at least the configured minimum. A
            standard deviation from thirty observations is not a distribution;
            below the minimum the rule is skipped rather than passed, because it
            has confirmed nothing.
        """
        return context.statistics_permitted()


def _sigma_mask(
    values: NDArray[np.float64], threshold: float
) -> tuple[NDArray[np.bool_], float, float]:
    """Return which values lie beyond a sigma threshold, with the moments used.

    Args:
        values: The series to threshold, which may hold non-finite entries.
        threshold: How many standard deviations from the mean is too many.

    Returns:
        The mask, the mean and the standard deviation. An all-``False`` mask
        when the series is effectively constant: an eight-sigma test on a
        straight line finds only floating-point noise, and reporting it would
        bury the findings that mean something.
    """
    finite = np.isfinite(values)
    if not finite.any():
        return (np.zeros(values.shape, dtype=bool), 0.0, 0.0)
    sample = values[finite]
    mean = float(np.mean(sample))
    deviation = float(np.std(sample))
    if deviation < MINIMUM_MEANINGFUL_RETURN_STD:
        return (np.zeros(values.shape, dtype=bool), mean, deviation)
    mask = np.zeros(values.shape, dtype=bool)
    mask[finite] = np.abs(sample - mean) > threshold * deviation
    return (mask, mean, deviation)


class ExtremeReturnRule(_StatisticalRule):
    """A bar-to-bar move far outside the series' own distribution."""

    rule_id = "ANOMALY.EXTREME_RETURN"
    name = "extreme return"
    description = (
        "A close-to-close return beyond the configured number of standard deviations is "
        "reported. Evidence and not a verdict: this is also the shape of every genuine "
        "market event worth studying."
    )

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report returns beyond the configured sigma threshold.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per instrument holding such a return.
        """
        threshold = context.config.thresholds.return_sigma
        findings: list[ValidationFinding] = []
        for symbol in context.instruments():
            returns = context.returns(symbol)
            if returns is None:
                continue
            mask, mean, deviation = _sigma_mask(returns, threshold)
            total, rows = rows_from_mask(mask, offset=context.row_start + 1)
            if not total:
                continue
            start, end = context.span(rows)
            findings.append(
                self.finding(
                    context,
                    message="a bar-to-bar return lies far outside the series' own distribution",
                    expected=f"|return - mean| <= {threshold} standard deviations",
                    observed=total,
                    instrument=symbol,
                    column=f"{context.prefix(symbol)}close",
                    occurrences=total,
                    rows=rows,
                    start=start,
                    end=end,
                    confidence=0.5,
                    metadata={
                        "sigma": threshold,
                        "mean_return": mean,
                        "return_std": deviation,
                    },
                )
            )
        return findings


class ExtremeRangeRule(_StatisticalRule):
    """A bar whose high-to-low span is far outside the series' own distribution."""

    rule_id = "ANOMALY.EXTREME_RANGE"
    name = "extreme bar range"
    description = (
        "A bar whose high-to-low range lies beyond the configured number of standard "
        "deviations is reported. A stale high left over from a previous bar and a genuine "
        "volatility event produce the same shape."
    )

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report bar ranges beyond the configured sigma threshold.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per instrument holding such a bar.
        """
        threshold = context.config.thresholds.range_sigma
        findings: list[ValidationFinding] = []
        for symbol in context.instruments():
            high, low = context.bar(symbol, "high"), context.bar(symbol, "low")
            if high is None or low is None:
                continue
            mask, mean, deviation = _sigma_mask(high - low, threshold)
            total, rows = rows_from_mask(mask, offset=context.row_start)
            if not total:
                continue
            start, end = context.span(rows)
            findings.append(
                self.finding(
                    context,
                    message="a bar's range lies far outside the series' own distribution",
                    expected=f"|range - mean| <= {threshold} standard deviations",
                    observed=total,
                    instrument=symbol,
                    column=f"{context.prefix(symbol)}high",
                    occurrences=total,
                    rows=rows,
                    start=start,
                    end=end,
                    confidence=0.5,
                    metadata={"sigma": threshold, "mean_range": mean, "range_std": deviation},
                )
            )
        return findings


class ExtremeVolumeRule(_StatisticalRule):
    """A volume far outside the series' own distribution."""

    rule_id = "ANOMALY.EXTREME_VOLUME"
    name = "extreme volume"
    description = (
        "A volume beyond the configured number of standard deviations is reported. An "
        "expiry, an index rebalance and a duplicated file all produce one."
    )

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report volumes beyond the configured sigma threshold.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per instrument holding such a volume.
        """
        threshold = context.config.thresholds.volume_sigma
        findings: list[ValidationFinding] = []
        for symbol in context.instruments():
            volume = context.bar(symbol, "volume")
            if volume is None:
                continue
            mask, mean, deviation = _sigma_mask(volume, threshold)
            total, rows = rows_from_mask(mask, offset=context.row_start)
            if not total:
                continue
            start, end = context.span(rows)
            findings.append(
                self.finding(
                    context,
                    message="a volume lies far outside the series' own distribution",
                    expected=f"|volume - mean| <= {threshold} standard deviations",
                    observed=total,
                    instrument=symbol,
                    column=f"{context.prefix(symbol)}volume",
                    occurrences=total,
                    rows=rows,
                    start=start,
                    end=end,
                    confidence=0.5,
                    metadata={"sigma": threshold, "mean_volume": mean, "volume_std": deviation},
                )
            )
        return findings


class ConstantPriceRunRule(ValidationRule):
    """A long run of identical closes."""

    rule_id = "ANOMALY.CONSTANT_PRICE_RUN"
    name = "constant price run"
    description = (
        "Consecutive bars printing an identical close, above a configured run length, are "
        "reported. A frozen feed and an illiquid instrument in a quiet August look the "
        "same from the numbers alone."
    )
    category = FindingCategory.ANOMALY
    severity = Severity.WARNING
    scope = RuleScope.VALUES

    def applies(self, context: RuleContext) -> bool:
        """Return whether a run threshold is configured.

        Args:
            context: The dataset and the configuration.

        Returns:
            ``True`` when the configured run length is positive.
        """
        return context.config.thresholds.constant_price_run > 0

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report runs of identical closes longer than the configured length.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per instrument holding such a run.
        """
        minimum = context.config.thresholds.constant_price_run
        findings: list[ValidationFinding] = []
        for symbol in context.instruments():
            close = context.bar(symbol, "close")
            if close is None or close.shape[0] < MIN_ROWS_FOR_STEP:
                continue
            same = np.isfinite(close[1:]) & np.isfinite(close[:-1]) & (close[1:] == close[:-1])
            longest, at_row = longest_run(same)
            if longest + 1 < minimum:
                continue
            rows = (at_row + context.row_start,)
            start, end = context.span(rows)
            findings.append(
                self.finding(
                    context,
                    message="the instrument printed an identical close for a long unbroken run",
                    expected=f"no unbroken run of {minimum} identical closes",
                    observed=longest + 1,
                    instrument=symbol,
                    column=f"{context.prefix(symbol)}close",
                    occurrences=longest + 1,
                    rows=rows,
                    start=start,
                    end=end,
                    confidence=0.6,
                    metadata={"longest_run": longest + 1, "threshold": minimum},
                )
            )
        return findings


class SuspectedBadTickRule(ValidationRule):
    """A spike that gives most of itself back on the very next bar."""

    rule_id = "ANOMALY.SUSPECTED_BAD_TICK"
    name = "suspected bad tick"
    description = (
        "A large move immediately reversed by the configured share of itself is reported. "
        "Genuine moves are not undone within one bar, so this is the one anomaly shape "
        "that leans towards being a defect - and it is still a warning, because a stop run "
        "into a thin book does exactly this."
    )
    category = FindingCategory.ANOMALY
    severity = Severity.WARNING
    scope = RuleScope.VALUES

    def applies(self, context: RuleContext) -> bool:
        """Return whether the window is long enough for a distribution.

        Args:
            context: The dataset and the configuration.

        Returns:
            ``True`` when the statistical minimum is met and the window holds at
            least three rows.
        """
        return context.statistics_permitted() and context.rows >= MIN_ROWS_FOR_INTERVAL

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report spikes that reverse on the following bar.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per instrument holding such a pair.
        """
        thresholds = context.config.thresholds
        findings: list[ValidationFinding] = []
        for symbol in context.instruments():
            returns = context.returns(symbol)
            if returns is None or returns.shape[0] < MIN_ROWS_FOR_STEP:
                continue
            spike, _, _ = _sigma_mask(returns, thresholds.return_sigma)
            reverted = np.zeros(returns.shape, dtype=bool)
            head, tail = returns[:-1], returns[1:]
            with np.errstate(invalid="ignore"):
                reverted[:-1] = (
                    np.isfinite(head)
                    & np.isfinite(tail)
                    & (head * tail < 0.0)
                    & (np.abs(tail) >= thresholds.bad_tick_reversion * np.abs(head))
                )
            total, rows = rows_from_mask(spike & reverted, offset=context.row_start + 1)
            if not total:
                continue
            start, end = context.span(rows)
            findings.append(
                self.finding(
                    context,
                    message="a large move was almost entirely reversed on the following bar",
                    expected=(
                        f"a move beyond {thresholds.return_sigma} sigma is not reversed by "
                        f"{thresholds.bad_tick_reversion:.0%} on the next bar"
                    ),
                    observed=total,
                    instrument=symbol,
                    column=f"{context.prefix(symbol)}close",
                    occurrences=total,
                    rows=rows,
                    start=start,
                    end=end,
                    confidence=0.7,
                    metadata={
                        "sigma": thresholds.return_sigma,
                        "reversion": thresholds.bad_tick_reversion,
                    },
                )
            )
        return findings


class PriceDiscontinuityRule(ValidationRule):
    """A large step between consecutive closes, with what the metadata says about it."""

    rule_id = "ANOMALY.PRICE_DISCONTINUITY"
    name = "price discontinuity"
    description = (
        "A close-to-close step above the configured absolute fraction is reported "
        "together with the explanation the dataset's own metadata supports: a declared "
        "corporate-action adjustment, a declared contract roll, or none. A large gap is "
        "not automatically an error - it is a question, and this is the rule that says "
        "what the dataset can answer it with."
    )
    category = FindingCategory.ANOMALY
    severity = Severity.WARNING
    scope = RuleScope.VALUES

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report large price steps, classified by the metadata that explains them.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per instrument holding such a step. The classification is
            in the finding's metadata under ``explanation``, never in its
            severity: a step explained by a declared adjustment is still a step,
            and a reader auditing an adjustment wants to see it.
        """
        fraction = context.config.thresholds.gap_fraction
        prepared = {
            preparation.symbol.strip().upper()
            for preparation in context.dataset.spec.adjustment.preparations
        }
        findings: list[ValidationFinding] = []
        for symbol in context.instruments():
            returns = context.returns(symbol)
            if returns is None:
                continue
            with np.errstate(invalid="ignore"):
                large = np.isfinite(returns) & (np.abs(returns) >= fraction)
            total, rows = rows_from_mask(large, offset=context.row_start + 1)
            if not total:
                continue
            start, end = context.span(rows)
            findings.append(
                self.finding(
                    context,
                    message="consecutive closes differ by a large fraction",
                    expected=f"|close-to-close return| < {fraction}",
                    observed=total,
                    instrument=symbol,
                    column=f"{context.prefix(symbol)}close",
                    occurrences=total,
                    rows=rows,
                    start=start,
                    end=end,
                    confidence=0.7,
                    metadata={
                        "gap_fraction": fraction,
                        "explanation": (
                            "declared_adjustment"
                            if symbol.strip().upper() in prepared
                            else "unexplained"
                        ),
                        "adjustment_declared": symbol.strip().upper() in prepared,
                        "largest_move": float(np.nanmax(np.abs(returns[np.isfinite(returns)]))),
                    },
                )
            )
        return findings


def anomaly_rules() -> tuple[ValidationRule, ...]:
    """Return one instance of every anomaly rule.

    Returns:
        The rules, in declaration order.
    """
    return (
        ExtremeReturnRule(),
        ExtremeRangeRule(),
        ExtremeVolumeRule(),
        ConstantPriceRunRule(),
        SuspectedBadTickRule(),
        PriceDiscontinuityRule(),
    )
