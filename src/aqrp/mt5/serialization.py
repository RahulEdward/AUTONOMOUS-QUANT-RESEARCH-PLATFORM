"""The canonical form of an MT5 record, and the one place time is converted.

Two halves.

**Field helpers.** Thin readers over a stored document, near-twins of their
counterparts in :mod:`aqrp.monitoring` and :mod:`aqrp.benchmarking` and kept
separate for the same reason those two are kept separate from each other: they
raise :class:`~aqrp.mt5.errors.MT5SpecError`, so a caller catching a connectivity
failure does not have to also catch a monitoring one. ``canonical_json`` and
``hash_value`` are Module 002's and are not reimplemented here.

**Time.** This is the module the platform's hardest MT5 rule lives in, and it is
worth stating plainly.

    *A broker timestamp is never silently rewritten.*

MetaTrader hands out integers. What an integer means - seconds or milliseconds,
and in whose clock - is a property of the terminal and the broker, not something
this code may assume. A great many brokers run their server clock at UTC+2 or
UTC+3 with daylight saving, and none of them say so in the data. Reading such an
integer as UTC shifts an entire history by hours and produces not one malformed
record.

So the conversion is a **declared, recorded transformation**:
:class:`MT5TimeBase` says what the raw value is and what offset the server clock
carries, :meth:`MT5TimeBase.resolve` applies exactly that and nothing else, and
every record that carries a converted instant also carries the raw integer it
came from - while the batch it belongs to carries the :class:`MT5TimeBase` that
converted it, inside its provenance and inside its fingerprint. A reader who
disagrees with the declared offset can recompute from the raw value; a reader
given only a ``datetime`` cannot.

**The default is not a guess.** When a caller declares no offset, instants
resolve in UTC - but the declaration records that nothing was declared:
:attr:`MT5TimeBase.is_declared` is ``False`` and the serialised form writes
:data:`SERVER_TIME_UNKNOWN` rather than ``0``. That is what lets a later reader
tell a stated fact from an inherited assumption, which a zero could not.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any, Final

from aqrp.mt5.enums import MT5TimeSourceKind
from aqrp.mt5.errors import MT5SpecError

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = [
    "MT5_SCHEMA_VERSION",
    "SERVER_TIME_UNKNOWN",
    "SUPPORTED_SCHEMA_VERSIONS",
    "MT5TimeBase",
    "field_bool",
    "field_documents",
    "field_int",
    "field_mapping",
    "field_number",
    "field_str",
    "field_tuple",
    "read_schema_version",
    "require_text",
    "sorted_mapping",
    "stamp",
    "timestamp_from_text",
    "timestamp_to_text",
]

#: The schema version stamped on every serialised MT5 document.
MT5_SCHEMA_VERSION: Final[str] = "1.0.0"

#: Every schema version this build can read. One entry today; the tuple exists so
#: adding a version is an edit to data rather than to logic.
SUPPORTED_SCHEMA_VERSIONS: Final[tuple[str, ...]] = (MT5_SCHEMA_VERSION,)

#: The sentinel for "the caller did not tell us the server's UTC offset". Not
#: zero: zero is a claim, and this is the absence of one.
SERVER_TIME_UNKNOWN: Final[str] = "unknown"

#: The largest server offset this layer will accept, in minutes. Fourteen hours
#: is the widest real civil offset; anything beyond it is a units mistake rather
#: than a timezone.
_MAX_OFFSET_MINUTES: Final[int] = 14 * 60


@dataclass(frozen=True, slots=True, kw_only=True)
class MT5TimeBase:
    """How a broker's raw time value becomes an instant, declared explicitly.

    Attributes:
        source_kind: What the raw value is - epoch seconds, epoch milliseconds,
            or an instant that arrived already resolved.
        server_utc_offset_minutes: The server clock's offset from UTC, as the
            caller declares it. ``None`` means *undeclared*, which is recorded as
            such and never silently read as zero.
        server_timezone_label: The broker's own name for its clock, if it states
            one - "EET", "Europe/Athens", "GMT+3". Free text, recorded verbatim,
            never parsed into behaviour: broker labels are not IANA identifiers
            and treating them as such is how an hour goes missing twice a year.
        note: Anything the caller wants on the record about where the offset came
            from - a broker document, an observed comparison, a support ticket.

    Raises:
        MT5SpecError: If the declared offset is not a whole number of minutes
            within the range real civil offsets occupy.

    Example:
        >>> base = MT5TimeBase(server_utc_offset_minutes=180, server_timezone_label="EET")
        >>> base.resolve(1_754_179_200).isoformat()
        '2025-08-03T03:00:00+03:00'
        >>> base.is_declared
        True
        >>> MT5TimeBase().is_declared
        False
    """

    source_kind: MT5TimeSourceKind = MT5TimeSourceKind.EPOCH_SECONDS
    server_utc_offset_minutes: int | None = None
    server_timezone_label: str = ""
    note: str = ""

    def __post_init__(self) -> None:
        """Refuse an offset that cannot be a real server clock.

        Raises:
            MT5SpecError: If the offset is outside plus or minus fourteen hours,
                which in practice means somebody supplied seconds or hours where
                minutes were asked for.
        """
        offset = self.server_utc_offset_minutes
        if offset is not None and abs(offset) > _MAX_OFFSET_MINUTES:
            message = "declared MT5 server offset is not a possible civil offset"
            raise MT5SpecError(
                message,
                context={"offset_minutes": offset, "limit_minutes": _MAX_OFFSET_MINUTES},
            )
        object.__setattr__(self, "server_timezone_label", self.server_timezone_label.strip())
        object.__setattr__(self, "note", self.note.strip())

    @property
    def is_declared(self) -> bool:
        """Return whether the caller stated the server's offset.

        Returns:
            ``True`` when an offset was supplied. ``False`` means every instant
            resolved through this base is UTC *by assumption*, and every record
            carrying one says so.
        """
        return self.server_utc_offset_minutes is not None

    @property
    def tzinfo(self) -> timezone:
        """Return the timezone instants are resolved into.

        Returns:
            The declared fixed offset, or UTC when nothing was declared. The
            caller is told which of the two it is by :attr:`is_declared`, never
            by inspecting the returned object.
        """
        if self.server_utc_offset_minutes is None:
            return UTC
        return timezone(timedelta(minutes=self.server_utc_offset_minutes))

    def resolve(self, raw: int | float) -> datetime:
        """Convert one raw broker value into an instant under this declaration.

        Args:
            raw: The broker's own number, exactly as it was delivered.

        Returns:
            The instant, carrying the declared offset - or UTC when none was
            declared. The raw value is not consumed: every record that stores a
            resolved instant stores this argument beside it.

        Raises:
            MT5SpecError: If the source kind is ``RESOLVED_INSTANT``, which by
                definition has no raw number to convert, or if the value is out
                of range for a Unix timestamp.
        """
        if self.source_kind is MT5TimeSourceKind.RESOLVED_INSTANT:
            message = "a resolved-instant time base has no raw value to convert"
            raise MT5SpecError(message, context={"raw": raw})
        seconds = raw / 1000.0 if self.source_kind is MT5TimeSourceKind.EPOCH_MILLISECONDS else raw
        try:
            return datetime.fromtimestamp(seconds, tz=self.tzinfo)
        except (OverflowError, OSError, ValueError) as exc:
            message = "raw MT5 time value is not a representable instant"
            raise MT5SpecError(
                message, context={"raw": raw, "source_kind": str(self.source_kind)}
            ) from exc

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical mapping for this declaration.

        Returns:
            The declaration, with an undeclared offset rendered as
            :data:`SERVER_TIME_UNKNOWN` rather than as ``0`` or as an absent key,
            so a reader cannot mistake silence for a claim of UTC.
        """
        offset = self.server_utc_offset_minutes
        return {
            "source_kind": str(self.source_kind),
            "server_utc_offset_minutes": SERVER_TIME_UNKNOWN if offset is None else offset,
            "server_timezone_label": self.server_timezone_label,
            "note": self.note,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> MT5TimeBase:
        """Rebuild a declaration from its canonical mapping.

        Args:
            payload: The mapping produced by :meth:`to_dict`.

        Returns:
            The declaration.

        Raises:
            MT5SpecError: If the source kind is not one this build knows, or the
                offset is neither the unknown sentinel nor a whole number.
        """
        kind_text = field_str(payload, "source_kind", default=str(MT5TimeSourceKind.EPOCH_SECONDS))
        try:
            kind = MT5TimeSourceKind(kind_text)
        except ValueError as exc:
            message = "unknown MT5 time source kind"
            raise MT5SpecError(message, context={"found": kind_text}) from exc
        raw_offset = payload.get("server_utc_offset_minutes", SERVER_TIME_UNKNOWN)
        offset: int | None
        if raw_offset in (SERVER_TIME_UNKNOWN, None):
            offset = None
        elif isinstance(raw_offset, bool) or not isinstance(raw_offset, (int, float)):
            message = "MT5 server offset must be minutes or the unknown sentinel"
            raise MT5SpecError(message, context={"found": repr(raw_offset)})
        else:
            offset = int(raw_offset)
        return cls(
            source_kind=kind,
            server_utc_offset_minutes=offset,
            server_timezone_label=field_str(payload, "server_timezone_label"),
            note=field_str(payload, "note"),
        )


def stamp(payload: dict[str, Any]) -> dict[str, Any]:
    """Stamp a canonical payload with the schema version.

    Args:
        payload: The record's canonical fields.

    Returns:
        The same mapping with ``schema_version`` set, so no MT5 record can be
        written without one.
    """
    return {**payload, "schema_version": MT5_SCHEMA_VERSION}


def read_schema_version(payload: Mapping[str, Any], *, record: str) -> str:
    """Return the schema version of a stored document, refusing unknown ones.

    Args:
        payload: The document.
        record: The record kind, for the error message.

    Returns:
        The version string.

    Raises:
        MT5SpecError: If the version is absent or unsupported. Refused rather
            than coerced: reading a future document under today's rules produces
            records that are subtly wrong and look perfectly normal.
    """
    version = str(payload.get("schema_version", ""))
    if version not in SUPPORTED_SCHEMA_VERSIONS:
        message = "MT5 schema version is not supported by this build"
        raise MT5SpecError(
            message,
            context={
                "record": record,
                "found": version or "<absent>",
                "supported": list(SUPPORTED_SCHEMA_VERSIONS),
            },
        )
    return version


def require_text(value: str, *, field: str, subject: str) -> str:
    """Return a non-empty string, refusing one that is blank.

    Args:
        value: The candidate.
        field: The field name, for the error message.
        subject: What is being built, for the error message.

    Returns:
        The value with surrounding whitespace removed.

    Raises:
        MT5SpecError: If nothing remains after stripping. A request with no
            symbol is a request to a terminal that will answer about something
            else.

    Example:
        >>> require_text("  EURUSD ", field="symbol", subject="a market data request")
        'EURUSD'
    """
    stripped = value.strip()
    if not stripped:
        message = f"{subject} requires a non-empty {field}"
        raise MT5SpecError(message, context={"field": field, "subject": subject})
    return stripped


def sorted_mapping(value: Mapping[str, Any]) -> dict[str, Any]:
    """Return a mapping with its keys in sorted order.

    Args:
        value: Any string-keyed mapping.

    Returns:
        A plain ``dict`` in sorted key order, so two structurally equal mappings
        serialise to identical bytes whatever order they were built in - which is
        what makes a request fingerprint reproducible across processes.
    """
    return {str(key): value[key] for key in sorted(value)}


def field_str(payload: Mapping[str, Any], key: str, *, default: str = "") -> str:
    """Read a string field out of a stored document.

    Args:
        payload: The document.
        key: The field name.
        default: Value used when the field is absent.

    Returns:
        The value as text.
    """
    raw = payload.get(key, default)
    return default if raw is None else str(raw)


def field_bool(payload: Mapping[str, Any], key: str, *, default: bool = False) -> bool:
    """Read a boolean field out of a stored document.

    Args:
        payload: The document.
        key: The field name.
        default: Value used when the field is absent.

    Returns:
        The flag.

    Raises:
        MT5SpecError: If the value is present and is not a boolean. Not coerced:
            a truthy string is how ``"false"`` becomes ``True``.
    """
    if key not in payload or payload[key] is None:
        return default
    raw = payload[key]
    if not isinstance(raw, bool):
        message = "an MT5 boolean field must be a boolean"
        raise MT5SpecError(message, context={"field": key, "found": type(raw).__name__})
    return raw


def field_int(payload: Mapping[str, Any], key: str) -> int | None:
    """Read an optional integer field out of a stored document.

    Args:
        payload: The document.
        key: The field name.

    Returns:
        The integer, or ``None`` when the key is absent or explicitly null.
        ``None`` is preserved and never becomes zero - a ticket of ``0`` is a
        ticket the broker never issued.

    Raises:
        MT5SpecError: If the value is present and is not an integer.
    """
    raw = payload.get(key)
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, int):
        message = "an MT5 integer field must be an integer"
        raise MT5SpecError(message, context={"field": key, "found": type(raw).__name__})
    return raw


def field_number(payload: Mapping[str, Any], key: str) -> float | None:
    """Read an optional numeric field out of a stored document.

    Args:
        payload: The document.
        key: The field name.

    Returns:
        The number, or ``None`` when the key is absent or explicitly null.
        ``None`` is preserved and never becomes zero.

    Raises:
        MT5SpecError: If the value is present and is not a number.
    """
    raw = payload.get(key)
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        message = "an MT5 numeric field must be a number"
        raise MT5SpecError(message, context={"field": key, "found": type(raw).__name__})
    return float(raw)


def field_tuple(payload: Mapping[str, Any], key: str) -> tuple[str, ...]:
    """Read a list of strings whose order is meaningful.

    Order-preserving and not de-duplicated: a sequence in this package is a
    sequence something arrived in, and sorting it would rewrite what happened.

    Args:
        payload: The document.
        key: The field name.

    Returns:
        The values in the recorded order.

    Raises:
        MT5SpecError: If the value is present and is not a list of strings.
    """
    raw = payload.get(key, [])
    if not isinstance(raw, list) or not all(isinstance(entry, str) for entry in raw):
        message = "an MT5 string sequence must be a list of strings"
        raise MT5SpecError(message, context={"field": key, "found": type(raw).__name__})
    return tuple(raw)


def field_mapping(payload: Mapping[str, Any], key: str) -> dict[str, Any]:
    """Read a nested mapping out of a stored document.

    Args:
        payload: The document.
        key: The field name.

    Returns:
        The mapping, or an empty one when the key is absent.

    Raises:
        MT5SpecError: If the value is present and is not a mapping.
    """
    raw = payload.get(key, {})
    if not isinstance(raw, dict):
        message = "an MT5 nested field must be a mapping"
        raise MT5SpecError(message, context={"field": key, "found": type(raw).__name__})
    return dict(raw)


def field_documents(payload: Mapping[str, Any], key: str) -> list[Mapping[str, Any]]:
    """Read a list of nested documents out of a stored document.

    Args:
        payload: The document.
        key: The field name.

    Returns:
        The entries in order, or an empty list when the key is absent.

    Raises:
        MT5SpecError: If the value is present and is not a list of mappings.
    """
    raw = payload.get(key, [])
    if not isinstance(raw, list) or not all(isinstance(entry, dict) for entry in raw):
        message = "an MT5 record's nested entries must be a list of documents"
        raise MT5SpecError(message, context={"field": key, "found": type(raw).__name__})
    return list(raw)


def timestamp_to_text(moment: datetime) -> str:
    """Render an instant as ISO-8601 text **without moving it**.

    Args:
        moment: The instant. A naive one is read as UTC rather than refused,
            because it reaches here only from a document somebody else wrote.

    Returns:
        The ISO-8601 text, preserving whatever offset the instant carries.

    Note:
        This is the deliberate difference from every other serialiser in the
        platform, which renders in UTC. A broker timestamp is rendered in the
        broker's own offset because that is the value the broker stated, and
        converting it here would be exactly the silent rewrite guarantee 8
        forbids. Callers wanting UTC convert explicitly and record that they did.
    """
    return (moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)).isoformat()


def timestamp_from_text(text: str, *, field: str = "timestamp") -> datetime:
    """Parse ISO-8601 text back into an instant, preserving its offset.

    Args:
        text: The ISO-8601 text.
        field: The field name, for the error message.

    Returns:
        The instant, carrying the offset the text stated. A text with no offset
        is read as UTC.

    Raises:
        MT5SpecError: If the text is not ISO-8601.
    """
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        message = "an MT5 timestamp field must be ISO-8601 text"
        raise MT5SpecError(message, context={"field": field, "found": text}) from exc
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)
