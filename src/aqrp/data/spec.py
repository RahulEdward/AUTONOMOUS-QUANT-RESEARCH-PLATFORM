"""The resolved description of a source.

Sniffing produces guesses; a :class:`LoadSpec` is the *decision*. It records
which file, in which format, with which dialect, which column mapping and which
timestamp format - and where each of those came from.

Two reasons this is a value rather than a pile of parameters:

**It is the cache key.** Two loads of the same file with different specs are
different loads, and a cache keyed on the path alone would serve one when the
other was asked for. The fingerprint covers everything that affects the output.

**It is auditable.** A dataset loaded a year ago and a dataset loaded today are
comparable only if it is knowable that they were read the same way. A spec
serialises to JSON, is stored with the dataset, and can be replayed exactly.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from aqrp.core.errors import ValidationError
from aqrp.data.columns import ColumnMapping, infer_mapping
from aqrp.data.detection import SourceDialect, SourceFormat, detect_dialect
from aqrp.data.readers.columnar import read_schema
from aqrp.data.readers.delimited import column_values, sample_rows
from aqrp.data.readers.relational import table_columns
from aqrp.data.timestamps import TimestampFormat, infer_timestamp_format
from aqrp.utils.hashing import hash_text

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["LoadSpec", "resolve_spec"]

#: Prefix of the one assumption every load makes. Recorded for audit, excluded
#: from the warnings an operator is asked to read.
_BENIGN = "source timezone was not declared"

#: Rows sampled to infer the mapping and the timestamp format. Twenty is enough
#: to settle a day/month ambiguity in most files and cheap on any source.
_SAMPLE_ROWS = 20


@dataclass(frozen=True, slots=True)
class LoadSpec:
    r"""Everything needed to read one source, and where it came from.

    Attributes:
        path: The source file.
        dialect: How to decode it.
        mapping: Which column fills each role.
        timestamp_format: How to parse its timestamps.
        symbol: The instrument, when known.
        timeframe: The bar interval as a canonical string, when known.
        provider: Who supplied the data.
        table: For a relational source, which table.
        dsn: For PostgreSQL, the connection string.
        assumptions: Decisions taken without evidence. Non-empty means the load
            proceeded on a guess, and every one is worth an operator's eye.

    Example:
        >>> import tempfile
        >>> from pathlib import Path
        >>> with tempfile.TemporaryDirectory() as tmp:
        ...     path = Path(tmp) / "eurusd_h1.csv"
        ...     _ = path.write_text(
        ...         "Date,Open,High,Low,Close,Volume\\n"
        ...         "2026-08-03 00:00,1.085,1.087,1.084,1.086,120\\n",
        ...         encoding="utf-8",
        ...     )
        ...     spec = resolve_spec(path)
        ...     spec.symbol, spec.timeframe
        ('EURUSD', '1h')
    """

    path: Path
    dialect: SourceDialect
    mapping: ColumnMapping
    timestamp_format: TimestampFormat
    symbol: str = ""
    timeframe: str = ""
    provider: str = ""
    table: str = ""
    dsn: str = ""
    assumptions: tuple[str, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict, compare=False)

    def __post_init__(self) -> None:
        """Validate the spec.

        Raises:
            ValidationError: If a relational source has no table, since there
                is nothing to read without one.
        """
        relational = self.dialect.source_format in (SourceFormat.SQLITE, SourceFormat.POSTGRES)
        if relational and not self.table:
            message = "a relational source needs a table name"
            raise ValidationError(
                message, context={"path": str(self.path), "format": self.dialect.source_format}
            )

    @property
    def concerns(self) -> tuple[str, ...]:
        """Return the assumptions that could produce a wrong answer.

        Returns:
            The subset of :attr:`assumptions` worth interrupting someone about.

        Every assumption is recorded so a load is auditable, but most loads
        make the same benign one - "no timezone was declared, UTC assumed" is
        the documented default and is true of nearly every file. Escalating it
        to a warning would make the warning list fire on every load, and a
        signal that always fires is not a signal.

        What remains is the set that changes the *data*: an ambiguous date
        order, a positional column mapping, a dialect the sniffer was unsure
        of.
        """
        return tuple(
            assumption for assumption in self.assumptions if not assumption.startswith(_BENIGN)
        )

    @property
    def is_confident(self) -> bool:
        """Return whether the spec was resolved without a doubtful guess.

        Returns:
            ``True`` when the dialect is confident and the timestamp format is
            unambiguous. A load that is not confident should be reviewed before
            its output is trusted - which is a decision for the caller, since
            an operator who knows the vendor can confirm it in a second.
        """
        return self.dialect.is_confident and not self.timestamp_format.ambiguous

    def fingerprint(self) -> str:
        """Return a digest of everything that affects the read.

        Returns:
            A short hex digest. Covers the dialect, the mapping and the
            timestamp format, so re-reading the same file with a corrected
            decimal separator produces a different key - which is what stops
            the cache from serving the earlier, wrong result.
        """
        parts = [
            str(self.path.resolve()),
            self.dialect.source_format,
            self.dialect.compression,
            self.dialect.encoding,
            self.dialect.delimiter,
            self.dialect.decimal,
            self.dialect.thousands,
            str(self.dialect.header_row),
            self.timestamp_format.pattern,
            self.timestamp_format.epoch_unit,
            self.timestamp_format.time_pattern,
            self.timestamp_format.timezone_name,
            self.table,
            *(f"{role.value}={index}" for role, index in sorted(self.mapping.roles.items())),
        ]
        return hash_text("|".join(parts))[:24]

    def with_overrides(self, **changes: Any) -> LoadSpec:
        """Return a copy with fields replaced.

        Args:
            **changes: Fields to change.

        Returns:
            A new spec. Immutable so a spec handed to several readers - which
            happens on a parallel load - cannot be narrowed by one of them.
        """
        return replace(self, **changes)

    def describe(self) -> dict[str, Any]:
        """Return the spec as a JSON-ready mapping.

        Returns:
            Every decision with its evidence, for the load report and for
            storage beside the dataset.
        """
        return {
            "path": str(self.path),
            "fingerprint": self.fingerprint(),
            "symbol": self.symbol,
            "timeframe": self.timeframe,
            "provider": self.provider,
            "table": self.table,
            "confident": self.is_confident,
            "assumptions": list(self.assumptions),
            "dialect": self.dialect.describe(),
            "mapping": self.mapping.describe(),
            "timestamp": self.timestamp_format.describe(),
        }


def resolve_spec(  # noqa: PLR0913 - each argument is one independent override
    path: Path | str,
    *,
    symbol: str = "",
    timeframe: str = "",
    provider: str = "",
    source_timezone: str = "",
    table: str = "",
    dsn: str = "",
    column_overrides: Mapping[str, str] | None = None,
    dialect: SourceDialect | None = None,
) -> LoadSpec:
    """Work out how to read a source, end to end.

    Args:
        path: The file.
        symbol: The instrument; inferred from the file name when omitted.
        timeframe: The bar interval; inferred from the file name when omitted.
        provider: Who supplied the data.
        source_timezone: The zone the source's naive timestamps are in.
        table: For a relational source, which table to read.
        dsn: For PostgreSQL, the connection string.
        column_overrides: Explicit ``role -> column`` assignments.
        dialect: A pre-resolved dialect, skipping detection.

    Returns:
        The resolved spec.

    Raises:
        ValidationError: If the source cannot be understood - an unreadable
            file, a missing OHLC column, an unparseable timestamp.

    Every inference is recorded in ``assumptions`` when it was a guess rather
    than a deduction, so a spec that reads plausibly and is wrong can be seen
    to have been a guess.
    """
    source = Path(path)
    resolved_dialect = dialect or detect_dialect(source)
    assumptions: list[str] = []

    if not resolved_dialect.is_confident and resolved_dialect.is_text:
        assumptions.append(
            f"dialect confidence is {resolved_dialect.confidence:.2f}; "
            f"{resolved_dialect.evidence.get('delimiter', 'delimiter uncertain')}"
        )

    headers, rows = _sample(source, resolved_dialect, table)
    # `infer_mapping` works on headers alone and cannot name the file it came
    # from. An operator loading two hundred sources needs to know *which* one
    # has no close column, so the path is attached here rather than left to be
    # inferred from a stack trace.
    try:
        mapping = infer_mapping(
            headers or None,
            column_count=len(rows[0]) if rows else 0,
            overrides=column_overrides,
        )
    except ValidationError as error:
        raise ValidationError(
            error.message, context={"path": str(source), **error.context}
        ) from error
    if mapping.inferred_positionally:
        assumptions.append("source has no header; column roles were assigned by position")

    timestamp_format = _resolve_timestamps(mapping, rows, source_timezone)
    if timestamp_format.ambiguous:
        assumptions.append(
            "day and month order could not be determined from the sample; "
            "supply the source timezone and confirm the date order"
        )
    if not source_timezone and not timestamp_format.is_epoch:
        assumptions.append("source timezone was not declared; UTC assumed")

    inferred_symbol, inferred_timeframe = _from_filename(source)
    return LoadSpec(
        path=source,
        dialect=resolved_dialect,
        mapping=mapping,
        timestamp_format=timestamp_format,
        symbol=symbol or inferred_symbol,
        timeframe=timeframe or inferred_timeframe,
        provider=provider,
        table=table,
        dsn=dsn,
        assumptions=tuple(assumptions),
    )


def _sample(path: Path, dialect: SourceDialect, table: str) -> tuple[list[str], list[list[str]]]:
    """Read a source's headers and a few data rows.

    Args:
        path: The file.
        dialect: How to decode it.
        table: For a relational source, which table.

    Returns:
        A ``(headers, rows)`` pair. Columnar and relational sources declare
        their columns, so no rows are sampled for them: the timestamp format
        comes from the column's *type*, not from parsing its text.

    Raises:
        ValidationError: If the source cannot be sampled.
    """
    if dialect.is_columnar:
        return read_schema(path, dialect.source_format), []
    if dialect.source_format == SourceFormat.SQLITE:
        return table_columns(path, table), []
    if dialect.source_format == SourceFormat.POSTGRES:
        message = "a postgresql spec must be given its columns explicitly"
        raise ValidationError(
            message,
            context={"table": table, "remedy": "pass column_overrides naming each role"},
        )
    return sample_rows(path, dialect, count=_SAMPLE_ROWS)


def _resolve_timestamps(
    mapping: ColumnMapping, rows: list[list[str]], source_timezone: str
) -> TimestampFormat:
    """Infer how a source writes its timestamps.

    Args:
        mapping: The resolved column mapping.
        rows: Sampled data rows, empty for a self-describing source.
        source_timezone: The declared zone.

    Returns:
        The format.

    Raises:
        ValidationError: If no format parses the sample.

    A source with no sampled rows - Parquet, Feather, SQLite - carries typed
    timestamps, so the reader converts them directly. The epoch format returned
    here is a placeholder that the columnar and relational readers never
    consult; it exists so a spec always has one and no caller needs a
    conditional.
    """
    from aqrp.data.columns import ColumnRole  # noqa: PLC0415 - cycle break

    if not rows:
        from aqrp.data.timestamps import EpochUnit, resolve_timezone  # noqa: PLC0415 - cycle break

        tzinfo, name, reason = resolve_timezone(source_timezone)
        return TimestampFormat(
            epoch_unit=EpochUnit.SECONDS,
            tzinfo=tzinfo,
            timezone_name=name,
            evidence={
                "format": "source declares its own timestamp type; no text parsing needed",
                "timezone": reason,
            },
        )

    stamp_index = mapping.optional_index(ColumnRole.TIMESTAMP)
    if stamp_index is None:
        stamp_index = mapping.index(ColumnRole.DATE)
    time_index = mapping.optional_index(ColumnRole.TIME)

    return infer_timestamp_format(
        column_values(rows, stamp_index),
        time_samples=column_values(rows, time_index) if time_index is not None else (),
        source_timezone=source_timezone,
    )


def _from_filename(path: Path) -> tuple[str, str]:
    """Guess a symbol and timeframe from a file name.

    Args:
        path: The source.

    Returns:
        A ``(symbol, timeframe)`` pair, either possibly empty.

    Vendors encode both in the name - ``EURUSD_M5_2020.csv``,
    ``XAUUSD-H1.parquet``, ``btcusdt_1m.feather``. Guessing is worthwhile
    because the alternative is a caller typing them for every file in a
    directory of four hundred; a wrong guess is corrected by passing them
    explicitly, and both are recorded in the spec either way.

    Example:
        >>> _from_filename(Path("XAUUSD_M5_201608010105_202606292255.csv"))
        ('XAUUSD', '5m')
    """
    stem = path.stem
    # A gzip member keeps its own extension in the stem: `bars.csv.gz` -> `bars.csv`.
    stem = Path(stem).stem if Path(stem).suffix else stem

    tokens = [token for token in stem.replace("-", "_").replace(".", "_").split("_") if token]
    symbol = ""
    timeframe = ""

    for token in tokens:
        upper = token.upper()
        if not timeframe and (canonical := _timeframe_token(upper)):
            timeframe = canonical
            continue
        minimum_symbol_length = 3
        if (
            not symbol
            and len(upper) >= minimum_symbol_length
            and upper.isalnum()
            and not upper.isdigit()
        ):
            symbol = upper

    return symbol, timeframe


def _timeframe_token(token: str) -> str:
    """Translate a vendor timeframe token into the platform's spelling.

    Args:
        token: An upper-cased file-name token.

    Returns:
        The canonical timeframe, or an empty string.

    MetaTrader writes ``M5``, ``H1``, ``D1``; TradingView writes ``5``,
    ``60``, ``1D``; others write ``5min`` or ``1h``. All of them mean the same
    interval, and the platform has one spelling for it.
    """
    known = {
        "M1": "1m", "M5": "5m", "M15": "15m", "M30": "30m",
        "H1": "1h", "H4": "4h", "D1": "1d", "W1": "1w", "MN1": "1mo",
        "1MIN": "1m", "5MIN": "5m", "15MIN": "15m", "30MIN": "30m",
        "1H": "1h", "4H": "4h", "1D": "1d", "1W": "1w", "1MO": "1mo",
        "DAILY": "1d", "WEEKLY": "1w", "MONTHLY": "1mo", "TICK": "1s",
    }  # fmt: skip
    return known.get(token, "")
