"""Corporate-action and roll rules: does the price series mean one thing?

Module 010 computes adjustment factors, applies corporate actions, detects rolls
and stitches continuous contracts. This package computes none of that. Every rule
here reads what Module 010 *recorded* - the preparations the specification
declared and the reports the build stored in its research snapshot - and asks
whether the record and the series agree.

The failure this exists to catch is the quiet one. An unapplied split leaves a
price series with a fifty per cent step that looks exactly like a crash; a
correction applied twice leaves one that looks exactly like a rally; a roll with
no recorded method leaves a continuous series nobody can rebuild. None of the
three raises anything, none produces a not-a-number, and every backtest over them
returns a perfectly ordinary equity curve.

**No adjustment factor is calculated here.** A validator that recomputed one
would be a second implementation of Module 010, and the day the two disagreed
nobody would know which was right. What is checked is consistency: declared and
recorded, recorded once, recorded as usable, and - through the anomaly rule that
classifies a price discontinuity - visible where it should be.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from aqrp.validation.enums import FindingCategory, RuleScope, Severity
from aqrp.validation.rules import ValidationRule

if TYPE_CHECKING:
    from aqrp.validation.findings import ValidationFinding
    from aqrp.validation.rules import RuleContext

__all__ = [
    "AdjustmentRecordRule",
    "AdjustmentUsableRule",
    "DuplicateAdjustmentRule",
    "UnadjustedSeriesRule",
    "adjustment_rules",
]


def _records(context: RuleContext) -> tuple[dict[str, Any], ...]:
    """Return the adjustment records the build stored.

    Args:
        context: The dataset and the configuration.

    Returns:
        One mapping per preparation Module 010 ran, as the research snapshot
        holds them.
    """
    return tuple(context.dataset.snapshot.adjustments)


def _symbol_of(record: dict[str, Any]) -> str:
    """Return the instrument an adjustment record describes.

    Args:
        record: One adjustment record from the research snapshot.

    Returns:
        The symbol, upper-cased and stripped, or an empty string when the record
        does not name one.
    """
    for key in ("symbol", "instrument", "root"):
        value = record.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip().upper()
    return ""


class AdjustmentRecordRule(ValidationRule):
    """A declared preparation must have left a record."""

    rule_id = "ADJUSTMENT.MISSING_RECORD"
    name = "adjustment record missing"
    description = (
        "Every preparation the specification declared must appear in the research "
        "snapshot. A declared adjustment with no record is a series nobody can say was "
        "adjusted, and the difference between adjusted and unadjusted prices is invisible "
        "in the numbers."
    )
    category = FindingCategory.ADJUSTMENT
    severity = Severity.ERROR
    scope = RuleScope.METADATA

    def applies(self, context: RuleContext) -> bool:
        """Return whether the specification declared any preparation.

        Args:
            context: The dataset and the configuration.

        Returns:
            ``True`` when at least one preparation was declared.
        """
        return bool(context.dataset.spec.adjustment.preparations)

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report declared preparations with no recorded outcome.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per unrecorded preparation.
        """
        recorded = {_symbol_of(record) for record in _records(context)}
        return [
            self.finding(
                context,
                message="a declared adjustment left no record in the research snapshot",
                expected=f"an adjustment record for {preparation.symbol!r}",
                observed=None,
                instrument=preparation.symbol,
                metadata={
                    "adjust": preparation.adjust,
                    "forward": preparation.forward,
                    "spec_fingerprint": preparation.fingerprint(),
                },
            )
            for preparation in context.dataset.spec.adjustment.preparations
            if preparation.symbol.strip().upper() not in recorded
        ]


class DuplicateAdjustmentRule(ValidationRule):
    """One instrument must carry one adjustment record."""

    rule_id = "ADJUSTMENT.DUPLICATE_RECORD"
    name = "duplicate adjustment record"
    description = (
        "An instrument must not carry two adjustment records. Two records is the signature "
        "of a preparation applied twice, and a split applied twice produces a series with a "
        "step in the opposite direction from the one it was correcting."
    )
    category = FindingCategory.ADJUSTMENT
    severity = Severity.ERROR
    scope = RuleScope.METADATA

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report instruments with more than one adjustment record.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per duplicated instrument.
        """
        counts: dict[str, int] = {}
        for record in _records(context):
            symbol = _symbol_of(record)
            if symbol:
                counts[symbol] = counts.get(symbol, 0) + 1
        return [
            self.finding(
                context,
                message="one instrument carries more than one adjustment record",
                expected="exactly one adjustment record per instrument",
                observed=count,
                instrument=symbol,
                occurrences=count,
                metadata={"records": count},
            )
            for symbol, count in sorted(counts.items())
            if count > 1
        ]


class AdjustmentUsableRule(ValidationRule):
    """A recorded adjustment must report itself usable."""

    rule_id = "ADJUSTMENT.NOT_USABLE"
    name = "adjustment reported unusable"
    description = (
        "Module 010 reports whether a preparation produced a series it considers usable - "
        "an action it could not correct, a validation it could not satisfy. A dataset built "
        "on one it did not is a dataset whose prices have a known, uncorrected step in "
        "them."
    )
    category = FindingCategory.ADJUSTMENT
    severity = Severity.ERROR
    scope = RuleScope.METADATA

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report adjustment records that declare themselves unusable.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per unusable record.
        """
        findings: list[ValidationFinding] = []
        for record in _records(context):
            usable = record.get("usable")
            if usable is None or bool(usable):
                continue
            findings.append(
                self.finding(
                    context,
                    message="an adjustment reported that it did not produce a usable series",
                    expected="every applied adjustment reports itself usable",
                    observed=False,
                    instrument=_symbol_of(record),
                    metadata={
                        key: record[key]
                        for key in sorted(record)
                        if key in {"method", "policy", "skipped", "warnings", "actions", "rolls"}
                    },
                )
            )
        return findings


class UnadjustedSeriesRule(ValidationRule):
    """A series with a large step and no declared adjustment is worth stating."""

    rule_id = "ADJUSTMENT.POSSIBLY_UNADJUSTED"
    name = "possibly unadjusted series"
    description = (
        "An instrument whose closes step by more than the configured fraction and for "
        "which no preparation was declared is reported. A judgement rather than a verdict: "
        "the same step is produced by a crash, a devaluation and an unapplied split, and "
        "only the instrument's own action history separates them - which is Module 010's "
        "to supply and not this package's to guess."
    )
    category = FindingCategory.ADJUSTMENT
    severity = Severity.WARNING
    scope = RuleScope.VALUES

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report large steps in instruments with no declared preparation.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per such instrument.
        """
        import numpy as np  # noqa: PLC0415 - kept local so the metadata rules import nothing heavy

        fraction = context.config.thresholds.gap_fraction
        declared = {
            preparation.symbol.strip().upper()
            for preparation in context.dataset.spec.adjustment.preparations
        }
        findings: list[ValidationFinding] = []
        for symbol in context.instruments():
            if symbol.strip().upper() in declared:
                continue
            returns = context.returns(symbol)
            if returns is None:
                continue
            finite = np.isfinite(returns)
            if not finite.any():
                continue
            largest = float(np.max(np.abs(returns[finite])))
            if largest < fraction:
                continue
            row = int(np.argmax(np.where(finite, np.abs(returns), -1.0))) + context.row_start + 1
            findings.append(
                self.finding(
                    context,
                    message="an instrument steps sharply and declares no corporate-action policy",
                    expected=(
                        f"either |close-to-close return| < {fraction}, or a declared "
                        "Module 010 preparation for the instrument"
                    ),
                    observed=round(largest, 6),
                    instrument=symbol,
                    column=f"{context.prefix(symbol)}close",
                    rows=(row,),
                    start=context.instant(row),
                    end=context.instant(row),
                    confidence=0.5,
                    metadata={
                        "largest_move": largest,
                        "gap_fraction": fraction,
                        "declared_preparations": sorted(declared),
                    },
                )
            )
        return findings


def adjustment_rules() -> tuple[ValidationRule, ...]:
    """Return one instance of every corporate-action and roll rule.

    Returns:
        The rules, in declaration order.
    """
    return (
        AdjustmentRecordRule(),
        DuplicateAdjustmentRule(),
        AdjustmentUsableRule(),
        UnadjustedSeriesRule(),
    )
