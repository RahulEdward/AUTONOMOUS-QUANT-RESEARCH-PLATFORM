"""Dataset descriptors.

A :class:`Dataset` describes market data without containing it: where it came
from, what it covers, what quality checks it survived, and - critically - a
content fingerprint.

The fingerprint is the point. An experiment record stores it, and a re-run whose
data no longer matches is refused rather than silently producing a different
number. A dataset that changed underneath a stored result is the single most
common cause of a result that cannot be reproduced, and it is invisible without
this.

The ingestion machinery that produces these descriptors is Module 004's. The
descriptor itself lives here because every layer above needs to read one.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import ClassVar

from aqrp.core.clock import ensure_utc
from aqrp.core.errors import ValidationError
from aqrp.domain.base import DomainModel
from aqrp.domain.enums import AssetClass
from aqrp.domain.timeframe import Timeframe

__all__ = ["DataQuality", "Dataset"]


@dataclass(frozen=True, slots=True, kw_only=True)
class DataQuality(DomainModel):
    """What the ingestion checks found in a dataset.

    Carried on the descriptor rather than discarded after ingestion, because a
    study reading a series with two hundred gaps should be able to say so in its
    own report - and because ``strict_validation`` needs something to check.

    Attributes:
        expected_bars: How many bars the calendar implies for the coverage.
        actual_bars: How many are present.
        gaps: Missing intervals detected.
        duplicates_removed: Duplicate timestamps dropped during ingestion.
        outliers_flagged: Bars flagged as implausible.
        stale_bars: Bars whose price did not move and whose volume was zero.
        adjusted: Whether corporate actions were applied.
        checked_at: When the checks ran, UTC.

    Example:
        >>> quality = DataQuality(expected_bars=1000, actual_bars=986, gaps=14)
        >>> round(quality.completeness, 3)
        0.986
        >>> quality.is_complete
        False
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    expected_bars: int = 0
    actual_bars: int = 0
    gaps: int = 0
    duplicates_removed: int = 0
    outliers_flagged: int = 0
    stale_bars: int = 0
    adjusted: bool = False
    checked_at: datetime | None = None

    def _normalise(self) -> None:
        """Convert the check timestamp to UTC."""
        if self.checked_at is not None:
            object.__setattr__(self, "checked_at", ensure_utc(self.checked_at))

    def _validate(self) -> None:
        """Check that every count is non-negative and internally consistent.

        Raises:
            ValidationError: If a count is negative, or more bars are present
                than the calendar expects. The latter means the series contains
                bars the venue was closed for, which is a vendor defect that
                would otherwise be traded on.
        """
        counts = {
            "expected_bars": self.expected_bars,
            "actual_bars": self.actual_bars,
            "gaps": self.gaps,
            "duplicates_removed": self.duplicates_removed,
            "outliers_flagged": self.outliers_flagged,
            "stale_bars": self.stale_bars,
        }
        for name, value in counts.items():
            if value < 0:
                message = "data quality counter cannot be negative"
                raise ValidationError(message, context={"field": name, "value": value})
        if self.expected_bars and self.actual_bars > self.expected_bars:
            message = "dataset contains more bars than the calendar expects"
            raise ValidationError(
                message,
                context={"expected": self.expected_bars, "actual": self.actual_bars},
            )

    @property
    def completeness(self) -> float:
        """Return the fraction of expected bars that are present.

        Returns:
            The fraction, or ``0.0`` when nothing was expected - which means
            the coverage has not been assessed, not that the data is perfect.
        """
        if self.expected_bars <= 0:
            return 0.0
        return self.actual_bars / self.expected_bars

    @property
    def is_complete(self) -> bool:
        """Return whether every expected bar is present and no gaps remain."""
        return self.gaps == 0 and self.expected_bars > 0 and self.actual_bars == self.expected_bars

    @property
    def defect_count(self) -> int:
        """Return the total number of flagged defects."""
        return self.gaps + self.outliers_flagged + self.stale_bars


@dataclass(frozen=True, slots=True, kw_only=True)
class Dataset(DomainModel):
    """A described, fingerprinted body of market data.

    Attributes:
        dataset_id: Stable identifier.
        provider: Where the data came from.
        symbol: The instrument covered.
        asset_class: Its family.
        timeframe: The bar interval.
        start: First covered instant, UTC.
        end: Last covered instant, UTC.
        content_fingerprint: Content digest of the stored data. An experiment
            records this; a re-run whose data does not match it is refused.
            Named for its contents rather than plain ``fingerprint`` so it does
            not shadow :meth:`~aqrp.domain.base.DomainModel.fingerprint`, which
            digests the *descriptor*.
        quality: What the ingestion checks found.
        licence: Licence or agreement the data is held under. Recorded because
            redistribution rules travel with the data, and a report built on it
            may inherit them.
        acquired_at: When the data was obtained, UTC.
        location: Where the data is stored, relative to the dataset root.
        row_count: Number of records.
        size_bytes: Storage footprint.
        tags: Free-form labels.
        metadata: Free-form annotations; excluded from equality.

    Example:
        >>> from datetime import UTC, datetime
        >>> dataset = Dataset(
        ...     dataset_id="vendor:EURUSD:1m",
        ...     provider="vendor",
        ...     symbol="EURUSD",
        ...     asset_class=AssetClass.FX,
        ...     timeframe=Timeframe.parse("1m"),
        ...     start=datetime(2015, 1, 1, tzinfo=UTC),
        ...     end=datetime(2026, 6, 30, tzinfo=UTC),
        ...     content_fingerprint="blake2b-16:3f8a2c",
        ... )
        >>> dataset.is_fingerprinted
        True
        >>> dataset.coverage.days
        4198
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    dataset_id: str
    provider: str
    symbol: str
    asset_class: AssetClass
    timeframe: Timeframe
    start: datetime
    end: datetime
    content_fingerprint: str = ""
    quality: DataQuality | None = None
    licence: str = ""
    acquired_at: datetime | None = None
    location: str = ""
    row_count: int = 0
    size_bytes: int = 0
    tags: tuple[str, ...] = ()
    metadata: dict[str, str] = field(default_factory=dict, compare=False)

    def _normalise(self) -> None:
        """Canonicalise identifiers, symbols and timestamps."""
        object.__setattr__(self, "dataset_id", self.dataset_id.strip())
        object.__setattr__(self, "provider", self.provider.strip().lower())
        object.__setattr__(self, "symbol", self.symbol.strip().upper())
        object.__setattr__(self, "start", ensure_utc(self.start))
        object.__setattr__(self, "end", ensure_utc(self.end))
        if self.acquired_at is not None:
            object.__setattr__(self, "acquired_at", ensure_utc(self.acquired_at))

    def _validate(self) -> None:
        """Check identity, coverage ordering and the counters.

        Raises:
            ValidationError: If an identifier is empty, the coverage ends
                before it starts, or a counter is negative.
        """
        if not self.dataset_id:
            message = "dataset identifier must not be empty"
            raise ValidationError(message, context={"symbol": self.symbol})
        if not self.provider:
            message = "dataset must name its provider"
            raise ValidationError(message, context={"dataset_id": self.dataset_id})
        if not self.symbol:
            message = "dataset must name its symbol"
            raise ValidationError(message, context={"dataset_id": self.dataset_id})
        if self.end < self.start:
            message = "dataset coverage ends before it starts"
            raise ValidationError(
                message,
                context={
                    "dataset_id": self.dataset_id,
                    "start": self.start.isoformat(),
                    "end": self.end.isoformat(),
                },
            )
        for name, value in (("row_count", self.row_count), ("size_bytes", self.size_bytes)):
            if value < 0:
                message = "dataset counter cannot be negative"
                raise ValidationError(
                    message, context={"dataset_id": self.dataset_id, "field": name, "value": value}
                )

    @property
    def coverage(self) -> timedelta:
        """Return the period the dataset spans."""
        return self.end - self.start

    @property
    def is_fingerprinted(self) -> bool:
        """Return whether the dataset can be verified on re-use.

        A dataset without a fingerprint cannot support a reproducibility claim:
        nothing detects that its contents changed between the run that recorded
        a result and the run that tries to confirm it.
        """
        return bool(self.content_fingerprint)

    @property
    def is_usable_for_research(self) -> bool:
        """Return whether the descriptor meets the platform's minimum bar.

        Returns:
            ``True`` when the dataset is fingerprinted and either carries no
            quality report or carries one showing no gaps. A dataset failing
            this may still be read deliberately; what it may not do is silently
            back a published result.
        """
        if not self.is_fingerprinted:
            return False
        return self.quality is None or self.quality.gaps == 0

    def covers(self, start: datetime, end: datetime) -> bool:
        """Return whether the dataset spans a requested period.

        Args:
            start: Inclusive lower bound of the request.
            end: Exclusive upper bound of the request.

        Returns:
            ``True`` when the dataset covers the whole request. Studies call
            this before requesting data so that a period outside coverage is
            reported as a configuration mistake rather than silently producing
            a shorter sample.

        Raises:
            ValidationError: If either bound is naive.
        """
        return self.start <= ensure_utc(start) and ensure_utc(end) <= self.end
