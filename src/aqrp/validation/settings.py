"""The numbers a validation run judges against, and where they came from.

Every threshold in this package lives here, and none of them is a constant in a
rule. That is a deliberate constraint rather than a style preference: a four-
sigma return is extraordinary in a bond future and unremarkable in a crypto
pair, so a rule that hard-coded four would be right for one market and
confidently wrong for the other - and nothing in its finding would say which.

**Thresholds are configuration and travel with the report.** A
:class:`Thresholds` value fingerprints, reaches the validation configuration's
identity, and is rendered in the report. A reader can therefore disagree with a
finding by pointing at the threshold that produced it, which is the only way a
statistical finding can be argued with.

**None of them is tuned.** The defaults are chosen to be *quiet* rather than
*accurate*: an eight-sigma move, a fiftyfold volume, twenty identical closes.
They exist to surface the handful of positions a person should look at, not to
classify a market. Fitting them to anything - a strategy's returns, a backtest's
profit, a labelled corpus of "bad data" - would make the validator part of the
search it exists to keep honest, and is forbidden by this module's boundary.

**The missing-data expectation is separate from the thresholds.** Whether a hole
is expected, suspicious or invalid is a question about the market and the
declared policy, not about a distribution, and mixing the two would put a sigma
next to a weekend.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from aqrp.core.errors import ValidationError
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Iterable

__all__ = [
    "MINIMUM_MEANINGFUL_RETURN_STD",
    "MissingDataExpectation",
    "Thresholds",
]

#: Smallest log-return standard deviation the statistical rules will threshold
#: against, shared with Module 007's rule settings for the same reason it exists
#: there: below a hundredth of a basis point a series is a straight line, and an
#: eight-sigma test on one finds floating-point noise. Not configuration - it is
#: a property of double precision rather than a judgement about a market.
MINIMUM_MEANINGFUL_RETURN_STD: Final[float] = 1e-7

#: Below this many rows the distribution-based rules do not run. A standard
#: deviation from thirty observations is not a distribution, and thresholding
#: against one produces confident nonsense at exactly the moment a short dataset
#: most needs to be read sceptically.
MINIMUM_ROWS_FOR_STATISTICS: Final[int] = 100


@dataclass(frozen=True, slots=True, kw_only=True)
class Thresholds:
    """Every number a validation rule compares against.

    Attributes:
        return_sigma: Bar-to-bar return magnitude, in standard deviations, above
            which a move is reported as an anomaly.
        range_sigma: Bar range, in standard deviations above the mean, at which
            a bar is an anomaly.
        volume_sigma: Volume, in standard deviations, at which a bar is an
            anomaly.
        gap_fraction: Absolute return, as a fraction, above which a move is
            reported as a price discontinuity regardless of the series' own
            distribution. A sigma test alone cannot see a fifty per cent
            overnight step in a series that is full of them, which is exactly
            the series an unapplied corporate action produces.
        bad_tick_reversion: Share of a spike that must reverse on the next bar
            for it to be reported as a suspected bad tick rather than a move.
        constant_price_run: Consecutive identical closes before a run is
            reported.
        zero_volume_run: Consecutive zero-volume bars before a feed is reported
            as possibly stale.
        max_volume: Largest volume the instrument can print, or ``0.0`` for no
            declared constraint. Supplied from instrument metadata by the
            caller; this package never invents one.
        max_nonfinite_fraction: Share of a column that may be non-finite before
            the column is reported. Applies to computed columns; a bar column's
            holes are the missing-data policy's business.
        max_absent_fraction: Share of rows an instrument may be absent for
            before its coverage is reported.
        max_gap_intervals: Spacing, in whole expected intervals, above which a
            hole in the timeline is reported rather than treated as jitter.
        warmup_tolerance_rows: How far a column's observed leading run of
            non-finite values may differ from its declared warm-up before the
            two are reported as disagreeing. Non-zero because a feature may
            legitimately be undefined for a row or two past its window.
        min_rows: Fewest rows a dataset may hold before its size itself is
            reported.
        min_rows_for_statistics: Rows below which the distribution-based rules
            do not run at all.

    Example:
        >>> thresholds = Thresholds()
        >>> thresholds.return_sigma
        8.0
        >>> thresholds.fingerprint() == Thresholds().fingerprint()
        True
        >>> Thresholds(return_sigma=6.0).fingerprint() == thresholds.fingerprint()
        False
    """

    return_sigma: float = 8.0
    range_sigma: float = 8.0
    volume_sigma: float = 10.0
    gap_fraction: float = 0.25
    bad_tick_reversion: float = 0.8
    constant_price_run: int = 20
    zero_volume_run: int = 20
    max_volume: float = 0.0
    max_nonfinite_fraction: float = 0.5
    max_absent_fraction: float = 0.5
    max_gap_intervals: int = 2
    warmup_tolerance_rows: int = 2
    min_rows: int = 2
    min_rows_for_statistics: int = MINIMUM_ROWS_FOR_STATISTICS

    def __post_init__(self) -> None:
        """Validate the thresholds.

        Raises:
            ValidationError: If a sigma threshold is not positive, if a fraction
                lies outside ``[0, 1]``, if a run length or a row count is
                negative, or if the declared maximum volume is negative. Refused
                rather than clamped: a threshold silently corrected is a report
                whose findings cannot be reproduced from what it recorded.
        """
        for name in ("return_sigma", "range_sigma", "volume_sigma"):
            value = float(getattr(self, name))
            if value <= 0.0:
                message = "a sigma threshold must be positive"
                raise ValidationError(message, context={"setting": name, "value": value})
        for name in (
            "gap_fraction",
            "bad_tick_reversion",
            "max_nonfinite_fraction",
            "max_absent_fraction",
        ):
            value = float(getattr(self, name))
            if not 0.0 <= value <= 1.0:
                message = "a fractional threshold must lie in [0, 1]"
                raise ValidationError(message, context={"setting": name, "value": value})
        for name in (
            "constant_price_run",
            "zero_volume_run",
            "max_gap_intervals",
            "warmup_tolerance_rows",
            "min_rows",
            "min_rows_for_statistics",
        ):
            count = int(getattr(self, name))
            if count < 0:
                message = "a count threshold must not be negative"
                raise ValidationError(message, context={"setting": name, "value": count})
        if self.max_volume < 0.0:
            message = "a declared maximum volume must not be negative"
            raise ValidationError(message, context={"max_volume": self.max_volume})

    def describe(self) -> dict[str, Any]:
        """Return the thresholds as a JSON-ready mapping.

        Returns:
            Every field, so that a report renders the numbers its findings were
            produced by.
        """
        return {
            "return_sigma": self.return_sigma,
            "range_sigma": self.range_sigma,
            "volume_sigma": self.volume_sigma,
            "gap_fraction": self.gap_fraction,
            "bad_tick_reversion": self.bad_tick_reversion,
            "constant_price_run": self.constant_price_run,
            "zero_volume_run": self.zero_volume_run,
            "max_volume": self.max_volume,
            "max_nonfinite_fraction": self.max_nonfinite_fraction,
            "max_absent_fraction": self.max_absent_fraction,
            "max_gap_intervals": self.max_gap_intervals,
            "warmup_tolerance_rows": self.warmup_tolerance_rows,
            "min_rows": self.min_rows,
            "min_rows_for_statistics": self.min_rows_for_statistics,
        }

    def fingerprint(self) -> str:
        """Return a content digest of the thresholds.

        Returns:
            A hex digest over every field. Part of the validation configuration's
            identity, and what stops a cached report produced under one set of
            thresholds being served to a run that asked for another.
        """
        return hash_value(self.describe())


@dataclass(frozen=True, slots=True, kw_only=True)
class MissingDataExpectation:
    """What the caller says about holes before any rule looks at one.

    The declaration that turns "there is no bar here" into a classification. A
    validator with no expectation can only count holes; one with an expectation
    can say which of them are the market and which are the pipeline.

    Attributes:
        required_columns: Columns that must hold a finite value in every row
            the dataset retains. A hole in one of these is
            :attr:`~aqrp.validation.enums.MissingKind.INVALID` by declaration
            rather than by judgement.
        optional_columns: Columns whose holes are never reported. For a vendor
            column that is genuinely intermittent - an open interest published
            once a day on an hourly series.
        expect_closed_sessions: Treat a hole the declared calendar explains as
            :attr:`~aqrp.validation.enums.MissingKind.EXPECTED`. On by default,
            and it needs a declared market to do anything: with no calendar the
            engine cannot tell a holiday from a missing day and says so rather
            than guessing.
        max_missing_fraction: Share of rows that may be missing in a required
            column before the column itself is reported, independently of the
            per-row findings.
        treat_absent_bars_as_missing: Count a row where an instrument printed no
            bar as missing data. Off by default for a multi-instrument panel
            under a union alignment, where an absent bar is what the alignment
            was asked to produce.

    Example:
        >>> expectation = MissingDataExpectation(required_columns=("close",))
        >>> expectation.is_required("close")
        True
        >>> expectation.is_ignored("open_interest")
        False
    """

    required_columns: tuple[str, ...] = ()
    optional_columns: tuple[str, ...] = ()
    expect_closed_sessions: bool = True
    max_missing_fraction: float = 0.05
    treat_absent_bars_as_missing: bool = False

    def __post_init__(self) -> None:
        """Normalise the column lists and validate the fraction.

        Raises:
            ValidationError: If the maximum missing fraction lies outside
                ``[0, 1]``, or if a column is named as both required and
                optional - a contradiction that has no correct resolution and
                whose silent resolution would depend on which list was consulted
                first.
        """
        object.__setattr__(self, "required_columns", tuple(dict.fromkeys(self.required_columns)))
        object.__setattr__(self, "optional_columns", tuple(dict.fromkeys(self.optional_columns)))
        if not 0.0 <= self.max_missing_fraction <= 1.0:
            message = "the maximum missing fraction must lie in [0, 1]"
            raise ValidationError(
                message, context={"max_missing_fraction": self.max_missing_fraction}
            )
        overlap = sorted(set(self.required_columns) & set(self.optional_columns))
        if overlap:
            message = "a column cannot be both required and optional"
            raise ValidationError(message, context={"columns": overlap})

    def is_required(self, column: str) -> bool:
        """Return whether a column must hold a value in every retained row.

        Args:
            column: The column name.

        Returns:
            ``True`` when the column was declared required.
        """
        return column in self.required_columns

    def is_ignored(self, column: str) -> bool:
        """Return whether holes in a column are never reported.

        Args:
            column: The column name.

        Returns:
            ``True`` when the column was declared optional.
        """
        return column in self.optional_columns

    def with_required(self, columns: Iterable[str]) -> MissingDataExpectation:
        """Return a copy requiring more columns.

        Args:
            columns: Column names to add to the required list.

        Returns:
            A new expectation. Used by the engine to fold the dataset
            specification's own required columns into the caller's, so that a
            specification's declaration is honoured without the caller having to
            restate it.
        """
        merged = (*self.required_columns, *(name for name in columns if not self.is_ignored(name)))
        return MissingDataExpectation(
            required_columns=tuple(dict.fromkeys(merged)),
            optional_columns=self.optional_columns,
            expect_closed_sessions=self.expect_closed_sessions,
            max_missing_fraction=self.max_missing_fraction,
            treat_absent_bars_as_missing=self.treat_absent_bars_as_missing,
        )

    def describe(self) -> dict[str, Any]:
        """Return the expectation as a JSON-ready mapping.

        Returns:
            Every field.
        """
        return {
            "required_columns": list(self.required_columns),
            "optional_columns": list(self.optional_columns),
            "expect_closed_sessions": self.expect_closed_sessions,
            "max_missing_fraction": self.max_missing_fraction,
            "treat_absent_bars_as_missing": self.treat_absent_bars_as_missing,
        }

    def fingerprint(self) -> str:
        """Return a content digest of the expectation.

        Returns:
            A hex digest over every field.
        """
        return hash_value(self.describe())
