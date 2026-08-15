"""Per-candle session metadata, generated for a whole series at once.

The module that turns "which session is this bar in?" from a question asked ten
million times into one asked a few thousand times.

**Why this cannot be a loop.** A twenty-year one-minute series is about seven
million bars. Calling :meth:`~aqrp.sessions.engine.SessionEngine.state` on each
would be seven million dictionary lookups, timezone conversions and interval
comparisons - minutes of wall time, per session, per study. The same work
expressed as array operations is a handful of ``searchsorted`` calls over arrays
of a few thousand window boundaries, and finishes in well under a second.

**How it works.** For one session, the windows over a series' span form a
sorted, non-overlapping sequence of half-open intervals. ``searchsorted`` on the
opening instants gives, for every bar, the index of the last window that opened
at or before it; the bar is inside that window exactly when its timestamp is
below the window's close. Two vectorised operations for the whole series, and
exact - there is no bucketing and no approximation anywhere in it.

Local dates are computed the same way. The zone's daylight-saving transitions
over the span are a handful of instants; ``searchsorted`` against them gives
every bar its UTC offset, and adding it turns the timestamp into a local wall
clock whose calendar date can be read directly. Converting seven million
timestamps through :mod:`zoneinfo` one at a time is the cost this avoids.

Three products come out of the same machinery:

:func:`session_masks`
    One boolean array per session. The primitive everything else is built from,
    and what a filter needs directly.
:func:`session_labels`
    One label per bar, plus the arrays a report wants: minutes into the session,
    progress through it, and how long is left.
:func:`session_features`
    Named ``float64`` arrays ready for a feature pipeline - the shape the
    feature engineering module will consume.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any, Final

import numpy as np

from aqrp.core.errors import ValidationError
from aqrp.domain.chunks import TIMESTAMP_DTYPE
from aqrp.sessions.zones import dst_transitions, resolve_zone, utc_offset

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from numpy.typing import NDArray

    from aqrp.domain.chunks import BarChunk
    from aqrp.sessions.definitions import SessionWindow
    from aqrp.sessions.engine import SessionEngine

__all__ = [
    "CLOSED_LABEL",
    "SessionLabels",
    "local_dates",
    "session_features",
    "session_labels",
    "session_masks",
]

#: The label a bar outside every session carries. A real string rather than an
#: empty one, so a group-by has a visible bucket for it - bars nothing labelled
#: are the most useful diagnostic this module produces, and an empty label hides
#: them in every report that renders it.
CLOSED_LABEL: Final[str] = "closed"

#: Nanoseconds in a minute. The timestamp arrays are ``datetime64[ns]`` and are
#: worked in integer nanoseconds throughout.
_NANOSECONDS_PER_MINUTE: Final[int] = 60_000_000_000

#: Nanoseconds in a second, for converting offsets.
_NANOSECONDS_PER_SECOND: Final[int] = 1_000_000_000

#: The epoch every timestamp here is measured from.
_EPOCH: Final[datetime] = datetime(1970, 1, 1, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class SessionLabels:
    """Session metadata for a whole series, one entry per bar.

    Attributes:
        names: The primary session's name per bar, or :data:`CLOSED_LABEL`.
        active: Session name to membership mask, in catalogue order.
        minutes_into: Minutes elapsed since the primary session opened, ``-1``
            where none is active. A sentinel rather than ``nan`` because these
            arrays are frequently compared, and ``nan`` compares false with
            itself - which silently drops every closed bar from a filter written
            the obvious way.
        progress: How far through the primary session each bar lies, in
            ``[0, 1]``, ``-1`` where none is active.
        minutes_until_close: Minutes remaining in the primary session, ``-1``
            where none is active.
        is_open: Whether a tradable session contains the bar.
        session_count: How many windows of any kind contain the bar.

    Example:
        >>> import numpy as np
        >>> from aqrp.sessions.engine import SessionEngine
        >>> stamps = np.array(
        ...     ["2026-08-03T09:00", "2026-08-03T14:00", "2026-08-08T09:00"],
        ...     dtype="datetime64[ns]",
        ... )
        >>> labels = session_labels(stamps, SessionEngine.for_forex())
        >>> labels.names.tolist()
        ['london', 'london', 'closed']
        >>> labels.is_open.tolist()
        [True, True, False]
        >>> int(labels.minutes_into[0])
        120
    """

    names: NDArray[np.str_]
    active: Mapping[str, NDArray[np.bool_]]
    minutes_into: NDArray[np.float64]
    progress: NDArray[np.float64]
    minutes_until_close: NDArray[np.float64]
    is_open: NDArray[np.bool_]
    session_count: NDArray[np.int32]

    def __len__(self) -> int:
        """Return how many bars were labelled."""
        return int(self.names.shape[0])

    @property
    def unlabelled(self) -> int:
        """Return how many bars fell in no primary session."""
        return int(np.count_nonzero(self.names == CLOSED_LABEL))

    @property
    def coverage(self) -> float:
        """Return the fraction of bars a primary session contains."""
        total = len(self)
        return 0.0 if not total else (total - self.unlabelled) / total

    def mask(self, *names: str) -> NDArray[np.bool_]:
        """Return the bars inside any of the named sessions.

        Args:
            *names: The session names.

        Returns:
            One boolean per bar, true where any named session is active.

        Raises:
            ValidationError: If a name was not labelled. Silently returning all
                false for a typo would produce an empty study that looks like a
                result.
        """
        combined = np.zeros(len(self), dtype=bool)
        for name in names:
            if name not in self.active:
                message = "no such session in these labels"
                raise ValidationError(
                    message, context={"session": name, "available": sorted(self.active)}
                )
            combined |= self.active[name]
        return combined

    def counts(self) -> dict[str, int]:
        """Return how many bars each session contains, plus the closed bars.

        Returns:
            Session name to bar count, with :data:`CLOSED_LABEL` last.
        """
        tallied = {name: int(np.count_nonzero(mask)) for name, mask in self.active.items()}
        tallied[CLOSED_LABEL] = self.unlabelled
        return tallied

    def describe(self) -> dict[str, Any]:
        """Return a JSON-ready summary."""
        return {
            "bars": len(self),
            "coverage": round(self.coverage, 4),
            "unlabelled": self.unlabelled,
            "counts": self.counts(),
        }


@dataclass(slots=True)
class _PrimaryFold:
    """Running per-bar state while primary sessions are folded together.

    A bar can be inside several primary sessions - London and New York overlap
    for four hours every day. The narrower window wins, which is why the best
    duration seen so far is carried: the more specific statement is the more
    useful one, and choosing by iteration order would make a label depend on
    catalogue ordering.
    """

    labels: NDArray[np.object_]
    minutes_into: NDArray[np.float64]
    progress: NDArray[np.float64]
    minutes_until_close: NDArray[np.float64]
    best_duration: NDArray[np.float64]

    @classmethod
    def empty(cls, count: int) -> _PrimaryFold:
        """Return a fold over a series of a given length.

        Args:
            count: How many bars.

        Returns:
            The initialised state, every bar closed.
        """
        return cls(
            labels=np.full(count, CLOSED_LABEL, dtype=object),
            minutes_into=np.full(count, -1.0, dtype=np.float64),
            progress=np.full(count, -1.0, dtype=np.float64),
            minutes_until_close=np.full(count, -1.0, dtype=np.float64),
            best_duration=np.full(count, np.inf, dtype=np.float64),
        )

    def apply(self, name: str, epochs: NDArray[np.int64], located: _Located) -> None:
        """Fold one primary session's windows in.

        Args:
            name: The session name.
            epochs: Bar timestamps in epoch nanoseconds.
            located: Where each bar sits relative to this session's windows.
        """
        durations = (located.closes - located.opens).astype(np.float64)
        wins = located.mask & (durations < self.best_duration)
        if not np.any(wins):
            return
        elapsed = (epochs - located.opens).astype(np.float64)
        remaining = (located.closes - epochs).astype(np.float64)
        self.best_duration[wins] = durations[wins]
        self.labels[wins] = name
        self.minutes_into[wins] = elapsed[wins] / _NANOSECONDS_PER_MINUTE
        self.minutes_until_close[wins] = remaining[wins] / _NANOSECONDS_PER_MINUTE
        self.progress[wins] = np.clip(elapsed[wins] / durations[wins], 0.0, 1.0)


@dataclass(frozen=True, slots=True)
class _Located:
    """Where every bar sits relative to one session's windows.

    Attributes:
        mask: Whether the bar is inside a window.
        opens: The containing window's open, in epoch nanoseconds. Meaningless
            where ``mask`` is false, and never read there.
        closes: The containing window's close, likewise.
    """

    mask: NDArray[np.bool_]
    opens: NDArray[np.int64]
    closes: NDArray[np.int64]


def session_masks(
    timestamps: NDArray[np.datetime64],
    engine: SessionEngine,
    names: Iterable[str] | None = None,
) -> dict[str, NDArray[np.bool_]]:
    """Return one membership mask per session, over a whole series.

    Args:
        timestamps: Bar opening times as ``datetime64[ns]``, UTC, sorted.
        engine: The engine supplying the windows.
        names: Which sessions to compute; every session the engine knows when
            omitted.

    Returns:
        Session name to one boolean per bar, in the order requested.

    Raises:
        ValidationError: If the timestamps are not ``datetime64[ns]`` or are not
            sorted. Sorting is required because the algorithm is a binary search
            over window boundaries; an unsorted input would produce a mask that
            is wrong rather than one that fails.
        NotFoundError: If a named session is unknown to the engine.

    Example:
        >>> import numpy as np
        >>> from aqrp.sessions.engine import SessionEngine
        >>> stamps = np.arange(
        ...     np.datetime64("2026-08-03T00:00", "ns"),
        ...     np.datetime64("2026-08-04T00:00", "ns"),
        ...     np.timedelta64(1, "h"),
        ... )
        >>> masks = session_masks(stamps, SessionEngine.for_forex(), ["london", "tokyo"])
        >>> int(masks["london"].sum()), int(masks["tokyo"].sum())
        (9, 9)
    """
    epochs = _epoch_nanoseconds(timestamps)
    selected = list(engine.names()) if names is None else list(names)
    for name in selected:
        engine.definition(name)
    if not len(epochs):
        return {name: np.zeros(0, dtype=bool) for name in selected}

    start, end = _span(timestamps)
    return {
        name: _locate(epochs, engine.windows_between(start, end, [name])).mask for name in selected
    }


def session_labels(
    timestamps: NDArray[np.datetime64],
    engine: SessionEngine,
    names: Iterable[str] | None = None,
) -> SessionLabels:
    """Return the full session metadata for a series.

    The primary label is the *narrowest* active window of a primary kind, which
    matches :attr:`~aqrp.sessions.engine.SessionState.label` exactly. The two
    paths must agree: one builds features and the other explains a single bar in
    a report, and a disagreement between them would be invisible until someone
    compared a chart with a table.

    Args:
        timestamps: Bar opening times as ``datetime64[ns]``, UTC, sorted.
        engine: The engine supplying the windows.
        names: Which sessions to consider; every session the engine knows when
            omitted.

    Returns:
        The labels.

    Raises:
        ValidationError: If the timestamps are not ``datetime64[ns]`` or are not
            sorted.
        NotFoundError: If a named session is unknown to the engine.
    """
    epochs = _epoch_nanoseconds(timestamps)
    selected = list(engine.names()) if names is None else list(names)
    count = len(epochs)

    fold = _PrimaryFold.empty(count)
    active: dict[str, NDArray[np.bool_]] = {}
    is_open = np.zeros(count, dtype=bool)
    session_count = np.zeros(count, dtype=np.int32)

    if count:
        start, end = _span(timestamps)
        primary: list[tuple[str, _Located]] = []
        for name in selected:
            definition = engine.definition(name)
            located = _locate(epochs, engine.windows_between(start, end, [name]))
            active[name] = located.mask
            session_count += located.mask.astype(np.int32)
            if definition.session_type.is_tradable:
                is_open |= located.mask
            if definition.kind.is_primary:
                primary.append((name, located))
        # Folded in *name* order, not catalogue order. The fold keeps the first
        # window of the narrowest duration it sees, so iterating alphabetically
        # makes a tie resolve to the alphabetically first name - which is
        # exactly what the scalar path's `min((duration, name))` does. Iterating
        # in catalogue order instead would label an instant where London and New
        # York are both open with whichever the catalogue happened to list
        # first, and the two paths would disagree on four hours of every day.
        for name, located in sorted(primary, key=lambda item: item[0]):
            fold.apply(name, epochs, located)
    else:
        active = {name: np.zeros(0, dtype=bool) for name in selected}

    return SessionLabels(
        names=fold.labels.astype(np.str_),
        active=active,
        minutes_into=fold.minutes_into,
        progress=fold.progress,
        minutes_until_close=fold.minutes_until_close,
        is_open=is_open,
        session_count=session_count,
    )


def session_features(
    chunk: BarChunk,
    engine: SessionEngine,
    names: Iterable[str] | None = None,
) -> dict[str, NDArray[np.float64]]:
    """Return session-derived features for every bar, as named float arrays.

    The shape a feature pipeline consumes: every value is a ``float64`` array
    the same length as the series and every name is stable, because a feature
    whose column name changes between runs cannot be compared across them.

    Produced per session:

    ``in_<session>``
        ``1.0`` inside the session, ``0.0`` outside.

    Produced once:

    ``session_progress``
        How far through the primary session the bar lies; ``-1`` when closed.
    ``session_minutes_into`` / ``session_minutes_until_close``
        Elapsed and remaining minutes; ``-1`` when closed.
    ``session_count``
        How many windows of any kind contain the bar.
    ``is_open``
        ``1.0`` when a tradable session contains the bar.
    ``is_weekend`` / ``is_holiday`` / ``is_half_day``
        The reference calendar's classification of the bar's local date,
        computed per distinct date rather than per bar.

    Args:
        chunk: The series.
        engine: The engine supplying the windows.
        names: Which sessions to include; every session the engine knows when
            omitted.

    Returns:
        Feature name to array.

    Raises:
        ValidationError: If the series is not time-ordered.
        NotFoundError: If a named session is unknown to the engine.

    Example:
        >>> import numpy as np
        >>> from aqrp.domain.chunks import BarChunk
        >>> from aqrp.sessions.engine import SessionEngine
        >>> stamps = np.arange(
        ...     np.datetime64("2026-08-03T00:00", "ns"),
        ...     np.datetime64("2026-08-04T00:00", "ns"),
        ...     np.timedelta64(1, "h"),
        ... )
        >>> ones = np.ones(len(stamps))
        >>> chunk = BarChunk.from_arrays(stamps, ones, ones, ones, ones, ones)
        >>> features = session_features(chunk, SessionEngine.for_forex(), ["london"])
        >>> sorted(features)[:3]
        ['in_london', 'is_half_day', 'is_holiday']
        >>> float(features["in_london"].sum())
        9.0
    """
    labels = session_labels(chunk.timestamps, engine, names)
    features: dict[str, NDArray[np.float64]] = {
        f"in_{name}": mask.astype(np.float64) for name, mask in labels.active.items()
    }
    features["session_progress"] = labels.progress
    features["session_minutes_into"] = labels.minutes_into
    features["session_minutes_until_close"] = labels.minutes_until_close
    features["session_count"] = labels.session_count.astype(np.float64)
    features["is_open"] = labels.is_open.astype(np.float64)
    features.update(_calendar_features(chunk.timestamps, engine))
    return features


def local_dates(timestamps: NDArray[np.datetime64], zone: str) -> NDArray[np.datetime64]:
    """Return the local calendar date of every timestamp, vectorised.

    The zone's daylight-saving transitions over the series' span are a handful
    of instants. ``searchsorted`` against them gives each bar its UTC offset,
    and adding the offset turns the timestamp into a local wall clock whose date
    can be read by truncation. Exact, and independent of the series' length.

    Args:
        timestamps: Bar opening times as ``datetime64[ns]``, UTC, sorted.
        zone: The IANA zone or fixed offset to reckon in.

    Returns:
        One ``datetime64[D]`` per bar.

    Raises:
        ValidationError: If the timestamps are not ``datetime64[ns]`` or are not
            sorted, or the zone is unknown.

    Example:
        >>> import numpy as np
        >>> stamps = np.array(["2026-08-03T02:00", "2026-01-03T02:00"], dtype="datetime64[ns]")
        >>> local_dates(np.sort(stamps), "America/New_York").astype(str).tolist()
        ['2026-01-02', '2026-08-02']
    """
    epochs = _epoch_nanoseconds(timestamps)
    if not len(epochs):
        return np.zeros(0, dtype="datetime64[D]")

    resolved = resolve_zone(zone)
    first = _to_datetime(timestamps[0])
    last = _to_datetime(timestamps[-1])
    boundaries: list[int] = []
    offsets: list[int] = [int(utc_offset(resolved, first).total_seconds())]
    for year in range(first.year, last.year + 1):
        for transition in dst_transitions(resolved, year):
            boundaries.append(_epoch(transition.at))
            offsets.append(int(transition.after.total_seconds()))

    seconds = np.array(offsets, dtype=np.int64)
    index = (
        np.searchsorted(np.array(boundaries, dtype=np.int64), epochs, side="right")
        if boundaries
        else np.zeros(len(epochs), dtype=np.intp)
    )
    shifted = epochs + seconds[index] * _NANOSECONDS_PER_SECOND
    return shifted.astype(TIMESTAMP_DTYPE).astype("datetime64[D]")


def _calendar_features(
    timestamps: NDArray[np.datetime64], engine: SessionEngine
) -> dict[str, NDArray[np.float64]]:
    """Return the day-classification features for a series.

    Args:
        timestamps: Bar opening times, UTC.
        engine: The engine whose reference calendar classifies the dates.

    Returns:
        ``is_weekend``, ``is_holiday`` and ``is_half_day``, each ``0.0`` or
        ``1.0`` per bar. Every value is zero when no session in the catalogue
        names a calendar: an unclassifiable day is reported as ordinary rather
        than guessed at.
    """
    count = len(timestamps)
    weekend = np.zeros(count, dtype=np.float64)
    holiday = np.zeros(count, dtype=np.float64)
    half_day = np.zeros(count, dtype=np.float64)
    calendar = engine.reference_calendar()
    if calendar is None or not count:
        return {"is_weekend": weekend, "is_holiday": holiday, "is_half_day": half_day}

    days = local_dates(timestamps, calendar.timezone)
    distinct, inverse = np.unique(days, return_inverse=True)
    for position, value in enumerate(distinct):
        day = date.fromisoformat(str(value))
        selected = inverse == position
        weekend[selected] = float(calendar.is_weekend(day))
        holiday[selected] = float(calendar.is_holiday(day))
        half_day[selected] = float(calendar.is_half_day(day))
    return {"is_weekend": weekend, "is_holiday": holiday, "is_half_day": half_day}


def _epoch_nanoseconds(timestamps: NDArray[np.datetime64]) -> NDArray[np.int64]:
    """Return timestamps as epoch nanoseconds, checking dtype and ordering.

    Args:
        timestamps: The array.

    Returns:
        The integer view.

    Raises:
        ValidationError: If the dtype is wrong or the array is not sorted.
    """
    if timestamps.dtype != np.dtype(TIMESTAMP_DTYPE):
        message = "session labelling requires datetime64[ns] timestamps"
        raise ValidationError(message, context={"dtype": str(timestamps.dtype)})
    epochs: NDArray[np.int64] = timestamps.astype("int64")
    if len(epochs) > 1 and not bool(np.all(epochs[1:] >= epochs[:-1])):
        message = "session labelling requires time-ordered timestamps"
        raise ValidationError(message, context={"bars": len(epochs)})
    return epochs


def _span(timestamps: NDArray[np.datetime64]) -> tuple[datetime, datetime]:
    """Return the aware UTC instants a series spans, inclusive of its last bar.

    Args:
        timestamps: Bar opening times, sorted and non-empty.

    Returns:
        First and last instant. The last is nudged forward so that the half-open
        window search includes a window opening exactly on the final bar.
    """
    return _to_datetime(timestamps[0]), _to_datetime(timestamps[-1]) + timedelta(microseconds=1)


def _to_datetime(value: np.datetime64) -> datetime:
    """Convert one ``datetime64`` scalar to an aware UTC datetime.

    Args:
        value: The scalar.

    Returns:
        The instant, in UTC.
    """
    nanoseconds = int(value.astype(TIMESTAMP_DTYPE).astype("int64"))
    return _EPOCH + timedelta(microseconds=nanoseconds / 1_000)


def _epoch(moment: datetime) -> int:
    """Return an aware datetime as epoch nanoseconds.

    Computed from a :class:`~datetime.timedelta` rather than from
    :meth:`~datetime.datetime.timestamp`, which returns a float: at present-day
    magnitudes a ``float64`` resolves to about 250 nanoseconds, which is enough
    to put a bar on the wrong side of a session boundary.

    Args:
        moment: The instant.

    Returns:
        Nanoseconds since the epoch.
    """
    delta = moment - _EPOCH
    seconds = delta.days * 86_400 + delta.seconds
    return seconds * _NANOSECONDS_PER_SECOND + delta.microseconds * 1_000


def _locate(epochs: NDArray[np.int64], windows: Sequence[SessionWindow]) -> _Located:
    """Locate every bar relative to one session's windows, vectorised.

    Args:
        epochs: Bar timestamps in epoch nanoseconds.
        windows: The session's windows, ordered by opening instant. Windows of
            one definition never overlap, which is what makes a single
            ``searchsorted`` sufficient.

    Returns:
        The membership mask and the containing window's bounds per bar.
    """
    count = len(epochs)
    if not windows:
        zeros = np.zeros(count, dtype=np.int64)
        return _Located(mask=np.zeros(count, dtype=bool), opens=zeros, closes=zeros.copy())

    opens = np.array([_epoch(window.opens_at) for window in windows], dtype=np.int64)
    closes = np.array([_epoch(window.closes_at) for window in windows], dtype=np.int64)
    # `right` so a bar exactly on an open belongs to that window, matching the
    # half-open convention SessionWindow.contains uses.
    position = np.searchsorted(opens, epochs, side="right") - 1
    inside = position >= 0
    clamped = np.clip(position, 0, len(windows) - 1)
    bar_opens = opens[clamped]
    bar_closes = closes[clamped]
    return _Located(
        mask=inside & (epochs >= bar_opens) & (epochs < bar_closes),
        opens=bar_opens,
        closes=bar_closes,
    )
