"""Price rules: can these four numbers all be true of one bar?

The most mechanical rules in the package and the only ones that need no
threshold, no calendar and no judgement. A high below its own low is not
unusual, not extreme and not a market event: it is wrong, for every instrument,
in every market, under every profile. That is why these are the rules whose
severity no profile can lower.

**A hole is not a defect here.** Every mask is combined with a finiteness test,
so a row where the instrument printed no bar - ``nan`` under Module 017's
``PRESERVE`` policy - is missing-data's business rather than OHLC's. Without
that, a multi-instrument panel under a union alignment would report every absent
bar of the shorter series as an inverted one.

**Nothing is repaired.** An inverted bar is reported with its rows and its
instants and left exactly where it is. Swapping a high and a low produces a
plausible bar that no longer matches the vendor's file, and a study that later
disagreed with the vendor would have no way to discover why.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from aqrp.datasets.spec import PRICE_COLUMNS
from aqrp.validation.enums import FindingCategory, RuleScope, Severity
from aqrp.validation.findings import rows_from_mask
from aqrp.validation.rules import ValidationRule

if TYPE_CHECKING:
    from collections.abc import Callable

    from numpy.typing import NDArray

    from aqrp.validation.findings import ValidationFinding
    from aqrp.validation.rules import RuleContext

__all__ = [
    "HighBelowBodyRule",
    "HighBelowLowRule",
    "LowAboveBodyRule",
    "NegativePriceRule",
    "NonFinitePriceRule",
    "ZeroPriceRule",
    "price_rules",
]


def _finite(*arrays: NDArray[np.float64] | None) -> NDArray[np.bool_] | None:
    """Return the mask of rows where every supplied array holds a real number.

    Args:
        *arrays: The columns to intersect. A ``None`` means the dataset does not
            hold the column at all.

    Returns:
        The intersection mask, or ``None`` when any column is absent - which is a
        schema finding rather than a price one, and reporting it twice would let
        one missing column produce a page of findings.
    """
    present = [array for array in arrays if array is not None]
    if len(present) != len(arrays) or not present:
        return None
    mask = np.isfinite(present[0])
    for array in present[1:]:
        mask &= np.isfinite(array)
    return mask


class _PerInstrumentRule(ValidationRule):
    """Shared machinery for a rule that reports once per instrument.

    Every price rule has the same shape: resolve some bar columns for one
    symbol, build a boolean mask, and report the rows it selects. The shape is
    factored out here so that adding a relationship means writing the
    relationship rather than writing the reporting again.
    """

    def _report(
        self,
        context: RuleContext,
        symbol: str,
        mask: NDArray[np.bool_],
        *,
        message: str,
        expected: str,
        column: str = "",
    ) -> ValidationFinding | None:
        """Build a finding for the rows a mask selects, if it selects any.

        Args:
            context: The dataset and the configuration.
            symbol: The instrument the mask describes.
            mask: The rows that violated the condition.
            message: One sentence a person can act on.
            expected: The condition that was required.
            column: The column the finding concerns, where one dominates.

        Returns:
            The finding, or ``None`` when the mask selects nothing.
        """
        total, rows = rows_from_mask(mask, offset=context.row_start)
        if not total:
            return None
        start, end = context.span(rows)
        return self.finding(
            context,
            message=message,
            expected=expected,
            observed=total,
            instrument=symbol,
            column=f"{context.prefix(symbol)}{column}" if column else "",
            occurrences=total,
            rows=rows,
            start=start,
            end=end,
            metadata={"fraction": total / max(context.rows, 1)},
        )


class HighBelowLowRule(_PerInstrumentRule):
    """A bar's high must not be below its low."""

    rule_id = "OHLC.HIGH_BELOW_LOW"
    name = "high below low"
    description = (
        "For every bar, high >= low. The two are the extremes of the same interval, so a "
        "high below a low is not an extreme value: it is a bar that describes no interval "
        "at all, and every range, gap and volatility figure computed from it is a number "
        "with no meaning."
    )
    category = FindingCategory.OHLC
    severity = Severity.FATAL
    scope = RuleScope.VALUES

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report bars whose high is below their low.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per instrument holding such a bar.
        """
        findings: list[ValidationFinding] = []
        for symbol in context.instruments():
            high, low = context.bar(symbol, "high"), context.bar(symbol, "low")
            usable = _finite(high, low)
            if usable is None or high is None or low is None:
                continue
            finding = self._report(
                context,
                symbol,
                usable & (high < low),
                message="a bar's high is below its low",
                expected="high >= low",
                column="high",
            )
            if finding is not None:
                findings.append(finding)
        return findings


class HighBelowBodyRule(_PerInstrumentRule):
    """A bar's high must be at least its open and its close."""

    rule_id = "OHLC.HIGH_BELOW_BODY"
    name = "high below open or close"
    description = (
        "For every bar, high >= max(open, close). A high below a price the bar itself "
        "records as traded is an impossible bar, and it is the shape a mis-mapped column "
        "produces - which is why it is checked separately from high >= low."
    )
    category = FindingCategory.OHLC
    severity = Severity.FATAL
    scope = RuleScope.VALUES

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report bars whose high is below their open or close.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per instrument holding such a bar.
        """
        findings: list[ValidationFinding] = []
        for symbol in context.instruments():
            high = context.bar(symbol, "high")
            open_ = context.bar(symbol, "open")
            close = context.bar(symbol, "close")
            usable = _finite(high, open_, close)
            if usable is None or high is None or open_ is None or close is None:
                continue
            finding = self._report(
                context,
                symbol,
                usable & (high < np.maximum(open_, close)),
                message="a bar's high is below its open or its close",
                expected="high >= max(open, close)",
                column="high",
            )
            if finding is not None:
                findings.append(finding)
        return findings


class LowAboveBodyRule(_PerInstrumentRule):
    """A bar's low must be at most its open and its close."""

    rule_id = "OHLC.LOW_ABOVE_BODY"
    name = "low above open or close"
    description = (
        "For every bar, low <= min(open, close). The mirror of the high condition, and "
        "checked separately for the same reason: the two fail under different faults, and "
        "one finding covering both would say less about which."
    )
    category = FindingCategory.OHLC
    severity = Severity.FATAL
    scope = RuleScope.VALUES

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report bars whose low is above their open or close.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per instrument holding such a bar.
        """
        findings: list[ValidationFinding] = []
        for symbol in context.instruments():
            low = context.bar(symbol, "low")
            open_ = context.bar(symbol, "open")
            close = context.bar(symbol, "close")
            usable = _finite(low, open_, close)
            if usable is None or low is None or open_ is None or close is None:
                continue
            finding = self._report(
                context,
                symbol,
                usable & (low > np.minimum(open_, close)),
                message="a bar's low is above its open or its close",
                expected="low <= min(open, close)",
                column="low",
            )
            if finding is not None:
                findings.append(finding)
        return findings


class NegativePriceRule(_PerInstrumentRule):
    """A price must not be negative."""

    rule_id = "PRICE.NEGATIVE"
    name = "negative price"
    description = (
        "Every price column must hold a non-negative value. A negative price is a "
        "sentinel that was read as a number - and a log return computed across one is a "
        "not-a-number that propagates through every window containing it."
    )
    category = FindingCategory.PRICE
    severity = Severity.FATAL
    scope = RuleScope.VALUES

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report negative values in any price column.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per instrument and price column holding a negative
            value.
        """
        return _scan_price_columns(
            self,
            context,
            predicate=lambda values: values < 0.0,
            message="a price column holds a negative value",
            expected="price >= 0",
        )


class ZeroPriceRule(_PerInstrumentRule):
    """A price of exactly zero is almost always an absent value written as a number."""

    rule_id = "PRICE.ZERO"
    name = "zero price"
    description = (
        "A price column holding exactly zero is reported. Not fatal, because a few "
        "instruments genuinely settle at zero and a validator that refused them would be "
        "wrong about exactly the instruments that matter - but a zero close is usually an "
        "empty field that a parser filled in, and every return across it is infinite."
    )
    category = FindingCategory.PRICE
    severity = Severity.ERROR
    scope = RuleScope.VALUES

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report exact zeros in any price column.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per instrument and price column holding a zero.
        """
        return _scan_price_columns(
            self,
            context,
            predicate=lambda values: values == 0.0,
            message="a price column holds exactly zero",
            expected="price != 0",
            confidence=0.9,
        )


class NonFinitePriceRule(_PerInstrumentRule):
    """A price must not be an infinity."""

    rule_id = "PRICE.NON_FINITE"
    name = "infinite price"
    description = (
        "A price column must not hold an infinity. Distinct from a not-a-number, which is "
        "how this platform records an absent bar: an infinity is arithmetic that "
        "overflowed, and it survives comparisons that a not-a-number would fail."
    )
    category = FindingCategory.PRICE
    severity = Severity.FATAL
    scope = RuleScope.VALUES

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report infinities in any price column.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per instrument and price column holding an infinity.
        """
        return _scan_price_columns(
            self,
            context,
            predicate=np.isinf,
            message="a price column holds an infinite value",
            expected="every price is finite or absent",
            skip_finite_mask=True,
        )


def _scan_price_columns(
    rule: _PerInstrumentRule,
    context: RuleContext,
    *,
    predicate: Callable[[NDArray[np.float64]], NDArray[np.bool_]],
    message: str,
    expected: str,
    confidence: float = 1.0,
    skip_finite_mask: bool = False,
) -> list[ValidationFinding]:
    """Apply one element-wise predicate to every price column of every instrument.

    Args:
        rule: The rule reporting, used for its identity.
        context: The dataset and the configuration.
        predicate: A callable taking the column and returning a boolean mask.
        message: One sentence a person can act on.
        expected: The condition that was required.
        confidence: How certain the rule is.
        skip_finite_mask: Do not intersect with the finiteness mask. Set by the
            infinity rule, which is looking for exactly the values that mask
            would remove.

    Returns:
        One finding per offending instrument and column.
    """
    findings: list[ValidationFinding] = []
    for symbol in context.instruments():
        for name in context.dataset.spec.bar_columns:
            if name not in PRICE_COLUMNS:
                continue
            values = context.bar(symbol, name)
            if values is None:
                continue
            mask = predicate(values)
            if not skip_finite_mask:
                mask = mask & np.isfinite(values)
            total, rows = rows_from_mask(mask, offset=context.row_start)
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
                    column=f"{context.prefix(symbol)}{name}",
                    occurrences=total,
                    rows=rows,
                    start=start,
                    end=end,
                    confidence=confidence,
                    metadata={"bar_field": name, "fraction": total / max(context.rows, 1)},
                )
            )
    return findings


def price_rules() -> tuple[ValidationRule, ...]:
    """Return one instance of every price and OHLC rule.

    Returns:
        The rules, in declaration order.
    """
    return (
        HighBelowLowRule(),
        HighBelowBodyRule(),
        LowAboveBodyRule(),
        NegativePriceRule(),
        ZeroPriceRule(),
        NonFinitePriceRule(),
    )
