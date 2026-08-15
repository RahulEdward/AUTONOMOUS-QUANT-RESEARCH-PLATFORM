"""Column-role inference.

A file has columns; the platform needs *roles* - which one is the timestamp,
which is the close, which is the volume. Vendors disagree about all of it:
MetaTrader writes ``<DATE>`` and ``<TICKVOL>``, TradingView writes ``time`` as a
Unix epoch, a broker export writes ``Fecha`` and ``Cierre``, and a hand-rolled
CSV writes ``t,o,h,l,c,v``.

This module maps any of those onto the platform's roles, by name where a name is
recognisable and by position where it is not.

**Why not a per-vendor configuration table.** It would need an entry for every
vendor and every one of their format revisions, it would be wrong the first time
a vendor renamed a column, and the failure would be silent - a missing
``volume`` column reads as a dataset with no volume rather than as a mapping
error. Inference plus an explicit override covers both the common case and the
one the platform has never seen.

**The rule: infer, then verify.** :class:`ColumnMapping` reports what it matched
and on what evidence. A mapping missing a required role is refused at
construction, so a misread file fails at the boundary rather than producing a
million bars with a zero close.
"""

from __future__ import annotations

import enum
import re
import unicodedata
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final

from aqrp.core.errors import ValidationError

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

__all__ = ["ColumnMapping", "ColumnRole", "infer_mapping", "normalise_header"]


class ColumnRole(enum.StrEnum):
    """What a column means to the platform.

    A closed set. A column matching none of these is carried through as an
    extra rather than discarded - a vendor's spread or open-interest column is
    worth keeping even when nothing reads it yet.
    """

    #: A combined date and time, or a date when :attr:`TIME` is also present.
    DATE = "date"
    #: A time of day, split from the date by some exports.
    TIME = "time"
    #: A single combined timestamp column - epoch seconds or an ISO string.
    TIMESTAMP = "timestamp"
    OPEN = "open"
    HIGH = "high"
    LOW = "low"
    CLOSE = "close"
    VOLUME = "volume"
    #: Tick volume, which MetaTrader reports when real volume is unavailable.
    TICK_VOLUME = "tick_volume"
    SPREAD = "spread"
    BID = "bid"
    ASK = "ask"
    SYMBOL = "symbol"
    OPEN_INTEREST = "open_interest"

    @property
    def is_price(self) -> bool:
        """Return whether this role holds a price."""
        return self in _PRICE_ROLES

    @property
    def is_temporal(self) -> bool:
        """Return whether this role contributes to the timestamp."""
        return self in (ColumnRole.DATE, ColumnRole.TIME, ColumnRole.TIMESTAMP)


_PRICE_ROLES: Final[frozenset[ColumnRole]] = frozenset(
    {
        ColumnRole.OPEN,
        ColumnRole.HIGH,
        ColumnRole.LOW,
        ColumnRole.CLOSE,
        ColumnRole.BID,
        ColumnRole.ASK,
    }
)

#: Roles a bar cannot be built without.
REQUIRED_ROLES: Final[tuple[ColumnRole, ...]] = (
    ColumnRole.OPEN,
    ColumnRole.HIGH,
    ColumnRole.LOW,
    ColumnRole.CLOSE,
)

#: Header spellings per role, checked after normalisation. Ordered longest-first
#: within each role at match time, so ``tickvol`` is not shadowed by ``vol``.
#:
#: Non-English entries are included for the languages that actually appear in
#: broker exports rather than as a gesture at completeness; each one here has
#: been seen in the wild.
_ALIASES: Final[dict[ColumnRole, tuple[str, ...]]] = {
    ColumnRole.TIMESTAMP: (
        "timestamp",
        "datetime",
        "date_time",
        "gmt_time",
        "utc",
        "epoch",
        "unixtime",
        "unix",
        "time_utc",
        "opentime",
        "open_time",
        "bartime",
        "ts",
    ),
    ColumnRole.DATE: ("date", "day", "dt", "fecha", "datum", "data", "d"),
    ColumnRole.TIME: ("time", "hour", "hora", "zeit", "t"),
    # ``eroeffnung`` is the same German word with the umlaut spelled out; which
    # of the two arrives depends on the exporting terminal's encoding rather
    # than on anything about the data, so both are listed.
    ColumnRole.OPEN: (
        "open",
        "opening",
        "o",
        "apertura",
        "eroffnung",
        "eroeffnung",
        "ouverture",
        "px_open",
    ),
    ColumnRole.HIGH: ("high", "max", "maximum", "h", "maximo", "hoch", "haut", "px_high"),
    ColumnRole.LOW: ("low", "min", "minimum", "l", "minimo", "tief", "bas", "px_low"),
    ColumnRole.CLOSE: (
        "close",
        "closing",
        "last",
        "price",
        "c",
        "cierre",
        "schluss",
        "cloture",
        "px_last",
        "adj_close",
        "adjusted_close",
    ),
    ColumnRole.TICK_VOLUME: ("tickvol", "tick_volume", "tickvolume", "ticks", "tick_count"),
    ColumnRole.VOLUME: (
        "volume",
        "vol",
        "realvolume",
        "real_volume",
        "quantity",
        "qty",
        "size",
        "v",
        "volumen",
        "turnover",
    ),
    ColumnRole.SPREAD: ("spread", "spr", "spread_points"),
    ColumnRole.BID: ("bid", "bidprice", "bid_price", "buy"),
    ColumnRole.ASK: ("ask", "askprice", "ask_price", "offer", "sell"),
    ColumnRole.SYMBOL: ("symbol", "ticker", "instrument", "pair", "sym", "security", "code"),
    ColumnRole.OPEN_INTEREST: ("openinterest", "open_interest", "oi"),
}

#: The order roles are matched in. Longer, more specific roles first, so that
#: ``tick_volume`` claims ``<TICKVOL>`` before ``volume`` can, and ``timestamp``
#: claims a combined column before ``date`` and ``time`` split it in two.
_MATCH_ORDER: Final[tuple[ColumnRole, ...]] = (
    ColumnRole.TIMESTAMP,
    ColumnRole.TICK_VOLUME,
    ColumnRole.OPEN_INTEREST,
    ColumnRole.DATE,
    ColumnRole.TIME,
    ColumnRole.OPEN,
    ColumnRole.HIGH,
    ColumnRole.LOW,
    ColumnRole.CLOSE,
    ColumnRole.VOLUME,
    ColumnRole.SPREAD,
    ColumnRole.BID,
    ColumnRole.ASK,
    ColumnRole.SYMBOL,
)

#: The layout a headerless OHLCV file is assumed to have. Universal enough that
#: assuming it is better than refusing, and reported as an assumption so a file
#: that does not follow it can be seen to have been misread.
_POSITIONAL: Final[tuple[ColumnRole, ...]] = (
    ColumnRole.TIMESTAMP,
    ColumnRole.OPEN,
    ColumnRole.HIGH,
    ColumnRole.LOW,
    ColumnRole.CLOSE,
    ColumnRole.VOLUME,
)

#: Headerless files that split date and time into two leading columns - the
#: MetaTrader and Dukascopy convention.
_POSITIONAL_SPLIT: Final[tuple[ColumnRole, ...]] = (
    ColumnRole.DATE,
    ColumnRole.TIME,
    ColumnRole.OPEN,
    ColumnRole.HIGH,
    ColumnRole.LOW,
    ColumnRole.CLOSE,
    ColumnRole.VOLUME,
)

_NON_ALPHANUMERIC = re.compile(r"[^a-z0-9]+")

#: Letters that NFKD leaves alone but that vendors spell out. ``ß`` has no
#: decomposition, so without this a German ``Schluß`` normalises to ``schlu``
#: and matches nothing.
_SPELLED_OUT: Final[tuple[tuple[str, str], ...]] = (("ß", "ss"),)


def normalise_header(name: str) -> str:
    """Reduce a header cell to a comparable key.

    Args:
        name: The raw header text.

    Returns:
        Lower-cased and accent-folded, with punctuation and whitespace
        collapsed to single underscores and the edges stripped.

    MetaTrader wraps its headers in angle brackets (``<TICKVOL>``); some
    exports use spaces, others dots; a European export writes ``Eröffnung`` in
    whatever encoding its terminal happened to use. Normalising once means the
    alias table holds one spelling per concept instead of five.

    Example:
        >>> normalise_header("<TICKVOL>")
        'tickvol'
        >>> normalise_header("Adj. Close ")
        'adj_close'
        >>> normalise_header("Eröffnung")
        'eroffnung'
        >>> normalise_header("Schluß")
        'schluss'
    """
    lowered = name.strip().lower()
    for letter, spelling in _SPELLED_OUT:
        lowered = lowered.replace(letter, spelling)
    decomposed = unicodedata.normalize("NFKD", lowered)
    folded = "".join(char for char in decomposed if not unicodedata.combining(char))
    return _NON_ALPHANUMERIC.sub("_", folded).strip("_")


@dataclass(frozen=True, slots=True)
class ColumnMapping:
    """Which source column fills each platform role.

    Attributes:
        roles: Role to zero-based column index.
        headers: The source headers, in order. Empty for a headerless file.
        extras: Columns that matched no role, by header, kept so a vendor's
            own fields survive into the bar's metadata rather than vanishing.
        inferred_positionally: Whether roles came from position rather than
            from names - the case most likely to be wrong, so it is reported.
        evidence: Why each role was assigned.

    Example:
        >>> mapping = infer_mapping(["Date", "Open", "High", "Low", "Close", "Volume"])
        >>> mapping.index(ColumnRole.CLOSE)
        4
        >>> mapping.has(ColumnRole.VOLUME)
        True
    """

    roles: dict[ColumnRole, int]
    headers: tuple[str, ...] = ()
    extras: dict[str, int] = field(default_factory=dict, compare=False)
    inferred_positionally: bool = False
    evidence: dict[str, str] = field(default_factory=dict, compare=False)

    def __post_init__(self) -> None:
        """Validate the mapping.

        Raises:
            ValidationError: If a required price role is missing, if two roles
                claim the same column, or if no temporal role was found. Each
                is a mapping failure that would otherwise surface as a million
                bars with a zero close.
        """
        missing = [role.value for role in REQUIRED_ROLES if role not in self.roles]
        if missing:
            message = "source is missing required OHLC columns"
            raise ValidationError(
                message, context={"missing": missing, "headers": list(self.headers)}
            )

        if not any(role.is_temporal for role in self.roles):
            message = "source has no timestamp, date or time column"
            raise ValidationError(message, context={"headers": list(self.headers)})

        indices = list(self.roles.values())
        if len(set(indices)) != len(indices):
            duplicated = sorted({i for i in indices if indices.count(i) > 1})
            message = "two roles claim the same column"
            raise ValidationError(
                message, context={"columns": duplicated, "headers": list(self.headers)}
            )

    @property
    def has_split_timestamp(self) -> bool:
        """Return whether the timestamp is spread across a date and a time column."""
        return ColumnRole.DATE in self.roles and ColumnRole.TIME in self.roles

    @property
    def volume_role(self) -> ColumnRole | None:
        """Return the role carrying volume, preferring real over tick volume.

        Returns:
            :attr:`ColumnRole.VOLUME` when present, otherwise
            :attr:`ColumnRole.TICK_VOLUME`, otherwise ``None``.

        Real volume is preferred because tick volume counts *quotes*, not
        traded size; on FX they differ by orders of magnitude, and silently
        using one where the other was meant makes every volume-weighted
        statistic wrong.
        """
        if ColumnRole.VOLUME in self.roles:
            return ColumnRole.VOLUME
        if ColumnRole.TICK_VOLUME in self.roles:
            return ColumnRole.TICK_VOLUME
        return None

    def has(self, role: ColumnRole) -> bool:
        """Return whether a role was matched.

        Args:
            role: The role to check.

        Returns:
            ``True`` when a column fills it.
        """
        return role in self.roles

    def index(self, role: ColumnRole) -> int:
        """Return the column index for a role.

        Args:
            role: The role to look up.

        Returns:
            The zero-based column index.

        Raises:
            ValidationError: If the role was not matched.
        """
        found = self.roles.get(role)
        if found is None:
            message = "role is not present in this source"
            raise ValidationError(
                message,
                context={"role": role.value, "present": sorted(r.value for r in self.roles)},
            )
        return found

    def optional_index(self, role: ColumnRole) -> int | None:
        """Return the column index for a role, or ``None``.

        Args:
            role: The role to look up.

        Returns:
            The index, or ``None`` when the role is absent.
        """
        return self.roles.get(role)

    def width(self) -> int:
        """Return the number of columns the mapping expects.

        Returns:
            One past the highest claimed index. A row shorter than this is
            truncated and must be rejected rather than padded.
        """
        claimed = [*self.roles.values(), *self.extras.values()]
        return max(claimed) + 1 if claimed else 0

    def describe(self) -> dict[str, Any]:
        """Return the mapping as a JSON-ready summary.

        Returns:
            Role assignments with their source headers, for the load report.
        """
        return {
            "roles": {
                role.value: {
                    "index": index,
                    "header": self.headers[index] if index < len(self.headers) else "",
                }
                for role, index in sorted(self.roles.items(), key=lambda item: item[1])
            },
            "extras": dict(self.extras),
            "inferred_positionally": self.inferred_positionally,
            "evidence": dict(self.evidence),
        }


def infer_mapping(
    headers: Sequence[str] | None,
    *,
    column_count: int = 0,
    overrides: Mapping[str, str] | None = None,
) -> ColumnMapping:
    """Work out which column fills each role.

    Args:
        headers: The source headers, or ``None`` for a headerless file.
        column_count: Number of columns, used when there are no headers.
        overrides: Explicit ``role -> header`` assignments that win over
            inference. The escape hatch for a source the aliases do not cover,
            and for the case where two columns could plausibly fill one role.

    Returns:
        The mapping.

    Raises:
        ValidationError: If required roles cannot be filled, or if an override
            names an unknown role or a header the source does not have.

    Example:
        >>> mapping = infer_mapping(
        ...     ["<DATE>", "<TIME>", "<OPEN>", "<HIGH>", "<LOW>", "<CLOSE>", "<TICKVOL>"]
        ... )
        >>> mapping.has_split_timestamp
        True
        >>> mapping.volume_role
        <ColumnRole.TICK_VOLUME: 'tick_volume'>
    """
    if not headers:
        return _positional_mapping(column_count)

    normalised = [normalise_header(header) for header in headers]
    roles: dict[ColumnRole, int] = {}
    evidence: dict[str, str] = {}
    claimed: set[int] = set()

    for role in _MATCH_ORDER:
        index = _match_role(role, normalised, claimed)
        if index is None:
            continue
        roles[role] = index
        claimed.add(index)
        evidence[role.value] = f"header {headers[index]!r} matched alias {normalised[index]!r}"

    _apply_overrides(roles, evidence, claimed, headers, normalised, overrides)
    _resolve_temporal(roles, evidence)

    extras = {headers[index]: index for index in range(len(headers)) if index not in claimed}

    return ColumnMapping(
        roles=roles,
        headers=tuple(headers),
        extras=extras,
        inferred_positionally=False,
        evidence=evidence,
    )


def _match_role(role: ColumnRole, normalised: Sequence[str], claimed: Iterable[int]) -> int | None:
    """Find the column filling one role.

    Args:
        role: The role to fill.
        normalised: Normalised headers.
        claimed: Indices already assigned.

    Returns:
        The column index, or ``None``.

    Exact matches are preferred over prefix matches, and among aliases the
    longest is tried first: ``open_interest`` must not be claimed by ``open``,
    and ``adj_close`` must reach ``close`` rather than being missed entirely.
    """
    taken = set(claimed)
    aliases = sorted(_ALIASES[role], key=len, reverse=True)

    for alias in aliases:
        for index, header in enumerate(normalised):
            if index not in taken and header == alias:
                return index

    # Prefix matching is a second pass, and only for aliases of three or more
    # characters: a one-letter alias like `o` matching by prefix would claim
    # `openinterest` for `open`.
    minimum_alias_length = 3
    for alias in aliases:
        if len(alias) < minimum_alias_length:
            continue
        for index, header in enumerate(normalised):
            if index not in taken and header.startswith(alias):
                return index
    return None


def _apply_overrides(
    roles: dict[ColumnRole, int],
    evidence: dict[str, str],
    claimed: set[int],
    headers: Sequence[str],
    normalised: Sequence[str],
    overrides: Mapping[str, str] | None,
) -> None:
    """Apply explicit role assignments over the inferred ones.

    Args:
        roles: Inferred roles, mutated in place.
        evidence: Evidence map, mutated in place.
        claimed: Claimed column indices, mutated in place.
        headers: Raw headers.
        normalised: Normalised headers.
        overrides: ``role -> header`` assignments.

    Raises:
        ValidationError: If a role name or a header is unknown. Refused rather
            than ignored: an override that silently does nothing is worse than
            no override, because the operator believes the problem is fixed.
    """
    if not overrides:
        return

    lookup = {name: index for index, name in enumerate(normalised)}
    for role_name, header_name in overrides.items():
        try:
            role = ColumnRole(role_name)
        except ValueError as error:
            message = "unknown column role in override"
            raise ValidationError(
                message,
                context={"role": role_name, "known": [r.value for r in ColumnRole]},
            ) from error

        index = lookup.get(normalise_header(header_name))
        if index is None:
            message = "override names a column the source does not have"
            raise ValidationError(
                message,
                context={"role": role_name, "column": header_name, "headers": list(headers)},
            )

        # Free the column from whatever inference gave it to, then assign.
        for existing, existing_index in list(roles.items()):
            if existing_index == index and existing is not role:
                del roles[existing]
                evidence.pop(existing.value, None)
        roles[role] = index
        claimed.add(index)
        evidence[role.value] = f"explicit override to column {header_name!r}"


def _resolve_temporal(roles: dict[ColumnRole, int], evidence: dict[str, str]) -> None:
    """Reconcile the date, time and timestamp roles.

    Args:
        roles: Matched roles, mutated in place.
        evidence: Evidence map, mutated in place.

    A file with a combined ``timestamp`` column has no use for a separate
    ``date``; a file with ``date`` and no ``time`` has a date that *is* the
    timestamp. Left unresolved, the decoder would have to re-derive this on
    every row.
    """
    has_timestamp = ColumnRole.TIMESTAMP in roles
    has_date = ColumnRole.DATE in roles
    has_time = ColumnRole.TIME in roles

    if has_timestamp and has_date and not has_time:
        del roles[ColumnRole.DATE]
        evidence[ColumnRole.DATE.value] = "dropped: a combined timestamp column is present"
        return

    if has_date and not has_time and not has_timestamp:
        roles[ColumnRole.TIMESTAMP] = roles.pop(ColumnRole.DATE)
        evidence[ColumnRole.TIMESTAMP.value] = (
            "promoted from the date column: no separate time column is present"
        )
        evidence.pop(ColumnRole.DATE.value, None)
        return

    if has_time and not has_date and not has_timestamp:
        # TradingView and several exchange APIs write a single column called
        # `time` holding a full epoch. A time-of-day column with no date beside
        # it cannot be a time of day - there would be nothing to attach it to.
        roles[ColumnRole.TIMESTAMP] = roles.pop(ColumnRole.TIME)
        evidence[ColumnRole.TIMESTAMP.value] = (
            "promoted from the time column: no date column is present, so it "
            "carries the whole instant"
        )
        evidence.pop(ColumnRole.TIME.value, None)


def _positional_mapping(column_count: int) -> ColumnMapping:
    """Build a mapping for a headerless file from column count alone.

    Args:
        column_count: How many columns the file has.

    Returns:
        The mapping.

    Raises:
        ValidationError: If there are too few columns to hold a bar.

    Seven or more columns are read as ``date, time, o, h, l, c, v`` - the
    MetaTrader and Dukascopy layout. Five or six are read as
    ``timestamp, o, h, l, c[, v]``. Nothing else can be guessed responsibly,
    and guessing further would produce a plausible-looking misread.
    """
    split_layout_columns = 7
    if column_count >= split_layout_columns:
        layout = _POSITIONAL_SPLIT
        reason = "headerless: assumed date, time, OHLCV by position"
    elif column_count >= len(REQUIRED_ROLES) + 1:
        layout = _POSITIONAL
        reason = "headerless: assumed timestamp, OHLC[V] by position"
    else:
        message = "headerless source has too few columns to hold a bar"
        raise ValidationError(
            message, context={"columns": column_count, "minimum": len(REQUIRED_ROLES) + 1}
        )

    roles = {role: index for index, role in enumerate(layout) if index < column_count}
    return ColumnMapping(
        roles=roles,
        headers=(),
        extras={},
        inferred_positionally=True,
        evidence={"layout": reason},
    )
