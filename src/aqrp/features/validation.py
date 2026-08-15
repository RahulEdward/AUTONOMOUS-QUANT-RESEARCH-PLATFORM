"""Checking a feature frame before a model sees it.

A feature matrix is a wall of floats, and every one of the failures below
produces a wall of floats that looks exactly like a correct one:

``leakage``
    An input column reads a bar after the one it describes. The most expensive
    failure available here: a model trained on it scores extraordinarily well
    and predicts nothing.
``warmup``
    A column's non-finite prefix is longer than its declared warm-up. The
    declaration is what the pipeline trims by, so an understatement feeds a
    model rows nobody computed.
``constant``
    A column never varies. Costs a parameter in every model fitted on it and
    carries no information; usually means a window longer than the sample.
``non_finite``
    A column carries infinities, or is mostly ``nan`` after warm-up. An infinity
    is a division the kernels were supposed to catch, and it propagates through
    every transformation after it.
``duplicate``
    Two columns are identical. Two names for one measurement, which doubles its
    weight in any model that regularises.
``scale``
    A column's magnitude is wildly outside the rest. Not wrong, but it dominates
    any distance-based model and any un-regularised fit, and it is almost always
    an un-normalised level among scaled features.
``alignment``
    The frame's rows do not match the bars it was computed from.

**A finding is not a failure.** Only ``leakage``, ``non_finite`` and
``alignment`` are fatal; the rest are warnings a study can knowingly accept. The
distinction matters because a validator that refused a constant column would
refuse every study whose sample is shorter than its longest window, and the
population of such studies is not zero.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

import numpy as np

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from aqrp.features.frame import FeatureFrame

__all__ = [
    "FeatureFinding",
    "FeatureValidation",
    "FindingSeverity",
    "validate_frame",
]

#: Below this fraction of finite values after warm-up, a column is reported as
#: mostly missing. A tenth: a feature that can be computed for one bar in ten is
#: not a feature, it is an event flag, and it should say so in its name.
_MINIMUM_FINITE_SHARE: Final[float] = 0.1

#: A column whose finite range is below this is treated as constant. Absolute
#: rather than relative, because a relative test on a genuinely constant column
#: divides by zero.
_CONSTANT_RANGE: Final[float] = 1e-12

#: How many orders of magnitude a column's typical size may differ from the
#: frame's median before it is reported. Four: a return around 0.001 and a price
#: around 4000 differ by six, and any distance-based model will see only the
#: price.
_SCALE_DECADES: Final[float] = 4.0

#: The largest number of column names a single finding lists.
_SAMPLE_LIMIT: Final[int] = 5


class FindingSeverity(enum.StrEnum):
    """How much a finding matters."""

    FATAL = "fatal"
    """The frame must not be used. Leakage, infinities, misalignment."""

    WARNING = "warning"
    """The frame is usable and something about it should be seen before it is."""

    INFO = "info"
    """Worth recording, not worth acting on."""

    @property
    def blocks_use(self) -> bool:
        """Return whether a frame carrying this finding should be used."""
        return self is FindingSeverity.FATAL


@dataclass(frozen=True, slots=True)
class FeatureFinding:
    """One thing a check found.

    Attributes:
        check: Which check produced it.
        severity: How much it matters.
        message: What was found, in a sentence.
        columns: The columns concerned, capped at five.
        count: How many columns are affected in total, uncapped.

    Example:
        >>> finding = FeatureFinding(
        ...     check="constant",
        ...     severity=FindingSeverity.WARNING,
        ...     message="3 column(s) never vary",
        ...     columns=("a", "b", "c"),
        ...     count=3,
        ... )
        >>> finding.line()
        'WARNING constant: 3 column(s) never vary [a, b, c]'
    """

    check: str
    severity: FindingSeverity
    message: str
    columns: tuple[str, ...] = ()
    count: int = 0

    def line(self) -> str:
        """Return the finding as one human-readable line.

        Returns:
            The line a report prints.
        """
        where = f" [{', '.join(self.columns)}]" if self.columns else ""
        return f"{self.severity.value.upper()} {self.check}: {self.message}{where}"

    def describe(self) -> dict[str, Any]:
        """Return the finding as a JSON-ready mapping.

        Returns:
            Every field.
        """
        return {
            "check": self.check,
            "severity": self.severity.value,
            "message": self.message,
            "columns": list(self.columns),
            "count": self.count,
        }


@dataclass(frozen=True, slots=True)
class FeatureValidation:
    """The result of checking a feature frame.

    Attributes:
        findings: Everything the checks found.
        checks_run: How many checks executed.
        columns: How many columns were checked.

    Example:
        >>> FeatureValidation(findings=(), checks_run=7, columns=0).is_valid
        True
    """

    findings: tuple[FeatureFinding, ...]
    checks_run: int
    columns: int

    @property
    def is_valid(self) -> bool:
        """Return whether nothing fatal was found."""
        return not any(finding.severity.blocks_use for finding in self.findings)

    @property
    def is_clean(self) -> bool:
        """Return whether nothing at all was found."""
        return not self.findings

    def of_severity(self, severity: FindingSeverity) -> tuple[FeatureFinding, ...]:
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
            for severity in FindingSeverity
            if self.of_severity(severity)
        )
        return (
            f"{verdict}: {self.columns} column(s), {self.checks_run} check(s), "
            f"{counts or 'no findings'}"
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
            The verdict and every finding.
        """
        return {
            "valid": self.is_valid,
            "clean": self.is_clean,
            "checks_run": self.checks_run,
            "columns": self.columns,
            "findings": [finding.describe() for finding in self.findings],
        }


#: How many checks :func:`validate_frame` runs. A constant rather than a length,
#: because a clean frame produces no findings and a report counting findings
#: would say "0 checks" for the case that most needs the reassurance.
_CHECK_COUNT: Final[int] = 7


def validate_frame(
    frame: FeatureFrame,
    *,
    expected_rows: int | None = None,
    allow_labels: bool = True,
) -> FeatureValidation:
    """Check a feature frame.

    Args:
        frame: The frame.
        expected_rows: How many rows the frame should hold, or ``None`` to skip
            the alignment check.
        allow_labels: Whether forward-looking columns are permitted. ``False``
            makes any label a fatal finding, which is what a caller assembling a
            model's *input* matrix wants.

    Returns:
        The validation.

    Example:
        >>> import numpy as np
        >>> from aqrp.features.frame import FeatureFrame, FeatureMetadata
        >>> from aqrp.features.spec import FeatureKind, FeatureSpec
        >>> stamps = np.array(["2026-01-01", "2026-01-02"], dtype="datetime64[ns]")
        >>> frame = FeatureFrame.empty(stamps).with_column(
        ...     np.array([1.0, 2.0]),
        ...     FeatureMetadata.of(FeatureSpec.of("returns.simple"), kind=FeatureKind.RETURN),
        ... )
        >>> validate_frame(frame).is_valid
        True
    """
    findings: list[FeatureFinding] = []
    findings.extend(_check_alignment(frame, expected_rows))
    findings.extend(_check_leakage(frame, allow_labels=allow_labels))
    findings.extend(_check_warmup(frame))
    findings.extend(_check_finite(frame))
    findings.extend(_check_constant(frame))
    findings.extend(_check_duplicates(frame))
    findings.extend(_check_scale(frame))
    return FeatureValidation(
        findings=tuple(findings), checks_run=_CHECK_COUNT, columns=len(frame.columns)
    )


def _check_alignment(frame: FeatureFrame, expected_rows: int | None) -> list[FeatureFinding]:
    """Check the frame against the series it was computed from.

    Args:
        frame: The frame.
        expected_rows: How many rows it should hold.

    Returns:
        A finding when the counts differ.
    """
    if expected_rows is None or len(frame) == expected_rows:
        return []
    return [
        FeatureFinding(
            check="alignment",
            severity=FindingSeverity.FATAL,
            message=(
                f"the frame holds {len(frame)} rows and the series it describes has {expected_rows}"
            ),
            count=1,
        )
    ]


def _check_leakage(frame: FeatureFrame, *, allow_labels: bool) -> list[FeatureFinding]:
    """Check for forward-looking columns.

    Args:
        frame: The frame.
        allow_labels: Whether they are permitted.

    Returns:
        A fatal finding when a label is present and labels are not allowed, an
        informational one when they are.
    """
    leaking = frame.leaking()
    if not leaking:
        return []
    if allow_labels:
        return [
            FeatureFinding(
                check="leakage",
                severity=FindingSeverity.INFO,
                message=(
                    f"{len(leaking)} column(s) read future bars and are labels; "
                    f"use frame.without_labels() before fitting"
                ),
                columns=leaking[:_SAMPLE_LIMIT],
                count=len(leaking),
            )
        ]
    return [
        FeatureFinding(
            check="leakage",
            severity=FindingSeverity.FATAL,
            message="a column that reads future bars is present in a model-input frame",
            columns=leaking[:_SAMPLE_LIMIT],
            count=len(leaking),
        )
    ]


def _check_warmup(frame: FeatureFrame) -> list[FeatureFinding]:
    """Check that each column's declared warm-up covers its actual one.

    Args:
        frame: The frame.

    Returns:
        A warning naming the columns whose non-finite prefix is longer than
        declared.

    Understatement is what matters. The pipeline trims by the declared value, so
    a column that declares 20 and actually needs 33 puts thirteen rows computed
    from a partial window in front of a model, and nothing downstream can tell.
    """
    offending: list[str] = []
    for name, values in frame.columns.items():
        finite = np.flatnonzero(np.isfinite(values))
        actual = int(finite[0]) if finite.size else len(frame)
        if actual > frame.metadata[name].warmup:
            offending.append(name)
    if not offending:
        return []
    return [
        FeatureFinding(
            check="warmup",
            severity=FindingSeverity.WARNING,
            message=(
                f"{len(offending)} column(s) are not finite for longer than they declare; "
                f"trimming by the declared warm-up would leave partial values in place"
            ),
            columns=tuple(offending[:_SAMPLE_LIMIT]),
            count=len(offending),
        )
    ]


def _check_finite(frame: FeatureFrame) -> list[FeatureFinding]:
    """Check for infinities and near-empty columns.

    Args:
        frame: The frame.

    Returns:
        A fatal finding for infinities and a warning for columns that are mostly
        missing after warm-up.
    """
    findings: list[FeatureFinding] = []
    infinite = [name for name, values in frame.columns.items() if bool(np.any(np.isinf(values)))]
    if infinite:
        findings.append(
            FeatureFinding(
                check="non_finite",
                severity=FindingSeverity.FATAL,
                message=(
                    "a column carries infinities; a division escaped the kernels and will "
                    "propagate through every transformation after it"
                ),
                columns=tuple(infinite[:_SAMPLE_LIMIT]),
                count=len(infinite),
            )
        )

    sparse: list[str] = []
    for name, values in frame.columns.items():
        tail = values[frame.metadata[name].warmup :]
        if tail.size and float(np.mean(np.isfinite(tail))) < _MINIMUM_FINITE_SHARE:
            sparse.append(name)
    if sparse:
        findings.append(
            FeatureFinding(
                check="non_finite",
                severity=FindingSeverity.WARNING,
                message=(
                    f"{len(sparse)} column(s) are missing for most of the sample after "
                    f"warm-up; check the window against the series length"
                ),
                columns=tuple(sparse[:_SAMPLE_LIMIT]),
                count=len(sparse),
            )
        )
    return findings


def _check_constant(frame: FeatureFrame) -> list[FeatureFinding]:
    """Check for columns that never vary.

    Args:
        frame: The frame.

    Returns:
        A warning naming them.
    """
    offending = [name for name, values in frame.columns.items() if _is_constant(values)]
    if not offending:
        return []
    return [
        FeatureFinding(
            check="constant",
            severity=FindingSeverity.WARNING,
            message=(
                f"{len(offending)} column(s) never vary; they cost a parameter in every "
                f"model fitted on them and carry no information"
            ),
            columns=tuple(offending[:_SAMPLE_LIMIT]),
            count=len(offending),
        )
    ]


def _is_constant(values: NDArray[np.float64]) -> bool:
    """Return whether a column's finite values are all equal.

    Args:
        values: The column.

    Returns:
        ``True`` when the finite range is below the module's threshold. A column
        with no finite value at all is *not* constant - it is empty, which the
        finiteness check reports and which is a different problem.
    """
    finite = values[np.isfinite(values)]
    if finite.size == 0:
        return False
    return bool(finite.max() - finite.min() < _CONSTANT_RANGE)


def _check_duplicates(frame: FeatureFrame) -> list[FeatureFinding]:
    """Check for columns that are identical to one another.

    Args:
        frame: The frame.

    Returns:
        A warning naming one member of each duplicate pair.

    Compared by a cheap digest of the finite values rather than pairwise, so the
    cost is linear in the number of columns rather than quadratic - which
    matters at the two hundred columns a real feature set reaches.
    """
    seen: dict[tuple[int, float, float, float], str] = {}
    offending: list[str] = []
    for name, values in frame.columns.items():
        finite = values[np.isfinite(values)]
        if finite.size == 0:
            continue
        signature = (
            int(finite.size),
            round(float(finite.sum()), 9),
            round(float(np.dot(finite, finite)), 9),
            round(float(finite[0]), 9),
        )
        if signature in seen:
            offending.append(f"{name}={seen[signature]}")
        else:
            seen[signature] = name
    if not offending:
        return []
    return [
        FeatureFinding(
            check="duplicate",
            severity=FindingSeverity.WARNING,
            message=(
                f"{len(offending)} column(s) appear identical to another; one measurement "
                f"under two names is counted twice by anything that regularises"
            ),
            columns=tuple(offending[:_SAMPLE_LIMIT]),
            count=len(offending),
        )
    ]


def _check_scale(frame: FeatureFrame) -> list[FeatureFinding]:
    """Check for columns whose magnitude dominates the rest.

    Args:
        frame: The frame.

    Returns:
        A warning naming the columns more than four orders of magnitude from the
        frame's median magnitude.
    """
    magnitudes: dict[str, float] = {}
    for name, values in frame.columns.items():
        finite = np.abs(values[np.isfinite(values)])
        positive = finite[finite > 0]
        if positive.size:
            magnitudes[name] = float(np.median(positive))
    if len(magnitudes) < 2:  # noqa: PLR2004 - one column has nothing to be out of scale with
        return []

    centre = float(np.median(list(magnitudes.values())))
    if centre <= 0:
        return []
    offending = [
        name for name, size in magnitudes.items() if abs(np.log10(size / centre)) > _SCALE_DECADES
    ]
    if not offending:
        return []
    return [
        FeatureFinding(
            check="scale",
            severity=FindingSeverity.WARNING,
            message=(
                f"{len(offending)} column(s) are more than {_SCALE_DECADES:.0f} orders of "
                f"magnitude from the rest; a distance-based model will see only them"
            ),
            columns=tuple(sorted(offending)[:_SAMPLE_LIMIT]),
            count=len(offending),
        )
    ]
