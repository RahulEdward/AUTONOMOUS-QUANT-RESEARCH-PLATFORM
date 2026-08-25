"""When a claim holds, when it was seen, and when its source was published.

§13 of the revised contract asks for validity intervals and then makes the real
demand: **do not confuse knowledge creation time, source time, observation time
and validity time.** They are four different instants and conflating any two of
them produces an archive that answers "was this true in March?" with a date
somebody happened to type a record on.

This module keeps three of the four and deliberately does not keep the fourth.

*Validity time* - ``valid_from`` and ``valid_until`` - is the interval over which
the claim is asserted to hold. "Overnight gaps exceeded the daily range on this
instrument between 2018 and 2021."

*Observation time* - ``observed_from`` and ``observed_until`` - is the window of
data the claim was read out of. Frequently narrower than the validity interval,
and the gap between the two is exactly the extrapolation the author is making. An
archive that stored only one of them cannot show a reader that gap, which is the
single most useful thing it could show them.

*Source time* - ``source_published_at`` - is when whatever is being cited was
published. A 2011 paper's claim about 2008 markets has all three instants
different, and a reader needs all three.

*Creation time* is **not here.** It already lives on
:attr:`~aqrp.knowledge.item.KnowledgeVersion.created_at`, where it has always been
metadata and never identity. Copying it into this record would give the archive
two answers to one question and no rule for which wins.

**Nothing in this record is identity-bearing on its own.** A
:class:`TemporalValidity` reaches an identifier only through the content it is
serialised into, so a claim restated with a corrected validity interval is a new
version of the claim - which is what §11 requires - rather than an edit to the
stored one.

**Open ends are open, not guessed.** ``None`` means the author did not state a
bound, and :meth:`covers` treats an unstated bound as unbounded on that side. It
does not substitute the current time, the source date or anything else: a claim
with no stated end has no stated end, and inventing one would be the archive
deciding when somebody's finding expired.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aqrp.knowledge.errors import KnowledgeSpecError
from aqrp.knowledge.serialization import (
    stamp,
    timestamp_from_text,
    timestamp_to_text,
)

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime

__all__ = ["TemporalValidity"]


@dataclass(frozen=True, slots=True, kw_only=True)
class TemporalValidity:
    """The three time windows a claim can carry, each stated or absent.

    Attributes:
        valid_from: First instant the claim is asserted to hold. ``None`` for
            "no stated start".
        valid_until: First instant it is asserted *not* to hold. The interval is
            half-open - ``[valid_from, valid_until)`` - so two consecutive claims
            can abut without overlapping by one instant, which closed intervals
            cannot do without an arbitrary tie-break.
        observed_from: Start of the data window the claim was read out of.
        observed_until: End of that window, half-open on the same rule.
        source_published_at: When the cited source was published.

    Raises:
        KnowledgeSpecError: If either interval ends before it starts.

    Example:
        >>> from datetime import UTC, datetime
        >>> window = TemporalValidity(
        ...     valid_from=datetime(2018, 1, 1, tzinfo=UTC),
        ...     valid_until=datetime(2021, 1, 1, tzinfo=UTC),
        ... )
        >>> window.covers(datetime(2019, 6, 1, tzinfo=UTC))
        True
        >>> window.covers(datetime(2021, 1, 1, tzinfo=UTC))
        False
        >>> window.is_bounded
        True
    """

    valid_from: datetime | None = None
    valid_until: datetime | None = None
    observed_from: datetime | None = None
    observed_until: datetime | None = None
    source_published_at: datetime | None = None

    def __post_init__(self) -> None:
        """Refuse an interval that runs backwards.

        Raises:
            KnowledgeSpecError: If ``valid_until`` precedes ``valid_from``, or
                ``observed_until`` precedes ``observed_from``. Refused rather than
                swapped: an interval typed backwards is a mistake somebody made,
                and silently reversing it stores a window nobody wrote while
                destroying the evidence that anything went wrong.
        """
        self._check_order(self.valid_from, self.valid_until, label="validity")
        self._check_order(self.observed_from, self.observed_until, label="observation")

    @staticmethod
    def _check_order(start: datetime | None, end: datetime | None, *, label: str) -> None:
        """Refuse a backwards interval.

        Args:
            start: The lower bound, or ``None``.
            end: The upper bound, or ``None``.
            label: Which interval this is, for the error message.

        Raises:
            KnowledgeSpecError: If both bounds are stated and the end precedes the
                start.
        """
        if start is None or end is None:
            return
        if end < start:
            message = f"a {label} interval ends before it begins"
            raise KnowledgeSpecError(
                message,
                context={
                    "interval": label,
                    "start": timestamp_to_text(start),
                    "end": timestamp_to_text(end),
                },
            )

    @property
    def is_bounded(self) -> bool:
        """Return whether the validity interval has both ends stated.

        Returns:
            ``True`` only when ``valid_from`` and ``valid_until`` are both
            present. A reader deciding whether a claim can be applied to today
            needs to know the difference between "asserted to hold indefinitely"
            and "nobody said".

        Example:
            >>> TemporalValidity().is_bounded
            False
        """
        return self.valid_from is not None and self.valid_until is not None

    @property
    def is_stated(self) -> bool:
        """Return whether any of the three windows was given at all.

        Returns:
            ``True`` if any field is set. An entirely empty record is the honest
            representation of a claim whose author said nothing about time, and it
            is distinguishable from one that stated a window.

        Example:
            >>> TemporalValidity().is_stated
            False
        """
        return any(
            value is not None
            for value in (
                self.valid_from,
                self.valid_until,
                self.observed_from,
                self.observed_until,
                self.source_published_at,
            )
        )

    def covers(self, moment: datetime) -> bool:
        """Return whether the claim is asserted to hold at an instant.

        Args:
            moment: The instant to test.

        Returns:
            Whether ``moment`` falls in ``[valid_from, valid_until)``, with an
            unstated bound treated as unbounded on that side. A record with
            neither bound covers every instant, which is the correct reading of
            "the author stated no limit" and is not the same as the author having
            stated that it always holds - the difference is visible in
            :attr:`is_bounded`.

            **No clock is read here.** The instant is the caller's, so two
            processes asking the same question of the same record get the same
            answer, today and in five years.

        Example:
            >>> from datetime import UTC, datetime
            >>> TemporalValidity().covers(datetime(1999, 1, 1, tzinfo=UTC))
            True
            >>> open_ended = TemporalValidity(valid_from=datetime(2020, 1, 1, tzinfo=UTC))
            >>> open_ended.covers(datetime(2019, 1, 1, tzinfo=UTC))
            False
            >>> open_ended.covers(datetime(2030, 1, 1, tzinfo=UTC))
            True
        """
        if self.valid_from is not None and moment < self.valid_from:
            return False
        return not (self.valid_until is not None and moment >= self.valid_until)

    def to_dict(self) -> dict[str, Any]:
        """Return the record as a canonical JSON-ready mapping.

        Returns:
            Only the fields that were stated, each as ISO-8601 UTC text. Absent
            fields are absent rather than ``null``, so the serialised form of "the
            author said nothing about time" is an empty record and fingerprints as
            one.
        """
        payload: dict[str, Any] = {}
        for key, value in (
            ("valid_from", self.valid_from),
            ("valid_until", self.valid_until),
            ("observed_from", self.observed_from),
            ("observed_until", self.observed_until),
            ("source_published_at", self.source_published_at),
        ):
            if value is not None:
                payload[key] = timestamp_to_text(value)
        return payload

    def describe(self) -> dict[str, Any]:
        """Return the record as a JSON-ready mapping, schema stamped.

        Returns:
            :meth:`to_dict` with the schema version and the two derived flags, for
            a reader rather than for a digest.
        """
        return stamp({**self.to_dict(), "bounded": self.is_bounded, "stated": self.is_stated})

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> TemporalValidity:
        """Rebuild a record from its canonical mapping.

        Args:
            payload: A mapping produced by :meth:`to_dict`.

        Returns:
            The record. An absent key becomes ``None``, which round-trips exactly.

        Raises:
            KnowledgeSpecError: If a stated timestamp is not ISO-8601, or the
                rebuilt intervals run backwards.

        Example:
            >>> from datetime import UTC, datetime
            >>> original = TemporalValidity(valid_from=datetime(2020, 1, 1, tzinfo=UTC))
            >>> TemporalValidity.from_dict(original.to_dict()) == original
            True
        """
        return cls(
            valid_from=_moment(payload, "valid_from"),
            valid_until=_moment(payload, "valid_until"),
            observed_from=_moment(payload, "observed_from"),
            observed_until=_moment(payload, "observed_until"),
            source_published_at=_moment(payload, "source_published_at"),
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        if not self.is_stated:
            return "no stated validity"
        start = timestamp_to_text(self.valid_from) if self.valid_from else "-inf"
        end = timestamp_to_text(self.valid_until) if self.valid_until else "+inf"
        return f"[{start}, {end})"


def _moment(payload: Mapping[str, Any], key: str) -> datetime | None:
    """Read one optional timestamp out of a serialised record.

    Args:
        payload: The mapping.
        key: The field name.

    Returns:
        The instant, or ``None`` when the key is absent or empty.

    Raises:
        KnowledgeSpecError: If the value is present and is not ISO-8601 text.
    """
    text = str(payload.get(key, ""))
    if not text:
        return None
    return timestamp_from_text(text, field=key)
