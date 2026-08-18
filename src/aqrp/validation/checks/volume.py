"""Volume rules, and the distinction the whole file is organised around.

Volume is the field where "invalid" and "unusual" are easiest to confuse and
most expensive to confuse. A negative volume is impossible: no venue prints one,
and a series holding one has a field that was parsed as the wrong thing. A
volume forty times the median is not impossible at all - it is what a
rebalancing day, an expiry, an index inclusion or a crash looks like, and a
validator that refused those would refuse exactly the sessions a study most
wants.

So the rules here are in two groups and the groups never mix.

**Impossible.** Negative, infinite, or above a limit the *caller* declared from
instrument metadata. Reported as errors, and the third one only exists when
somebody supplied the limit: this package does not invent a maximum volume,
because a maximum invented from the data is a maximum fitted to the data.

**Unusual.** A long run of zero volume, a volume many standard deviations from
the series' own mean. Reported under the ``ANOMALY`` category at a warning, with
a confidence below 1.0, because each is a judgement produced by a threshold and
the finding should say so.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from aqrp.validation.checks.support import longest_run
from aqrp.validation.enums import FindingCategory, RuleScope, Severity
from aqrp.validation.findings import rows_from_mask
from aqrp.validation.rules import ValidationRule

if TYPE_CHECKING:
    from collections.abc import Callable

    from numpy.typing import NDArray

    from aqrp.validation.findings import ValidationFinding
    from aqrp.validation.rules import RuleContext

__all__ = [
    "NegativeVolumeRule",
    "NonFiniteVolumeRule",
    "VolumeLimitRule",
    "ZeroVolumeRunRule",
    "volume_rules",
]


class NegativeVolumeRule(ValidationRule):
    """Volume must not be negative."""

    rule_id = "VOLUME.NEGATIVE"
    name = "negative volume"
    description = (
        "Volume counts something, so it cannot be below zero. A negative volume is a "
        "signed field read from an unsigned one, or a sentinel that survived parsing, and "
        "every volume-weighted figure computed over it is wrong in a direction nothing "
        "reports."
    )
    category = FindingCategory.VOLUME
    severity = Severity.FATAL
    scope = RuleScope.VALUES

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report negative volumes.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per instrument holding a negative volume.
        """
        return _scan_volume(
            self,
            context,
            predicate=lambda values: np.isfinite(values) & (values < 0.0),
            message="a volume column holds a negative value",
            expected="volume >= 0",
        )


class NonFiniteVolumeRule(ValidationRule):
    """Volume must not be an infinity."""

    rule_id = "VOLUME.NON_FINITE"
    name = "infinite volume"
    description = (
        "A volume column must not hold an infinity. As with prices, this is distinct from "
        "a not-a-number, which is how an absent bar is recorded: an infinity is arithmetic "
        "that overflowed, and it poisons every aggregate that touches it."
    )
    category = FindingCategory.VOLUME
    severity = Severity.ERROR
    scope = RuleScope.VALUES

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report infinite volumes.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per instrument holding an infinite volume.
        """
        return _scan_volume(
            self,
            context,
            predicate=np.isinf,
            message="a volume column holds an infinite value",
            expected="every volume is finite or absent",
        )


class VolumeLimitRule(ValidationRule):
    """Volume must respect a limit the caller declared, where one was declared."""

    rule_id = "VOLUME.EXCEEDS_DECLARED_LIMIT"
    name = "volume above declared limit"
    description = (
        "Where the caller supplied a maximum volume from instrument metadata, no bar may "
        "exceed it. The limit is never inferred from the data: a maximum derived from the "
        "series would be a threshold fitted to the series, and it would classify the "
        "largest genuine session as the defect."
    )
    category = FindingCategory.VOLUME
    severity = Severity.ERROR
    scope = RuleScope.VALUES

    def applies(self, context: RuleContext) -> bool:
        """Return whether a maximum volume was declared.

        Args:
            context: The dataset and the configuration.

        Returns:
            ``True`` only when the configuration carries a positive limit. With
            no declared limit the rule is skipped rather than passed, because it
            has confirmed nothing.
        """
        return context.config.thresholds.max_volume > 0.0

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report volumes above the declared limit.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per instrument exceeding it.
        """
        limit = context.config.thresholds.max_volume
        return _scan_volume(
            self,
            context,
            predicate=lambda values: np.isfinite(values) & (values > limit),
            message="a volume column holds a value above the declared instrument limit",
            expected=f"volume <= {limit}",
            metadata={"max_volume": limit},
        )


class ZeroVolumeRunRule(ValidationRule):
    """A long run of zero volume is worth a look and is not a defect."""

    rule_id = "ANOMALY.ZERO_VOLUME_RUN"
    name = "zero-volume run"
    description = (
        "Consecutive bars printing zero volume, above a configured run length, are "
        "reported as an anomaly. A stale feed and a genuinely untraded instrument produce "
        "the same shape, and only a person who knows the instrument can tell them apart - "
        "so this is evidence, at a confidence below one, and never a refusal."
    )
    category = FindingCategory.ANOMALY
    severity = Severity.WARNING
    scope = RuleScope.VALUES

    def applies(self, context: RuleContext) -> bool:
        """Return whether the run threshold permits the rule to run.

        Args:
            context: The dataset and the configuration.

        Returns:
            ``True`` when a positive run length is configured.
        """
        return context.config.thresholds.zero_volume_run > 0

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report runs of zero volume longer than the configured length.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per instrument holding such a run, naming the longest.
        """
        minimum = context.config.thresholds.zero_volume_run
        findings: list[ValidationFinding] = []
        for symbol in context.instruments():
            volume = context.bar(symbol, "volume")
            if volume is None:
                continue
            zero = np.isfinite(volume) & (volume == 0.0)
            longest, at_row = longest_run(zero)
            if longest < minimum:
                continue
            rows = (at_row + context.row_start,)
            start, end = context.span(rows)
            findings.append(
                self.finding(
                    context,
                    message="the instrument printed zero volume for a long unbroken run",
                    expected=f"no unbroken zero-volume run of {minimum} bars or more",
                    observed=longest,
                    instrument=symbol,
                    column=f"{context.prefix(symbol)}volume",
                    occurrences=longest,
                    rows=rows,
                    start=start,
                    end=end,
                    confidence=0.6,
                    metadata={"longest_run": longest, "threshold": minimum},
                )
            )
        return findings


def _scan_volume(
    rule: ValidationRule,
    context: RuleContext,
    *,
    predicate: Callable[[NDArray[np.float64]], NDArray[np.bool_]],
    message: str,
    expected: str,
    metadata: dict[str, object] | None = None,
) -> list[ValidationFinding]:
    """Apply one element-wise predicate to every instrument's volume column.

    Args:
        rule: The rule reporting, used for its identity.
        context: The dataset and the configuration.
        predicate: A callable taking the column and returning a boolean mask.
        message: One sentence a person can act on.
        expected: The condition that was required.
        metadata: Extra machine-readable detail for every finding produced.

    Returns:
        One finding per offending instrument.
    """
    findings: list[ValidationFinding] = []
    for symbol in context.instruments():
        volume = context.bar(symbol, "volume")
        if volume is None:
            continue
        total, rows = rows_from_mask(predicate(volume), offset=context.row_start)
        if not total:
            continue
        start, end = context.span(rows)
        findings.append(
            rule.finding(
                context,
                message=message,
                expected=expected,
                observed=total,
                instrument=symbol,
                column=f"{context.prefix(symbol)}volume",
                occurrences=total,
                rows=rows,
                start=start,
                end=end,
                metadata={**(metadata or {}), "fraction": total / max(context.rows, 1)},
            )
        )
    return findings


def volume_rules() -> tuple[ValidationRule, ...]:
    """Return one instance of every volume rule.

    Returns:
        The rules, in declaration order.
    """
    return (
        NegativeVolumeRule(),
        NonFiniteVolumeRule(),
        VolumeLimitRule(),
        ZeroVolumeRunRule(),
    )
