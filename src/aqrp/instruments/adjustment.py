"""The adjustment algebra: one representation for every price correction.

A contract roll and a stock split are the same operation. Both say *the printed
price changed for a reason that is not the market*, and both are corrected by
rewriting history so that a return computed across the boundary is a return and
not an artefact. The only difference is the arithmetic, and even that is a
choice rather than a property of the event.

So there is one factor type here, and everything in the module produces it::

    adjusted = raw * price_ratio + price_offset
    adjusted_volume = raw_volume * volume_ratio

A 2-for-1 split is ``price_ratio=0.5, volume_ratio=2``. A dividend is a ratio
just below one. A futures roll back-adjusted by difference is
``price_offset=gap, price_ratio=1``; the same roll back-adjusted by ratio is
``price_ratio=new/old, price_offset=0``. Nothing downstream branches on which
kind of event produced a factor, which is what lets a series carrying a split
*and* a roll be adjusted in one pass with one audit trail.

**A factor applies to every bar strictly before its effective instant.** That is
the definition of back-adjustment, and it is why the most recent bar in a
back-adjusted series always shows the traded price: no factor is effective after
it. Forward adjustment is the same algebra run from the other end, and is
produced by :meth:`AdjustmentSeries.forward` rather than by a second code path.

**Composition is chronological and associative.** For a bar before three
factors the result is ``((p·r₁+o₁)·r₂+o₂)·r₃+o₃``, computed as suffix products
in one vectorised pass. Applying a split and then a dividend gives the same
series as applying both at once, which is the property that lets a pipeline add
a newly announced action to a series it has already adjusted.

**Adjustment is invertible, and the platform proves it.**
:meth:`AdjustedSeries.unadjusted` recovers the traded prices exactly, because a
result that cannot be reconciled against a broker statement is a result nobody
will act on. Ratios are required to be strictly positive so the inverse always
exists.

**The same adjustment cannot be applied twice.** :class:`AdjustedSeries` carries
the fingerprint of every series applied to it and refuses a repeat. Applying a
2-for-1 split twice halves the history again and produces a chart that looks
entirely ordinary and is wrong by a factor of two - the single most expensive
mistake available in this subject.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final

import numpy as np

from aqrp.core.errors import DataIntegrityError, ValidationError
from aqrp.domain.chunks import TIMESTAMP_DTYPE, BarChunk
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence

    from numpy.typing import NDArray

__all__ = [
    "AdjustedSeries",
    "AdjustmentFactor",
    "AdjustmentMethod",
    "AdjustmentSeries",
    "adjust_prices",
    "as_utc_timestamp",
    "difference_factor",
    "ratio_factor",
]


def as_utc_timestamp(moment: datetime) -> np.datetime64:
    """Convert an aware datetime to a NumPy nanosecond timestamp.

    Args:
        moment: An aware instant.

    Returns:
        The instant as ``datetime64[ns]``, converted to UTC first. NumPy refuses
        an aware datetime outright, and stripping the offset without converting
        would move the factor by that offset - which is a whole trading day for
        an event effective at a market open.
    """
    return np.datetime64(moment.astimezone(UTC).replace(tzinfo=None), "ns")


#: Below this, a ratio is treated as degenerate. A price ratio of zero collapses
#: every earlier bar onto the axis and has no inverse; one this small is a
#: divide-by-zero waiting for the first study that inverts the series.
_MINIMUM_RATIO: Final[float] = 1e-12

#: A ratio within this of 1.0, and an offset within this of 0.0, describe an
#: event that changes nothing. Such factors are dropped at construction rather
#: than carried: a series of a thousand no-op factors costs a thousand
#: multiplications per bar and moves no price.
_NEGLIGIBLE: Final[float] = 1e-15


class AdjustmentMethod(enum.StrEnum):
    """How a price discontinuity is corrected.

    The choice changes every return in the series, so it is recorded on the
    series rather than assumed by whoever reads it.
    """

    NONE = "none"
    """Leave the prices as printed. The right answer when the question is "what
    could I have transacted at", and the wrong answer for anything that computes
    a return across the discontinuity."""

    BACKWARD_RATIO = "backward_ratio"
    """Multiply earlier bars so the series is continuous, keeping the most
    recent bar at its traded price. Preserves *percentage* returns exactly and
    can never produce a negative price, which is why it is the default for
    equities and for any long futures history."""

    BACKWARD_DIFFERENCE = "backward_difference"
    """Shift earlier bars by the gap - the Panama method. Preserves *absolute*
    price changes exactly, which is what a study of point moves or of a spread
    between two contracts needs. Its known cost is that a long history can be
    shifted below zero; the platform reports that rather than preventing it,
    because the alternative is silently switching method."""

    FORWARD_RATIO = "forward_ratio"
    """Multiply later bars so the series is continuous, keeping the *earliest*
    bar at its traded price. What a study needs when the anchor must not move as
    new data arrives: a back-adjusted series is rewritten in its entirety by
    every new roll, so a cached feature computed from it is stale everywhere."""

    FORWARD_DIFFERENCE = "forward_difference"
    """Shift later bars by the gap, anchored at the earliest bar."""

    @property
    def is_ratio(self) -> bool:
        """Return whether the method scales rather than shifts."""
        return self in {AdjustmentMethod.BACKWARD_RATIO, AdjustmentMethod.FORWARD_RATIO}

    @property
    def is_forward(self) -> bool:
        """Return whether the anchor is the earliest bar rather than the latest."""
        return self in {AdjustmentMethod.FORWARD_RATIO, AdjustmentMethod.FORWARD_DIFFERENCE}

    @property
    def adjusts(self) -> bool:
        """Return whether the method changes any price."""
        return self is not AdjustmentMethod.NONE


@dataclass(frozen=True, slots=True, order=True)
class AdjustmentFactor:
    """One price correction, effective from an instant.

    Ordered by effective instant, so a sequence of factors sorts into the order
    they compose in.

    Attributes:
        effective: The instant from which the printed price is the new one.
            Every bar *strictly before* it is corrected. Must be timezone-aware:
            a naive instant is an hour wrong for half the year in every zone
            that observes daylight saving.
        price_ratio: Multiplier applied to earlier prices.
        price_offset: Amount added to earlier prices, after the multiplier.
        volume_ratio: Multiplier applied to earlier volumes. A 2-for-1 split
            doubles the share count, so historical volumes must double for a
            turnover series to be comparable across it.
        reason: Why the correction exists, in a few words. Ends up in the audit.
        source: An identifier for the event that produced it - a contract
            symbol, a corporate-action id - so a factor can be traced back to
            the record that justified it.

    Example:
        >>> from datetime import UTC, datetime
        >>> split = AdjustmentFactor(
        ...     effective=datetime(2026, 6, 1, tzinfo=UTC),
        ...     price_ratio=0.5,
        ...     volume_ratio=2.0,
        ...     reason="2-for-1 split",
        ... )
        >>> split.is_identity
        False
        >>> round(split.apply_price(100.0), 4)
        50.0
    """

    effective: datetime
    price_ratio: float = 1.0
    price_offset: float = 0.0
    volume_ratio: float = 1.0
    reason: str = ""
    source: str = ""

    def __post_init__(self) -> None:
        """Validate the factor.

        Raises:
            ValidationError: If the effective instant is naive, or if either
                ratio is not strictly positive. A non-positive ratio has no
                inverse, and the platform's claim that adjustment reconstructs
                the traded price would stop being true from that bar backwards.
        """
        if self.effective.tzinfo is None:
            message = "an adjustment factor's effective instant must be timezone-aware"
            raise ValidationError(message, context={"effective": self.effective.isoformat()})
        for name, value in (("price_ratio", self.price_ratio), ("volume_ratio", self.volume_ratio)):
            if not np.isfinite(value) or value <= _MINIMUM_RATIO:
                message = "an adjustment ratio must be finite and strictly positive"
                raise ValidationError(message, context={name: value, "reason": self.reason})
        if not np.isfinite(self.price_offset):
            message = "an adjustment offset must be finite"
            raise ValidationError(
                message, context={"price_offset": self.price_offset, "reason": self.reason}
            )

    @property
    def is_identity(self) -> bool:
        """Return whether the factor changes nothing."""
        return (
            abs(self.price_ratio - 1.0) <= _NEGLIGIBLE
            and abs(self.price_offset) <= _NEGLIGIBLE
            and abs(self.volume_ratio - 1.0) <= _NEGLIGIBLE
        )

    def apply_price(self, price: float) -> float:
        """Apply the factor to one price.

        Args:
            price: The printed price.

        Returns:
            The adjusted price.
        """
        return price * self.price_ratio + self.price_offset

    def invert_price(self, price: float) -> float:
        """Recover a printed price from an adjusted one.

        Args:
            price: The adjusted price.

        Returns:
            The printed price.
        """
        return (price - self.price_offset) / self.price_ratio

    def describe(self) -> dict[str, Any]:
        """Return the factor as a JSON-ready mapping.

        Returns:
            Every field, with the instant in ISO 8601.
        """
        return {
            "effective": self.effective.isoformat(),
            "price_ratio": self.price_ratio,
            "price_offset": self.price_offset,
            "volume_ratio": self.volume_ratio,
            "reason": self.reason,
            "source": self.source,
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        parts = []
        if abs(self.price_ratio - 1.0) > _NEGLIGIBLE:
            parts.append(f"x{self.price_ratio:.6g}")
        if abs(self.price_offset) > _NEGLIGIBLE:
            parts.append(f"{self.price_offset:+.6g}")
        if abs(self.volume_ratio - 1.0) > _NEGLIGIBLE:
            parts.append(f"vol x{self.volume_ratio:.6g}")
        change = " ".join(parts) or "no change"
        return f"{self.effective.date().isoformat()} {change} ({self.reason or 'unstated'})"


def ratio_factor(
    effective: datetime,
    *,
    before: float,
    after: float,
    reason: str = "",
    source: str = "",
    volume_ratio: float = 1.0,
) -> AdjustmentFactor:
    """Build a back-adjustment factor that scales earlier prices onto later ones.

    Args:
        effective: The instant the new price series begins.
        before: The last price on the old basis.
        after: The first price on the new basis.
        reason: Why the correction exists.
        source: Identifier of the event.
        volume_ratio: Multiplier for earlier volumes.

    Returns:
        A factor whose ratio is ``after / before``, so that the bar immediately
        before the boundary is scaled onto the bar immediately after it.

    Raises:
        ValidationError: If either price is not strictly positive. A ratio
            adjustment across a zero or negative print is undefined, and the
            error names it rather than producing an infinity that propagates
            through the whole history.

    Example:
        >>> from datetime import UTC, datetime
        >>> factor = ratio_factor(datetime(2026, 3, 12, tzinfo=UTC), before=4000.0, after=4020.0)
        >>> round(factor.price_ratio, 6)
        1.005
    """
    if before <= 0 or after <= 0:
        message = "a ratio adjustment needs two strictly positive prices"
        raise ValidationError(message, context={"before": before, "after": after, "reason": reason})
    return AdjustmentFactor(
        effective=effective,
        price_ratio=after / before,
        volume_ratio=volume_ratio,
        reason=reason,
        source=source,
    )


def difference_factor(
    effective: datetime,
    *,
    before: float,
    after: float,
    reason: str = "",
    source: str = "",
    volume_ratio: float = 1.0,
) -> AdjustmentFactor:
    """Build a back-adjustment factor that shifts earlier prices onto later ones.

    Args:
        effective: The instant the new price series begins.
        before: The last price on the old basis.
        after: The first price on the new basis.
        reason: Why the correction exists.
        source: Identifier of the event.
        volume_ratio: Multiplier for earlier volumes.

    Returns:
        A factor whose offset is ``after - before``.

    Example:
        >>> from datetime import UTC, datetime
        >>> factor = difference_factor(
        ...     datetime(2026, 3, 12, tzinfo=UTC), before=4000.0, after=4020.0
        ... )
        >>> factor.price_offset
        20.0
    """
    return AdjustmentFactor(
        effective=effective,
        price_offset=after - before,
        volume_ratio=volume_ratio,
        reason=reason,
        source=source,
    )


@dataclass(frozen=True, slots=True)
class AdjustmentSeries:
    """An ordered set of factors, applied to a series in one vectorised pass.

    Attributes:
        factors: The factors, ascending by effective instant. Identity factors
            are dropped and the rest are sorted at construction, so two series
            built from the same events in different orders are equal and
            fingerprint identically.
        method: Which arithmetic produced the factors, for the record. The
            series applies whatever the factors say regardless; this field is
            what a report prints and what a reader needs in order to know
            whether the numbers preserve percentage or absolute changes.

    Example:
        >>> from datetime import UTC, datetime
        >>> series = AdjustmentSeries.of(
        ...     [
        ...         AdjustmentFactor(datetime(2026, 3, 1, tzinfo=UTC), price_ratio=0.5),
        ...         AdjustmentFactor(datetime(2026, 6, 1, tzinfo=UTC), price_offset=10.0),
        ...     ],
        ...     method=AdjustmentMethod.BACKWARD_RATIO,
        ... )
        >>> len(series)
        2
        >>> round(series.price_at(datetime(2026, 1, 1, tzinfo=UTC), 100.0), 6)
        60.0
        >>> round(series.price_at(datetime(2026, 4, 1, tzinfo=UTC), 100.0), 6)
        110.0
    """

    factors: tuple[AdjustmentFactor, ...] = ()
    method: AdjustmentMethod = AdjustmentMethod.NONE

    def __len__(self) -> int:
        """Return how many factors the series holds."""
        return len(self.factors)

    def __bool__(self) -> bool:
        """Return whether the series changes anything."""
        return bool(self.factors)

    def __iter__(self) -> Iterator[AdjustmentFactor]:
        """Iterate the factors in chronological order."""
        return iter(self.factors)

    @classmethod
    def of(
        cls,
        factors: Iterable[AdjustmentFactor],
        *,
        method: AdjustmentMethod = AdjustmentMethod.NONE,
    ) -> AdjustmentSeries:
        """Build a series, sorting the factors and dropping the no-ops.

        Args:
            factors: The factors, in any order.
            method: Which arithmetic produced them.

        Returns:
            The series.

        Sorting here rather than requiring it of the caller is what makes the
        fingerprint a property of the *events* rather than of the order someone
        happened to collect them in - which is the whole point of recording one.
        """
        kept = sorted(factor for factor in factors if not factor.is_identity)
        return cls(factors=tuple(kept), method=method)

    @property
    def span(self) -> tuple[datetime, datetime] | None:
        """Return the first and last effective instants, or ``None`` when empty."""
        if not self.factors:
            return None
        return (self.factors[0].effective, self.factors[-1].effective)

    def fingerprint(self) -> str:
        """Return a content digest of the whole series.

        Returns:
            A hex digest over every factor and the method. Two series that
            adjust identically produce the same digest, which is what
            :class:`AdjustedSeries` uses to refuse a double application and what
            a cache keys on.
        """
        return hash_value(
            {
                "method": self.method.value,
                "factors": [factor.describe() for factor in self.factors],
            }
        )

    def coefficients(
        self, timestamps: NDArray[np.datetime64]
    ) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]:
        """Return the composed ratio, offset and volume ratio for every bar.

        Args:
            timestamps: Bar opening instants as ``datetime64[ns]``.

        Returns:
            Three arrays the length of ``timestamps``: the price multiplier, the
            price addend and the volume multiplier.

        The suffix recurrence is the whole computation. With factors ascending
        and ``R``/``O`` accumulated from the end,
        ``R[i] = r_i·R[i+1]`` and ``O[i] = o_i·R[i+1] + O[i+1]``, so a bar's
        coefficients are read at the index ``searchsorted`` gives for it. One
        pass over the factors and one binary search over the bars, whatever the
        length of either.
        """
        count = int(timestamps.shape[0])
        if not self.factors:
            return (np.ones(count), np.zeros(count), np.ones(count))

        ratios, offsets, volumes = (
            self._forward_table() if self.method.is_forward else self._backward_table()
        )
        boundaries = np.array(
            [as_utc_timestamp(factor.effective) for factor in self.factors],
            dtype=TIMESTAMP_DTYPE,
        )
        # side="right": a bar stamped exactly at the effective instant is on the
        # NEW basis. A bar opening at the split is the first post-split bar, and
        # treating it as pre-split halves it twice.
        position = np.searchsorted(boundaries, timestamps, side="right")
        return (ratios[position], offsets[position], volumes[position])

    def _backward_table(
        self,
    ) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]:
        """Return the suffix accumulation, indexed by how many factors precede a bar.

        Returns:
            Ratio, offset and volume-ratio tables of length ``len(self) + 1``.

        A bar with ``k`` factors at or before it is corrected by factors ``k``
        onwards, composed chronologically: ``R[i] = r_i·R[i+1]`` and
        ``O[i] = o_i·R[i+1] + O[i+1]``.
        """
        total = len(self.factors)
        ratios = np.ones(total + 1)
        offsets = np.zeros(total + 1)
        volumes = np.ones(total + 1)
        for index in range(total - 1, -1, -1):
            factor = self.factors[index]
            ratios[index] = factor.price_ratio * ratios[index + 1]
            offsets[index] = factor.price_offset * ratios[index + 1] + offsets[index + 1]
            volumes[index] = factor.volume_ratio * volumes[index + 1]
        return (ratios, offsets, volumes)

    def _forward_table(
        self,
    ) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]:
        """Return the prefix accumulation of the inverted factors.

        Returns:
            Ratio, offset and volume-ratio tables of length ``len(self) + 1``.

        The mirror of :meth:`_backward_table`. A bar with ``k`` factors at or
        before it is corrected by factors ``0..k-1`` *inverted*, so that the
        earliest bar keeps its printed price and each later stretch is mapped
        back onto the basis of the one before it. The two tables differ by a
        single affine map applied to the whole series, which is why a
        percentage return computed on a ratio-adjusted series is identical
        whichever direction was used.
        """
        total = len(self.factors)
        ratios = np.ones(total + 1)
        offsets = np.zeros(total + 1)
        volumes = np.ones(total + 1)
        for index in range(total):
            factor = self.factors[index]
            inverse_ratio = 1.0 / factor.price_ratio
            ratios[index + 1] = ratios[index] * inverse_ratio
            offsets[index + 1] = (
                offsets[index] * inverse_ratio - factor.price_offset * inverse_ratio
            )
            volumes[index + 1] = volumes[index] / factor.volume_ratio
        return (ratios, offsets, volumes)

    def price_at(self, moment: datetime, price: float) -> float:
        """Adjust a single price as of an instant.

        Args:
            moment: When the price was printed.
            price: The printed price.

        Returns:
            The adjusted price. The scalar counterpart of
            :meth:`coefficients`, for a report or a spot check rather than for
            a series.
        """
        stamps = np.array([as_utc_timestamp(moment)], dtype=TIMESTAMP_DTYPE)
        ratio, offset, _ = self.coefficients(stamps)
        return float(price * ratio[0] + offset[0])

    def forward(self) -> AdjustmentSeries:
        """Return the forward-running counterpart of this series.

        Returns:
            The same factors under a forward method, so the *earliest* bar keeps
            its printed price instead of the latest. The two series differ by
            one affine map applied to the whole history, and therefore agree
            exactly on every percentage return (ratio methods) or on every price
            difference (difference methods).

        Raises:
            ValidationError: If the series does not adjust anything. There is
                nothing to re-anchor, and returning a forward series that
                corrects nothing would let a caller believe they had asked for
                something and received it.

        The factors are not rewritten. Direction is a property of the *method*,
        read once in :meth:`coefficients`, so there is exactly one place the
        arithmetic can be wrong rather than two that agree until the first
        history containing both a split and a roll.

        Example:
            >>> from datetime import UTC, datetime
            >>> series = AdjustmentSeries.of(
            ...     [AdjustmentFactor(datetime(2026, 6, 1, tzinfo=UTC), price_ratio=0.5)],
            ...     method=AdjustmentMethod.BACKWARD_RATIO,
            ... )
            >>> round(series.price_at(datetime(2026, 1, 1, tzinfo=UTC), 100.0), 6)
            50.0
            >>> round(series.forward().price_at(datetime(2026, 1, 1, tzinfo=UTC), 100.0), 6)
            100.0
            >>> round(series.forward().price_at(datetime(2026, 12, 1, tzinfo=UTC), 50.0), 6)
            100.0
        """
        if not self.method.adjusts and not self.factors:
            message = "an adjustment series that corrects nothing has no forward form"
            raise ValidationError(message, context={"method": self.method.value})
        return replace(
            self,
            method=(
                AdjustmentMethod.FORWARD_RATIO
                if self.method.is_ratio
                else AdjustmentMethod.FORWARD_DIFFERENCE
            ),
        )

    def merge(self, other: AdjustmentSeries) -> AdjustmentSeries:
        """Return the union of two series.

        Args:
            other: The series to merge in.

        Returns:
            One series holding both sets of factors, re-sorted.

        Raises:
            ValidationError: If the two use different methods and both change
                prices. Mixing a ratio and a difference adjustment in one series
                is arithmetically well defined and almost never intended, so it
                must be done deliberately by building the factors directly.
        """
        if (
            self.method.adjusts
            and other.method.adjusts
            and self.method.is_ratio is not other.method.is_ratio
        ):
            message = "cannot merge a ratio adjustment with a difference adjustment"
            raise ValidationError(
                message, context={"left": self.method.value, "right": other.method.value}
            )
        method = self.method if self.method.adjusts else other.method
        return AdjustmentSeries.of([*self.factors, *other.factors], method=method)

    def describe(self) -> dict[str, Any]:
        """Return the series as a JSON-ready mapping.

        Returns:
            The method, the fingerprint, the span and every factor.
        """
        span = self.span
        return {
            "method": self.method.value,
            "fingerprint": self.fingerprint(),
            "factors": len(self.factors),
            "first_effective": span[0].isoformat() if span else None,
            "last_effective": span[1].isoformat() if span else None,
            "detail": [factor.describe() for factor in self.factors],
        }


@dataclass(frozen=True, slots=True)
class AdjustedSeries:
    """A series together with the record of what has been applied to it.

    The type that makes double adjustment impossible. A bare
    :class:`~aqrp.domain.chunks.BarChunk` carries no memory of having been
    adjusted, so nothing prevents a pipeline from applying the same split twice;
    this carries the fingerprint of every series applied and refuses a repeat.

    Attributes:
        chunk: The bars, adjusted.
        applied: The series applied, in the order they were applied.

    Example:
        >>> import numpy as np
        >>> from datetime import UTC, datetime
        >>> from aqrp.domain.chunks import BarChunk
        >>> chunk = BarChunk.from_arrays(
        ...     np.array(["2026-01-01", "2026-12-01"], dtype="datetime64[ns]"),
        ...     [100.0, 60.0],
        ...     [100.0, 60.0],
        ...     [100.0, 60.0],
        ...     [100.0, 60.0],
        ...     [10.0, 10.0],
        ... )
        >>> split = AdjustmentSeries.of(
        ...     [
        ...         AdjustmentFactor(
        ...             datetime(2026, 6, 1, tzinfo=UTC),
        ...             price_ratio=0.5,
        ...             volume_ratio=2.0,
        ...             reason="2-for-1",
        ...         )
        ...     ],
        ...     method=AdjustmentMethod.BACKWARD_RATIO,
        ... )
        >>> adjusted = AdjustedSeries.raw(chunk).apply(split)
        >>> adjusted.chunk.close.tolist()
        [50.0, 60.0]
        >>> adjusted.unadjusted().close.tolist()
        [100.0, 60.0]
        >>> adjusted.apply(split)
        Traceback (most recent call last):
        ...
        aqrp.core.errors.DataIntegrityError: this adjustment has already been applied ...
    """

    chunk: BarChunk
    applied: tuple[AdjustmentSeries, ...] = ()

    @classmethod
    def raw(cls, chunk: BarChunk) -> AdjustedSeries:
        """Wrap an unadjusted series.

        Args:
            chunk: The bars as printed.

        Returns:
            A series with nothing applied.
        """
        return cls(chunk=chunk, applied=())

    @property
    def volume(self) -> NDArray[np.float64]:
        """Return the adjusted volumes."""
        return self.chunk.volume

    @property
    def is_adjusted(self) -> bool:
        """Return whether anything has been applied."""
        return bool(self.applied)

    def fingerprints(self) -> tuple[str, ...]:
        """Return the digest of every applied series, in application order.

        Returns:
            The digests. This is the record an audit reproduces from and the
            guard :meth:`apply` consults.
        """
        return tuple(series.fingerprint() for series in self.applied)

    def apply(self, series: AdjustmentSeries) -> AdjustedSeries:
        """Apply an adjustment series and record it.

        Args:
            series: The factors to apply.

        Returns:
            A new adjusted series. The input is unchanged - these are frozen
            values, and a pipeline that mutated its input would make an
            intermediate result depend on how far the pipeline had got.

        Raises:
            DataIntegrityError: If the same series has already been applied.
                This is the guard the module exists for: a split applied twice
                halves the history again and the result looks entirely ordinary.
        """
        digest = series.fingerprint()
        if digest in self.fingerprints():
            message = "this adjustment has already been applied to the series"
            raise DataIntegrityError(
                message,
                context={
                    "fingerprint": digest,
                    "method": series.method.value,
                    "factors": len(series),
                },
            )
        if not series:
            return AdjustedSeries(chunk=self.chunk, applied=(*self.applied, series))
        return AdjustedSeries(
            chunk=_apply_to_chunk(self.chunk, series),
            applied=(*self.applied, series),
        )

    def unadjusted(self) -> BarChunk:
        """Recover the printed series exactly.

        Returns:
            The bars as they were before anything was applied, obtained by
            inverting each applied series in reverse order.

        The completion criterion of Module 010 is that this round trip holds. It
        holds by construction rather than by luck: every factor's ratio is
        strictly positive, so ``(x - o) / r`` is always defined, and the
        composition is inverted in the order it was built.
        """
        recovered = self.chunk
        for series in reversed(self.applied):
            if series:
                recovered = _invert_chunk(recovered, series)
        return recovered

    def composed(self) -> AdjustmentSeries:
        """Return every applied series merged into one.

        Returns:
            The union, for a report that wants one list of corrections rather
            than the sequence of passes that produced them.

        Raises:
            ValidationError: If the applied series mix ratio and difference
                methods; see :meth:`AdjustmentSeries.merge`.
        """
        merged = AdjustmentSeries()
        for series in self.applied:
            merged = merged.merge(series)
        return merged

    def describe(self) -> dict[str, Any]:
        """Return the state as a JSON-ready mapping.

        Returns:
            How many bars, how many passes, and each pass's method and digest.
        """
        return {
            "bars": len(self.chunk),
            "passes": len(self.applied),
            "adjustments": [series.describe() for series in self.applied],
        }


def _apply_to_chunk(chunk: BarChunk, series: AdjustmentSeries) -> BarChunk:
    """Apply an adjustment series to every column of a chunk.

    Args:
        chunk: The bars.
        series: The factors.

    Returns:
        A new chunk. Timestamps are carried through untouched: an adjustment
        changes what a bar is worth, never when it happened.
    """
    ratio, offset, volume_ratio = series.coefficients(chunk.timestamps)
    return BarChunk(
        timestamps=chunk.timestamps,
        open=chunk.open * ratio + offset,
        high=chunk.high * ratio + offset,
        low=chunk.low * ratio + offset,
        close=chunk.close * ratio + offset,
        volume=chunk.volume * volume_ratio,
    )


def _invert_chunk(chunk: BarChunk, series: AdjustmentSeries) -> BarChunk:
    """Undo an adjustment series on every column of a chunk.

    Args:
        chunk: The adjusted bars.
        series: The factors that were applied.

    Returns:
        A new chunk holding the printed prices.
    """
    ratio, offset, volume_ratio = series.coefficients(chunk.timestamps)
    return BarChunk(
        timestamps=chunk.timestamps,
        open=(chunk.open - offset) / ratio,
        high=(chunk.high - offset) / ratio,
        low=(chunk.low - offset) / ratio,
        close=(chunk.close - offset) / ratio,
        volume=chunk.volume / volume_ratio,
    )


def adjust_prices(
    prices: Sequence[float] | NDArray[np.float64],
    timestamps: NDArray[np.datetime64],
    series: AdjustmentSeries,
) -> NDArray[np.float64]:
    """Adjust a bare price column.

    The escape hatch for a column that is not part of a
    :class:`~aqrp.domain.chunks.BarChunk` - a settlement series, a vendor's
    volume-weighted average price, a reference index.

    Args:
        prices: The printed prices.
        timestamps: Their instants, as ``datetime64[ns]``.
        series: The factors.

    Returns:
        The adjusted prices.

    Raises:
        ValidationError: If the two arrays differ in length. A misaligned
            adjustment shifts the correction by however many rows it is out, and
            every price in the series is then plausible and wrong.

    Example:
        >>> import numpy as np
        >>> from datetime import UTC, datetime
        >>> stamps = np.array(["2026-01-01", "2026-12-01"], dtype="datetime64[ns]")
        >>> series = AdjustmentSeries.of(
        ...     [AdjustmentFactor(datetime(2026, 6, 1, tzinfo=UTC), price_ratio=0.5)]
        ... )
        >>> adjust_prices([100.0, 60.0], stamps, series).tolist()
        [50.0, 60.0]
    """
    column = np.asarray(prices, dtype=np.float64)
    if column.shape[0] != timestamps.shape[0]:
        message = "prices and timestamps must have the same length"
        raise ValidationError(
            message,
            context={"prices": int(column.shape[0]), "timestamps": int(timestamps.shape[0])},
        )
    ratio, offset, _ = series.coefficients(timestamps)
    return column * ratio + offset
