"""Multi-instrument rules: is this panel one panel?

A dataset over several instruments is a claim that the instruments belong on one
timeline. The claim can fail in ways a single-instrument dataset cannot: a symbol
declared and never read, a symbol whose history does not overlap the others' at
all, a symbol that stops halfway through and leaves the rest of the panel
carrying the study.

**Instruments are not required to share trading hours.** They do not, and a
validator that demanded it would refuse every cross-asset panel ever built.
Module 017's alignment policy is the declaration of what to do about that, and
these rules check the *outcome* of the policy rather than second-guessing it: an
instrument absent from a third of the rows under a union alignment is exactly
what a union alignment produces, and it is reported so that a reader knows the
sample is not what the row count suggests.

**Coverage is reported per instrument, never averaged.** One number over a panel
of forty instruments hides the one that stopped printing in 2019, which is the
only thing in the panel a study needed to be told.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from aqrp.datasets.enums import AlignmentPolicy
from aqrp.validation.enums import FindingCategory, RuleScope, Severity
from aqrp.validation.rules import ValidationRule

if TYPE_CHECKING:
    from aqrp.validation.findings import ValidationFinding
    from aqrp.validation.rules import RuleContext

__all__ = [
    "InstrumentCoverageRule",
    "InstrumentOverlapRule",
    "ReferenceInstrumentRule",
    "SymbolMappingRule",
    "instrument_rules",
]


class SymbolMappingRule(ValidationRule):
    """Every declared instrument must reach the dataset."""

    rule_id = "INSTRUMENT.NO_COLUMNS"
    name = "declared instrument absent"
    description = (
        "Every symbol in the declared universe must own at least one column. A symbol "
        "declared and never read is a panel that is quietly narrower than the study "
        "recorded, and every cross-sectional figure computed over it is a figure over a "
        "different universe."
    )
    category = FindingCategory.INSTRUMENT
    severity = Severity.ERROR
    scope = RuleScope.SCHEMA

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report declared instruments owning no column.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per absent instrument.
        """
        owned = set(context.dataset.schema.instruments())
        single = not context.dataset.spec.is_multi_instrument
        return [
            self.finding(
                context,
                message="a declared instrument owns no column in the dataset",
                expected=f"the schema attributes at least one column to {symbol!r}",
                observed=None,
                instrument=symbol,
                metadata={"universe": list(context.instruments())},
            )
            for symbol in context.instruments()
            if symbol not in owned and not single
        ]


class ReferenceInstrumentRule(ValidationRule):
    """A reference alignment must name an instrument in the universe."""

    rule_id = "INSTRUMENT.REFERENCE_UNKNOWN"
    name = "reference instrument unknown"
    description = (
        "Under a reference alignment, the named instrument supplies the rows. It must be "
        "in the universe: a reference nobody holds is a timeline derived from nothing, and "
        "the sample would be an artefact rather than a choice."
    )
    category = FindingCategory.INSTRUMENT
    severity = Severity.ERROR
    scope = RuleScope.METADATA

    def applies(self, context: RuleContext) -> bool:
        """Return whether a reference alignment was declared.

        Args:
            context: The dataset and the configuration.

        Returns:
            ``True`` when the alignment policy is
            :attr:`~aqrp.datasets.enums.AlignmentPolicy.REFERENCE`.
        """
        return context.dataset.spec.alignment.policy is AlignmentPolicy.REFERENCE

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report a reference instrument outside the universe.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding when the reference is unknown or unnamed.
        """
        reference = context.dataset.spec.alignment.reference
        if reference and reference in set(context.instruments()):
            return []
        return [
            self.finding(
                context,
                message="the reference alignment names an instrument outside the universe",
                expected=f"a reference instrument in {list(context.instruments())}",
                observed=reference or None,
                instrument=reference,
            )
        ]


class InstrumentCoverageRule(ValidationRule):
    """Each instrument's own span of real bars, stated."""

    rule_id = "INSTRUMENT.COVERAGE"
    name = "instrument coverage"
    description = (
        "Each instrument's first and last real bar must span the panel. One that starts "
        "late or stops early contributes nothing to part of every cross-sectional figure, "
        "and the row count does not show it."
    )
    category = FindingCategory.INSTRUMENT
    severity = Severity.WARNING
    scope = RuleScope.INSTRUMENT

    def applies(self, context: RuleContext) -> bool:
        """Return whether the dataset holds more than one instrument.

        Args:
            context: The dataset and the configuration.

        Returns:
            ``True`` for a multi-instrument dataset. A single instrument always
            spans its own panel, so the rule would be vacuous.
        """
        return context.dataset.spec.is_multi_instrument

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report instruments whose real bars do not span the panel.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per instrument that starts late or stops early.
        """
        findings: list[ValidationFinding] = []
        last_row = context.row_stop - 1
        for symbol in context.instruments():
            span = _coverage(context, symbol)
            if span is None:
                continue
            first, final = span
            if first == context.row_start and final == last_row:
                continue
            findings.append(
                self.finding(
                    context,
                    message="an instrument's real bars do not span the whole panel",
                    expected="the instrument prints a bar on the panel's first and last rows",
                    observed=[first, final],
                    instrument=symbol,
                    column=f"{context.prefix(symbol)}present",
                    rows=(first, final),
                    start=context.instant(first),
                    end=context.instant(final),
                    metadata={
                        "panel_rows": [context.row_start, last_row],
                        "instrument_rows": [first, final],
                        "alignment": context.dataset.spec.alignment.policy.value,
                    },
                )
            )
        return findings


class InstrumentOverlapRule(ValidationRule):
    """Two instruments with no common bar cannot be studied together."""

    rule_id = "INSTRUMENT.NO_OVERLAP"
    name = "instruments do not overlap"
    description = (
        "Every pair of instruments in the panel must share at least one row on which both "
        "printed a bar. A pair with none has no joint history at all, and every "
        "correlation, spread and hedge ratio computed from the panel is computed from "
        "nothing."
    )
    category = FindingCategory.INSTRUMENT
    severity = Severity.ERROR
    scope = RuleScope.INSTRUMENT

    def applies(self, context: RuleContext) -> bool:
        """Return whether the panel holds at least two instruments.

        Args:
            context: The dataset and the configuration.

        Returns:
            ``True`` for a multi-instrument dataset.
        """
        return context.dataset.spec.is_multi_instrument

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report instrument pairs with no shared bar.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per non-overlapping pair. Pairs rather than a single
            panel-wide verdict: which two instruments do not overlap is the
            whole content of the finding.
        """
        masks = {
            symbol: mask
            for symbol in context.instruments()
            if (mask := context.present(symbol)) is not None
        }
        symbols = sorted(masks)
        findings: list[ValidationFinding] = []
        for index, first in enumerate(symbols):
            for second in symbols[index + 1 :]:
                shared = int(np.count_nonzero(masks[first] & masks[second]))
                if shared:
                    continue
                findings.append(
                    self.finding(
                        context,
                        message="two instruments never printed a bar on the same row",
                        expected="at least one row on which both instruments traded",
                        observed=0,
                        instrument=first,
                        metadata={"instruments": [first, second]},
                    )
                )
        return findings


def _coverage(context: RuleContext, symbol: str) -> tuple[int, int] | None:
    """Return the first and last dataset row on which an instrument printed a bar.

    Args:
        context: The dataset and the configuration.
        symbol: The instrument.

    Returns:
        The row indices, or ``None`` when the dataset carries no provenance for
        the instrument or the instrument never printed.
    """
    present = context.present(symbol)
    if present is None:
        return None
    rows = np.flatnonzero(present)
    if not rows.size:
        return None
    return (int(rows[0]) + context.row_start, int(rows[-1]) + context.row_start)


def instrument_rules() -> tuple[ValidationRule, ...]:
    """Return one instance of every multi-instrument rule.

    Returns:
        The rules, in declaration order.
    """
    return (
        SymbolMappingRule(),
        ReferenceInstrumentRule(),
        InstrumentCoverageRule(),
        InstrumentOverlapRule(),
    )
