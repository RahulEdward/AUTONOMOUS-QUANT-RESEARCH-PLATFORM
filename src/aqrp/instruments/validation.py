"""Checking an adjusted series against the one that produced it.

Adjustment is arithmetic performed on every bar of a history, and arithmetic
performed on every bar of a history is exactly the kind of thing that is wrong
in a way nobody notices. A back-adjusted series with a sign error still looks
like a price chart. One with a factor applied twice still looks like a price
chart. One whose oldest bars have gone below zero looks like a price chart until
somebody takes a logarithm of it.

So the output is checked against the input that made it, in the same shape
:mod:`aqrp.resampling.validation` uses. Eight checks, each naming what it found:

``reconstruction``
    The printed prices come back exactly. The module's central claim, and the
    one a broker statement is reconciled against.
``ohlc_order``
    High is still the highest and low the lowest. An affine map preserves the
    ordering when the ratio is positive - which is why ratios are required to
    be positive - so a failure here means something other than this algebra
    touched the prices.
``positivity``
    No adjusted price is at or below zero. The known failure mode of difference
    adjustment over a long history, reported rather than prevented.
``timestamps``
    Not one instant moved. An adjustment changes what a bar is worth, never when
    it happened.
``bar_count``
    Not one bar was added or lost.
``no_double_application``
    No adjustment series appears twice in the applied list.
``factor_coverage``
    Every factor's effective instant falls inside the series' span. A factor
    outside it corrects nothing, which is usually a sign that the actions and
    the prices are for different instruments.
``volume_consistency``
    Volumes were scaled by the share-count change and nothing else.

**A finding is not a failure.** ``positivity`` on a long difference-adjusted
future is expected and is reported as a warning, because the alternative -
refusing - would force the caller into the ratio method silently. Only the
checks whose failure means the arithmetic is *wrong* are fatal.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

import numpy as np

from aqrp.instruments.adjustment import as_utc_timestamp

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from aqrp.domain.chunks import BarChunk
    from aqrp.instruments.adjustment import AdjustedSeries
    from aqrp.instruments.continuous import ContinuousSeries

__all__ = [
    "AdjustmentValidation",
    "ValidationFinding",
    "ValidationSeverity",
    "validate_adjustment",
    "validate_continuous",
]

#: How far a reconstructed price may differ from the printed one, as a fraction
#: of the printed price. Composition of a hundred factors accumulates rounding
#: in the last few bits of a float64; a millionth of a basis point is four
#: orders of magnitude tighter than any tick size and four orders looser than
#: the accumulated error, which is the gap a tolerance should sit in.
RECONSTRUCTION_TOLERANCE: Final[float] = 1e-10

#: The largest number of offending rows a finding reports individually. The
#: count is never capped; the *sample* is, for the reason
#: :mod:`aqrp.quality` gives - a corrupt input must not produce a report larger
#: than the data.
_SAMPLE_LIMIT: Final[int] = 5


class ValidationSeverity(enum.StrEnum):
    """How much a finding matters."""

    FATAL = "fatal"
    """The adjustment is wrong. Nothing downstream should use the series."""

    WARNING = "warning"
    """The adjustment is arithmetically correct and has a property the caller
    probably needs to know about - most often a difference-adjusted history that
    has gone below zero."""

    INFO = "info"
    """Worth recording, not worth acting on."""

    @property
    def blocks_use(self) -> bool:
        """Return whether a series carrying this finding should be used."""
        return self is ValidationSeverity.FATAL


@dataclass(frozen=True, slots=True)
class ValidationFinding:
    """One thing a check found.

    Attributes:
        check: Which check produced it.
        severity: How much it matters.
        message: What was found, in a sentence.
        count: How many bars or factors are affected.
        sample: Up to five offending row positions, for a caller that wants to
            look at them.

    Example:
        >>> finding = ValidationFinding(
        ...     check="positivity",
        ...     severity=ValidationSeverity.WARNING,
        ...     message="12 adjusted prices are at or below zero",
        ...     count=12,
        ...     sample=(0, 1, 2),
        ... )
        >>> finding.line()
        'WARNING positivity: 12 adjusted prices are at or below zero (12 affected, rows 0, 1, 2)'
    """

    check: str
    severity: ValidationSeverity
    message: str
    count: int = 0
    sample: tuple[int, ...] = ()

    def line(self) -> str:
        """Return the finding as one human-readable line.

        Returns:
            The line a report prints.
        """
        where = f", rows {', '.join(str(row) for row in self.sample)}" if self.sample else ""
        affected = f" ({self.count} affected{where})" if self.count else ""
        return f"{self.severity.value.upper()} {self.check}: {self.message}{affected}"

    def describe(self) -> dict[str, Any]:
        """Return the finding as a JSON-ready mapping.

        Returns:
            Every field.
        """
        return {
            "check": self.check,
            "severity": self.severity.value,
            "message": self.message,
            "count": self.count,
            "sample": list(self.sample),
        }


@dataclass(frozen=True, slots=True)
class AdjustmentValidation:
    """The result of checking an adjusted series.

    Attributes:
        findings: Everything the checks found, in the order they ran.
        checks_run: How many checks executed. Recorded so that a validation
            reporting nothing can be told apart from one that did not run - the
            two look identical in a summary and mean opposite things.
        max_reconstruction_error: The largest relative difference between a
            printed price and the price recovered from the adjusted series.

    Example:
        >>> AdjustmentValidation(findings=(), checks_run=8).is_valid
        True
    """

    findings: tuple[ValidationFinding, ...]
    checks_run: int
    max_reconstruction_error: float = 0.0

    @property
    def is_valid(self) -> bool:
        """Return whether nothing fatal was found."""
        return not any(finding.severity.blocks_use for finding in self.findings)

    @property
    def is_clean(self) -> bool:
        """Return whether nothing at all was found."""
        return not self.findings

    def of_severity(self, severity: ValidationSeverity) -> tuple[ValidationFinding, ...]:
        """Return the findings of one severity.

        Args:
            severity: The severity to select.

        Returns:
            The matching findings.
        """
        return tuple(finding for finding in self.findings if finding.severity is severity)

    def summary(self) -> str:
        """Return a one-line human rendering.

        Returns:
            The line a report prints.
        """
        verdict = "VALID" if self.is_valid else "INVALID"
        counts = ", ".join(
            f"{len(self.of_severity(severity))} {severity.value}"
            for severity in ValidationSeverity
            if self.of_severity(severity)
        )
        detail = counts or "no findings"
        return (
            f"{verdict}: {self.checks_run} check(s), {detail}; "
            f"reconstruction error {self.max_reconstruction_error:.3g}"
        )

    def lines(self) -> list[str]:
        """Return the whole validation as human-readable lines.

        Returns:
            The summary, then one line per finding.
        """
        return [self.summary(), *[f"  {finding.line()}" for finding in self.findings]]

    def describe(self) -> dict[str, Any]:
        """Return the validation as a JSON-ready mapping.

        Returns:
            The verdict, the counts and every finding.
        """
        return {
            "valid": self.is_valid,
            "clean": self.is_clean,
            "checks_run": self.checks_run,
            "max_reconstruction_error": self.max_reconstruction_error,
            "findings": [finding.describe() for finding in self.findings],
        }


def validate_adjustment(
    adjusted: AdjustedSeries,
    original: BarChunk,
    *,
    tolerance: float = RECONSTRUCTION_TOLERANCE,
) -> AdjustmentValidation:
    """Check an adjusted series against the prices that produced it.

    Args:
        adjusted: The series and the record of what was applied to it.
        original: The printed bars, before anything was applied.
        tolerance: How far a reconstructed price may differ from the printed
            one, relatively.

    Returns:
        The validation.

    Example:
        >>> import numpy as np
        >>> from datetime import UTC, datetime
        >>> from aqrp.domain.chunks import BarChunk
        >>> from aqrp.instruments.adjustment import (
        ...     AdjustedSeries,
        ...     AdjustmentFactor,
        ...     AdjustmentMethod,
        ...     AdjustmentSeries,
        ... )
        >>> stamps = np.array(["2026-01-01", "2026-12-01"], dtype="datetime64[ns]")
        >>> chunk = BarChunk.from_arrays(
        ...     stamps, [100.0, 60.0], [101.0, 61.0], [99.0, 59.0], [100.0, 60.0], [10.0, 10.0]
        ... )
        >>> series = AdjustmentSeries.of(
        ...     [
        ...         AdjustmentFactor(
        ...             datetime(2026, 6, 1, tzinfo=UTC), price_ratio=0.5, volume_ratio=2.0
        ...         )
        ...     ],
        ...     method=AdjustmentMethod.BACKWARD_RATIO,
        ... )
        >>> result = validate_adjustment(AdjustedSeries.raw(chunk).apply(series), chunk)
        >>> result.is_valid
        True
        >>> result.is_clean
        True
    """
    findings: list[ValidationFinding] = []
    chunk = adjusted.chunk

    findings.extend(_check_shape(chunk, original))
    error = 0.0
    if len(chunk) == len(original):
        recovered = adjusted.unadjusted()
        error = _relative_error(recovered.close, original.close)
        findings.extend(_check_reconstruction(recovered, original, tolerance))
        findings.extend(_check_timestamps(chunk, original))
        findings.extend(_check_volume(adjusted, original))
    findings.extend(_check_ohlc(chunk))
    findings.extend(_check_positivity(chunk))
    findings.extend(_check_double_application(adjusted))
    findings.extend(_check_coverage(adjusted, original))

    return AdjustmentValidation(
        findings=tuple(findings),
        checks_run=_CHECK_COUNT,
        max_reconstruction_error=error,
    )


def validate_continuous(series: ContinuousSeries) -> AdjustmentValidation:
    """Check a continuous futures series against its own unadjusted prices.

    Args:
        series: The stitched series.

    Returns:
        The validation, with one extra check: that the series is gapless at
        every roll, which is the property the whole stitch exists to produce.

    Example:
        >>> from aqrp.instruments.continuous import ContinuousSeries
        >>> from aqrp.instruments.rolls import RollRule
        >>> validate_continuous(ContinuousSeries.empty("ES", RollRule())).is_valid
        True
    """
    base = validate_adjustment(series.adjusted, series.unadjusted())
    findings = [*base.findings, *_check_roll_continuity(series)]
    return AdjustmentValidation(
        findings=tuple(findings),
        checks_run=base.checks_run + 1,
        max_reconstruction_error=base.max_reconstruction_error,
    )


#: How many checks :func:`validate_adjustment` runs. A constant rather than a
#: length, because several checks emit no finding when they pass and a report
#: that counted findings would say "0 checks" for a clean series.
_CHECK_COUNT: Final[int] = 8


def _relative_error(recovered: NDArray[np.float64], original: NDArray[np.float64]) -> float:
    """Return the largest relative difference between two price columns.

    Args:
        recovered: Prices recovered by inverting the adjustment.
        original: Prices as printed.

    Returns:
        The maximum of ``|a - b| / max(|b|, 1)``, which behaves for a price of
        zero as well as for one of ten thousand.
    """
    if recovered.shape[0] == 0:
        return 0.0
    scale = np.maximum(np.abs(original), 1.0)
    return float(np.max(np.abs(recovered - original) / scale))


def _check_shape(chunk: BarChunk, original: BarChunk) -> list[ValidationFinding]:
    """Check that no bar was added or lost.

    Args:
        chunk: The adjusted bars.
        original: The printed bars.

    Returns:
        A finding when the counts differ.
    """
    if len(chunk) == len(original):
        return []
    return [
        ValidationFinding(
            check="bar_count",
            severity=ValidationSeverity.FATAL,
            message=(
                f"the adjusted series holds {len(chunk)} bars and the printed one {len(original)}"
            ),
            count=abs(len(chunk) - len(original)),
        )
    ]


def _check_reconstruction(
    recovered: BarChunk, original: BarChunk, tolerance: float
) -> list[ValidationFinding]:
    """Check that inverting the adjustment recovers the printed prices.

    Args:
        recovered: The inverted bars.
        original: The printed bars.
        tolerance: The permitted relative difference.

    Returns:
        A finding when any column fails.
    """
    findings: list[ValidationFinding] = []
    for name, left, right in (
        ("open", recovered.open, original.open),
        ("high", recovered.high, original.high),
        ("low", recovered.low, original.low),
        ("close", recovered.close, original.close),
    ):
        scale = np.maximum(np.abs(right), 1.0)
        offending = np.flatnonzero(np.abs(left - right) / scale > tolerance)
        if offending.size:
            findings.append(
                ValidationFinding(
                    check="reconstruction",
                    severity=ValidationSeverity.FATAL,
                    message=f"the {name} column does not invert back to the printed prices",
                    count=int(offending.size),
                    sample=tuple(int(row) for row in offending[:_SAMPLE_LIMIT]),
                )
            )
    return findings


def _check_timestamps(chunk: BarChunk, original: BarChunk) -> list[ValidationFinding]:
    """Check that no instant moved.

    Args:
        chunk: The adjusted bars.
        original: The printed bars.

    Returns:
        A finding when any timestamp differs.
    """
    offending = np.flatnonzero(chunk.timestamps != original.timestamps)
    if not offending.size:
        return []
    return [
        ValidationFinding(
            check="timestamps",
            severity=ValidationSeverity.FATAL,
            message="adjustment moved a bar in time, which it must never do",
            count=int(offending.size),
            sample=tuple(int(row) for row in offending[:_SAMPLE_LIMIT]),
        )
    ]


def _check_ohlc(chunk: BarChunk) -> list[ValidationFinding]:
    """Check that the bar ordering survived the adjustment.

    Args:
        chunk: The adjusted bars.

    Returns:
        A finding when a high is not the highest or a low not the lowest.
    """
    if not len(chunk):
        return []
    offending = np.flatnonzero(
        (chunk.high < np.maximum(chunk.open, chunk.close))
        | (chunk.low > np.minimum(chunk.open, chunk.close))
        | (chunk.high < chunk.low)
    )
    if not offending.size:
        return []
    return [
        ValidationFinding(
            check="ohlc_order",
            severity=ValidationSeverity.FATAL,
            message="an adjusted bar's high is not its highest price, or its low not its lowest",
            count=int(offending.size),
            sample=tuple(int(row) for row in offending[:_SAMPLE_LIMIT]),
        )
    ]


def _check_positivity(chunk: BarChunk) -> list[ValidationFinding]:
    """Check that no adjusted price fell to or below zero.

    Args:
        chunk: The adjusted bars.

    Returns:
        A warning when any did. A warning rather than a failure: this is the
        documented cost of difference adjustment over a long history, and
        refusing would silently force every caller onto the ratio method.
    """
    if not len(chunk):
        return []
    offending = np.flatnonzero(chunk.low <= 0)
    if not offending.size:
        return []
    return [
        ValidationFinding(
            check="positivity",
            severity=ValidationSeverity.WARNING,
            message=(
                "difference adjustment has taken prices to or below zero; a logarithm or a "
                "percentage return over this stretch is undefined - use a ratio method for "
                "a series this long"
            ),
            count=int(offending.size),
            sample=tuple(int(row) for row in offending[:_SAMPLE_LIMIT]),
        )
    ]


def _check_double_application(adjusted: AdjustedSeries) -> list[ValidationFinding]:
    """Check that no adjustment series was applied twice.

    Args:
        adjusted: The series and its record.

    Returns:
        A finding when a digest repeats.
    """
    digests = adjusted.fingerprints()
    if len(set(digests)) == len(digests):
        return []
    return [
        ValidationFinding(
            check="no_double_application",
            severity=ValidationSeverity.FATAL,
            message="the same adjustment appears twice in the applied list",
            count=len(digests) - len(set(digests)),
        )
    ]


def _check_coverage(adjusted: AdjustedSeries, original: BarChunk) -> list[ValidationFinding]:
    """Check that every factor's effective instant falls inside the series.

    Args:
        adjusted: The series and its record.
        original: The printed bars, whose span defines "inside".

    Returns:
        An informational finding naming how many factors correct nothing.
    """
    if not len(original) or not adjusted.applied:
        return []
    first = original.timestamps[0]
    last = original.timestamps[-1]
    outside = sum(
        1
        for series in adjusted.applied
        for factor in series
        if not (first < as_utc_timestamp(factor.effective) <= last)
    )
    if not outside:
        return []
    return [
        ValidationFinding(
            check="factor_coverage",
            severity=ValidationSeverity.INFO,
            message=(
                "some adjustment factors take effect outside the series' span and therefore "
                "correct nothing; check that the actions and the prices are for the same "
                "instrument"
            ),
            count=outside,
        )
    ]


def _check_volume(adjusted: AdjustedSeries, original: BarChunk) -> list[ValidationFinding]:
    """Check that volumes were scaled by the composed volume ratio and nothing else.

    Args:
        adjusted: The series and its record.
        original: The printed bars.

    Returns:
        A finding when a volume does not match what the factors imply.
    """
    if not len(original):
        return []
    expected = original.volume.copy()
    for series in adjusted.applied:
        _, _, volume_ratio = series.coefficients(original.timestamps)
        expected = expected * volume_ratio
    scale = np.maximum(np.abs(expected), 1.0)
    offending = np.flatnonzero(
        np.abs(adjusted.chunk.volume - expected) / scale > RECONSTRUCTION_TOLERANCE
    )
    if not offending.size:
        return []
    return [
        ValidationFinding(
            check="volume_consistency",
            severity=ValidationSeverity.FATAL,
            message="an adjusted volume does not match the share-count change the factors imply",
            count=int(offending.size),
            sample=tuple(int(row) for row in offending[:_SAMPLE_LIMIT]),
        )
    ]


def _check_roll_continuity(series: ContinuousSeries) -> list[ValidationFinding]:
    """Check that a stitched series has no artificial step at a roll.

    Args:
        series: The continuous series.

    Returns:
        A finding when an adjusted roll boundary still carries the gap the
        adjustment was supposed to close.

    The test is the one the stitch is *for*: the adjusted close of the last bar
    on the outgoing contract must equal the incoming contract's close on that
    same instant, which is what the factor was built from. A failure means the
    factor and the boundary disagree - the classic symptom of a roll date
    computed against one bar and applied at another.
    """
    calendar = series.calendar
    if not calendar.events or not series.adjusted.applied:
        return []

    chunk = series.chunk
    offending: list[int] = []
    for event in calendar.events:
        boundary = int(np.searchsorted(chunk.timestamps, as_utc_timestamp(event.first_new), "left"))
        if boundary == 0 or boundary >= len(chunk):
            continue
        adjusted_old = float(chunk.close[boundary - 1])
        expected = series.adjustment().price_at(event.first_new, event.new_price)
        if abs(adjusted_old - expected) / max(abs(expected), 1.0) > RECONSTRUCTION_TOLERANCE:
            offending.append(boundary)

    if not offending:
        return []
    return [
        ValidationFinding(
            check="roll_continuity",
            severity=ValidationSeverity.FATAL,
            message="an adjusted roll boundary still carries the gap it was meant to close",
            count=len(offending),
            sample=tuple(offending[:_SAMPLE_LIMIT]),
        )
    ]
