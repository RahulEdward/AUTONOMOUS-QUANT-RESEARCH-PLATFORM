"""Source sniffing: what kind of file is this, and how do I read it?

A vendor hands you a file. Nobody tells you it is semicolon-separated, encoded
UTF-16 with a BOM, uses a comma as the decimal mark, has two header rows and
writes dates as ``03.08.2026``. This module works that out by looking, because
the alternative - a configuration entry per vendor - is a file nobody updates
and a silent misread when a vendor changes their export.

Everything here is **evidence-based and reversible**. Each decision is returned
with what it was inferred from, so a wrong guess can be seen rather than
debugged, and every one can be overridden explicitly.

**The rule that governs the whole module: guess, but never guess silently.** A
:class:`SourceDialect` records a confidence and the reason for every field. A
loader that cannot reach reasonable confidence refuses rather than proceeding on
a coin flip, because a misread decimal separator turns 1.085 into 1085 and every
downstream number is wrong in a way that looks plausible.
"""

from __future__ import annotations

import gzip
import io
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from aqrp.core.errors import ValidationError

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

__all__ = [
    "Compression",
    "SourceDialect",
    "SourceFormat",
    "detect_compression",
    "detect_dialect",
    "detect_encoding",
    "detect_format",
    "open_text",
]

#: Bytes read when sniffing. Enough for several rows of any realistic export,
#: small enough that probing a 40 GB file costs one page.
_SAMPLE_BYTES: Final[int] = 64 * 1024

#: Candidate field separators, most likely first. Tab precedes semicolon
#: because MetaTrader and most terminal exports are tab-separated, and a
#: semicolon file almost always also contains commas as decimal marks - which
#: the decimal detector resolves.
_DELIMITERS: Final[tuple[str, ...]] = ("\t", ",", ";", "|")

#: Magic bytes identifying a binary container. Checked before any text
#: heuristic, because a Parquet file sniffed as text produces convincing
#: nonsense.
_MAGIC: Final[tuple[tuple[bytes, str], ...]] = (
    (b"PAR1", "parquet"),
    (b"ARROW1", "feather"),
    (b"SQLite format 3\x00", "sqlite"),
    (b"PK\x03\x04", "zip"),
    (b"\x1f\x8b", "gzip"),
)

#: Byte-order marks and the encoding each implies.
_BOMS: Final[tuple[tuple[bytes, str], ...]] = (
    (b"\xef\xbb\xbf", "utf-8-sig"),
    (b"\xff\xfe\x00\x00", "utf-32-le"),
    (b"\x00\x00\xfe\xff", "utf-32-be"),
    (b"\xff\xfe", "utf-16-le"),
    (b"\xfe\xff", "utf-16-be"),
)

#: Encodings tried, in order, when there is no BOM. UTF-8 first because it is
#: correct far more often than anything else; the two single-byte fallbacks
#: never fail to decode, so they are last and cp1252 precedes latin-1 because
#: it maps the smart quotes and dashes that appear in vendor headers.
_FALLBACK_ENCODINGS: Final[tuple[str, ...]] = ("utf-8", "cp1252", "latin-1")

#: A cell that is a number in *some* convention. Used to distinguish a header
#: row from a data row, and to decide the decimal mark.
_NUMERIC = re.compile(r"^[+-]?[\d\s.,']*\d[\d\s.,']*$")

#: Minimum share of a sample's rows that must agree on a field count before a
#: delimiter is accepted. Below this the file is probably not delimited at all.
_CONSISTENCY_THRESHOLD: Final[float] = 0.8

#: Below this, a dialect is a coin flip rather than an inference and the
#: loader refuses. See `SourceDialect.is_confident`.
_CONFIDENCE_FLOOR: Final[float] = 0.6

#: A delimited row must yield at least this many fields to be a row at all.
_MINIMUM_FIELDS: Final[int] = 2

#: Trailing bytes dropped before an encoding trial, in case the sample cut a
#: multi-byte character in half.
_ENCODING_TRIAL_MARGIN: Final[int] = 4

#: Digits a thousands separator groups. `1,234` is one thousand; `1,23`
#: cannot be, which is what makes the count decisive.
_THOUSANDS_GROUP: Final[int] = 3


class SourceFormat:
    """The formats the loader can read.

    A plain namespace of string constants rather than an enum: format names are
    also file extensions and configuration values, and a string keeps the three
    spellings identical.
    """

    CSV = "csv"
    PARQUET = "parquet"
    FEATHER = "feather"
    SQLITE = "sqlite"
    POSTGRES = "postgres"
    JSON_LINES = "jsonl"
    UNKNOWN = "unknown"

    #: Every format that is a delimited text file underneath. MetaTrader and
    #: TradingView exports are CSV with particular column names, which the
    #: column mapper recognises - they are not separate *formats*, and treating
    #: them as such would mean a third reader with the same bugs.
    TEXT: Final[frozenset[str]] = frozenset({CSV, JSON_LINES})

    #: Every format read through Arrow.
    COLUMNAR: Final[frozenset[str]] = frozenset({PARQUET, FEATHER})

    ALL: Final[tuple[str, ...]] = (CSV, PARQUET, FEATHER, SQLITE, POSTGRES, JSON_LINES)


class Compression:
    """Container formats the loader transparently unwraps."""

    NONE = "none"
    GZIP = "gzip"
    ZIP = "zip"

    ALL: Final[tuple[str, ...]] = (NONE, GZIP, ZIP)


@dataclass(frozen=True, slots=True)
class SourceDialect:
    """Everything needed to turn a file's bytes into rows.

    Attributes:
        source_format: One of :class:`SourceFormat`'s constants.
        compression: The container, if any.
        encoding: Text codec. Meaningless for columnar formats.
        delimiter: Field separator for delimited text.
        decimal: Decimal mark - ``.`` or ``,``.
        thousands: Digit-group separator, or empty when there is none.
        quote_char: Quoting character.
        header_row: Zero-based index of the header row, or ``None`` when the
            file has no header.
        skip_rows: Rows to discard before the header - the preamble some
            terminals write above their own column names.
        line_terminator: Detected line ending, for reporting.
        member: Name of the member inside a ZIP archive.
        confidence: How sure the sniffer is, in ``[0, 1]``.
        evidence: Why each decision was made, keyed by field name.

    Example:
        >>> dialect = SourceDialect(source_format=SourceFormat.CSV, delimiter=",")
        >>> dialect.is_text
        True
        >>> dialect.describe()["delimiter"]
        ','
    """

    source_format: str = SourceFormat.UNKNOWN
    compression: str = Compression.NONE
    encoding: str = "utf-8"
    delimiter: str = ","
    decimal: str = "."
    thousands: str = ""
    quote_char: str = '"'
    header_row: int | None = 0
    skip_rows: int = 0
    line_terminator: str = "\n"
    member: str = ""
    confidence: float = 0.0
    evidence: dict[str, str] = field(default_factory=dict, compare=False)

    def __post_init__(self) -> None:
        """Validate the dialect.

        Raises:
            ValidationError: If the decimal and thousands marks are the same
                character, which would make every grouped number ambiguous, or
                if the format is not one the loader knows.
        """
        if self.thousands and self.thousands == self.decimal:
            message = "decimal and thousands separators cannot be the same character"
            raise ValidationError(message, context={"separator": self.decimal})
        known = {*SourceFormat.ALL, SourceFormat.UNKNOWN}
        if self.source_format not in known:
            message = "unknown source format"
            raise ValidationError(
                message, context={"format": self.source_format, "known": sorted(known)}
            )

    @property
    def is_text(self) -> bool:
        """Return whether this source is delimited or line-oriented text."""
        return self.source_format in SourceFormat.TEXT

    @property
    def is_columnar(self) -> bool:
        """Return whether this source is read through Arrow."""
        return self.source_format in SourceFormat.COLUMNAR

    @property
    def is_confident(self) -> bool:
        """Return whether the sniffer reached usable confidence.

        Returns:
            ``True`` at or above 0.6. Below that a loader should refuse rather
            than proceed: a misread decimal separator turns 1.085 into 1085,
            and every number downstream is then wrong in a way that looks
            entirely plausible.
        """
        return self.confidence >= _CONFIDENCE_FLOOR

    def describe(self) -> dict[str, Any]:
        """Return the dialect as a JSON-ready mapping.

        Returns:
            Every field plus the evidence, for the load report.
        """
        return {
            "format": self.source_format,
            "compression": self.compression,
            "encoding": self.encoding,
            "delimiter": self.delimiter,
            "decimal": self.decimal,
            "thousands": self.thousands,
            "header_row": self.header_row,
            "skip_rows": self.skip_rows,
            "member": self.member,
            "confidence": round(self.confidence, 3),
            "evidence": dict(self.evidence),
        }


def detect_compression(path: Path) -> str:
    """Return the container format wrapping a file.

    Args:
        path: The file to inspect.

    Returns:
        One of :class:`Compression`'s constants.

    Raises:
        ValidationError: If the file does not exist.

    Detected from magic bytes, not from the extension. A ``.csv`` that is
    really a gzip stream is common enough - a vendor compresses in place and
    forgets to rename - that trusting the extension would be a recurring
    support burden.
    """
    head = _read_head(path, 16)
    for magic, name in _MAGIC:
        if head.startswith(magic) and name in (Compression.GZIP, Compression.ZIP):
            return name
    return Compression.NONE


def detect_format(path: Path) -> tuple[str, str]:
    """Return the format and compression of a file.

    Args:
        path: The file to inspect.

    Returns:
        A ``(format, compression)`` pair.

    Raises:
        ValidationError: If the file does not exist or is empty.

    Magic bytes first, extension second, content heuristic last. A file whose
    extension and content disagree is read according to its *content*, because
    the content is what will actually be parsed.
    """
    head = _read_head(path, 64)
    if not head:
        message = "source file is empty"
        raise ValidationError(message, context={"path": str(path)})

    for magic, name in _MAGIC:
        if head.startswith(magic):
            if name == Compression.ZIP:
                return _format_inside_zip(path), Compression.ZIP
            if name == Compression.GZIP:
                return _format_inside_gzip(path), Compression.GZIP
            return name, Compression.NONE

    return _format_from_text(path, Compression.NONE), Compression.NONE


def detect_encoding(data: bytes) -> tuple[str, str]:
    """Return the text encoding of a byte sample.

    Args:
        data: A sample from the head of the file.

    Returns:
        A ``(encoding, reason)`` pair.

    A BOM is decisive. Without one, each candidate is tried in turn and the
    first that decodes the sample cleanly wins. ``latin-1`` decodes any byte
    sequence, so it is last and always succeeds - which is the honest outcome
    for a file whose encoding genuinely cannot be determined, and is why the
    reason is returned alongside.
    """
    for bom, encoding in _BOMS:
        if data.startswith(bom):
            return encoding, f"byte-order mark {bom.hex()}"

    for encoding in _FALLBACK_ENCODINGS:
        try:
            # Trailing bytes may be a truncated multi-byte character, so the
            # last few are dropped rather than failing an otherwise valid file.
            data[: len(data) - _ENCODING_TRIAL_MARGIN].decode(encoding)
        except UnicodeDecodeError:
            continue
        return encoding, f"decoded cleanly as {encoding}"

    return "latin-1", "fallback: no candidate decoded cleanly"  # pragma: no cover


def detect_dialect(path: Path, *, sample_bytes: int = _SAMPLE_BYTES) -> SourceDialect:
    r"""Work out how to read a file.

    Args:
        path: The file to inspect.
        sample_bytes: How much of the head to read.

    Returns:
        The inferred dialect, with evidence for every decision.

    Raises:
        ValidationError: If the file does not exist or is empty.

    Example:
        >>> import tempfile
        >>> from pathlib import Path
        >>> with tempfile.TemporaryDirectory() as tmp:
        ...     path = Path(tmp) / "bars.csv"
        ...     _ = path.write_text(
        ...         "Date,Open,High,Low,Close\\n"
        ...         "2026-08-03,1.085,1.087,1.084,1.086\\n"
        ...         "2026-08-04,1.086,1.089,1.085,1.088\\n",
        ...         encoding="utf-8",
        ...     )
        ...     dialect = detect_dialect(path)
        ...     dialect.source_format, dialect.delimiter, dialect.header_row
        ('csv', ',', 0)
    """
    source_format, compression = detect_format(path)
    evidence: dict[str, str] = {
        "format": f"detected as {source_format}",
        "compression": f"container: {compression}",
    }

    if source_format not in SourceFormat.TEXT:
        # A columnar or relational source carries its own schema; nothing below
        # applies, and a high confidence is warranted because nothing was
        # guessed.
        return SourceDialect(
            source_format=source_format,
            compression=compression,
            confidence=1.0,
            evidence=evidence,
            member=_zip_member(path) if compression == Compression.ZIP else "",
        )

    raw = _read_sample(path, compression, sample_bytes)
    encoding, encoding_reason = detect_encoding(raw)
    evidence["encoding"] = encoding_reason

    text = raw.decode(encoding, errors="replace")
    terminator = "\r\n" if "\r\n" in text else "\n"
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        message = "source file contains no non-empty lines"
        raise ValidationError(message, context={"path": str(path)})

    delimiter, delimiter_score, delimiter_reason = _detect_delimiter(lines)
    evidence["delimiter"] = delimiter_reason

    skip_rows, header_row, header_reason = _detect_header(lines, delimiter)
    evidence["header"] = header_reason

    body = lines[(header_row + 1) if header_row is not None else skip_rows :]
    decimal, thousands, decimal_reason = _detect_decimal(body, delimiter)
    evidence["decimal"] = decimal_reason

    # Confidence is the delimiter's agreement score discounted when the header
    # could not be identified: a headerless file is readable but every column
    # role then has to be inferred positionally, which is where mistakes live.
    confidence = delimiter_score * (1.0 if header_row is not None else 0.75)

    return SourceDialect(
        source_format=source_format,
        compression=compression,
        encoding=encoding,
        delimiter=delimiter,
        decimal=decimal,
        thousands=thousands,
        header_row=header_row,
        skip_rows=skip_rows,
        line_terminator=terminator,
        member=_zip_member(path) if compression == Compression.ZIP else "",
        confidence=round(confidence, 4),
        evidence=evidence,
    )


def open_text(path: Path, dialect: SourceDialect) -> io.TextIOBase:
    r"""Open a text source, unwrapping any container.

    Args:
        path: The file to open.
        dialect: The dialect describing it.

    Returns:
        A text stream positioned at the first byte, with universal newline
        handling. The caller closes it.

    Raises:
        ValidationError: If a ZIP archive holds no readable member.

    ``newline=""`` is *not* used: the CSV reader here is line-oriented rather
    than :mod:`csv`-module-based, so universal newlines are what the row
    splitter expects, and a lone ``\\r`` from an ancient export is handled
    rather than becoming part of the last field.
    """
    if dialect.compression == Compression.GZIP:
        return gzip.open(path, mode="rt", encoding=dialect.encoding, errors="replace")

    if dialect.compression == Compression.ZIP:
        # A truncated archive still begins with the ZIP magic bytes, so it
        # reaches this point looking like an archive and fails only when the
        # central directory turns out to be missing. Raising `BadZipFile` from
        # here would surface to an operator as an unhandled library exception
        # rather than as "this file is damaged, and here is which file".
        try:
            archive = zipfile.ZipFile(path)
        except (OSError, zipfile.BadZipFile, EOFError) as error:
            message = "zip archive is damaged or incomplete"
            raise ValidationError(
                message, context={"path": str(path), "reason": str(error)}
            ) from error

        member = dialect.member or _zip_member(path)
        if not member:
            archive.close()
            message = "zip archive contains no readable member"
            raise ValidationError(message, context={"path": str(path)})

        try:
            return _ZipTextReader(archive, member, dialect.encoding)
        except (OSError, zipfile.BadZipFile, EOFError, KeyError) as error:
            archive.close()
            message = "zip member could not be opened"
            raise ValidationError(
                message,
                context={"path": str(path), "member": member, "reason": str(error)},
            ) from error

    return path.open("r", encoding=dialect.encoding, errors="replace")


class _ZipTextReader(io.TextIOWrapper):
    """A text stream over one ZIP member that closes its archive.

    :class:`zipfile.ZipFile.open` returns a stream that does not own the
    archive, so closing the stream leaves the archive's file handle open. On a
    loader that opens thousands of archives that is a file-descriptor leak, and
    it surfaces as an unrelated "too many open files" hours later.
    """

    def __init__(self, archive: zipfile.ZipFile, member: str, encoding: str) -> None:
        """Wrap a member stream, taking ownership of the archive."""
        self._archive = archive
        super().__init__(archive.open(member), encoding=encoding, errors="replace")

    def close(self) -> None:
        """Close the member stream and then the archive."""
        try:
            super().close()
        finally:
            self._archive.close()


def iter_zip_members(path: Path) -> Iterator[str]:
    """Yield the readable members of a ZIP archive.

    Args:
        path: The archive.

    Yields:
        Member names, excluding directories and metadata files. Vendors ship
        archives containing a ``__MACOSX`` shadow tree and a licence text
        alongside the data; loading those would produce confident nonsense.
    """
    with zipfile.ZipFile(path) as archive:
        for info in archive.infolist():
            name = info.filename
            if info.is_dir() or name.startswith("__MACOSX") or Path(name).name.startswith("."):
                continue
            yield name


# ------------------------------------------------------------------------------
# Internals
# ------------------------------------------------------------------------------


def _read_head(path: Path, count: int) -> bytes:
    """Read the first bytes of a file.

    Args:
        path: The file.
        count: How many bytes.

    Returns:
        The bytes read.

    Raises:
        ValidationError: If the file cannot be opened.
    """
    try:
        with path.open("rb") as handle:
            return handle.read(count)
    except OSError as error:
        message = "source file cannot be read"
        raise ValidationError(message, context={"path": str(path)}) from error


def _read_sample(path: Path, compression: str, count: int) -> bytes:
    """Read a decompressed sample from the head of a file.

    Args:
        path: The file.
        compression: Its container format.
        count: How many decompressed bytes to read.

    Returns:
        The sample.

    Raises:
        ValidationError: If a container cannot be opened.
    """
    try:
        if compression == Compression.GZIP:
            with gzip.open(path, "rb") as handle:
                return handle.read(count)
        if compression == Compression.ZIP:
            member = _zip_member(path)
            with zipfile.ZipFile(path) as archive, archive.open(member) as handle:
                return handle.read(count)
        return _read_head(path, count)
    except (OSError, zipfile.BadZipFile, EOFError) as error:
        message = "compressed source cannot be read"
        raise ValidationError(
            message, context={"path": str(path), "compression": compression}
        ) from error


def _zip_member(path: Path) -> str:
    """Return the member of an archive most likely to be the data.

    Args:
        path: The archive.

    Returns:
        The largest non-metadata member, or an empty string. Largest rather
        than first, because a vendor archive typically holds one big data file
        beside a small readme, and alphabetical order picks the readme.
    """
    try:
        with zipfile.ZipFile(path) as archive:
            candidates = [
                info
                for info in archive.infolist()
                if not info.is_dir()
                and not info.filename.startswith("__MACOSX")
                and not Path(info.filename).name.startswith(".")
            ]
    except (OSError, zipfile.BadZipFile):
        return ""
    if not candidates:
        return ""
    return max(candidates, key=lambda info: info.file_size).filename


def _format_inside_zip(path: Path) -> str:
    """Return the format of a ZIP archive's principal member.

    Args:
        path: The archive.

    Returns:
        The inner format, or ``UNKNOWN``.
    """
    member = _zip_member(path)
    if not member:
        return SourceFormat.UNKNOWN
    suffix = Path(member).suffix.lower()
    by_suffix = _format_from_suffix(suffix)
    if by_suffix != SourceFormat.UNKNOWN:
        return by_suffix
    return SourceFormat.CSV


def _format_inside_gzip(path: Path) -> str:
    """Return the format of a gzip stream's content.

    Args:
        path: The compressed file.

    Returns:
        The inner format.
    """
    stem = Path(path.stem).suffix.lower()
    by_suffix = _format_from_suffix(stem)
    if by_suffix != SourceFormat.UNKNOWN:
        return by_suffix
    sample = _read_sample(path, Compression.GZIP, 4096)
    for magic, name in _MAGIC:
        if sample.startswith(magic) and name in {"parquet", "feather", "sqlite"}:
            return name
    return SourceFormat.CSV


def _format_from_suffix(suffix: str) -> str:
    """Map a file extension to a format.

    Args:
        suffix: The extension, including the dot, lower-cased.

    Returns:
        The format, or ``UNKNOWN``.
    """
    return {
        ".csv": SourceFormat.CSV,
        ".tsv": SourceFormat.CSV,
        ".txt": SourceFormat.CSV,
        ".dat": SourceFormat.CSV,
        ".parquet": SourceFormat.PARQUET,
        ".pq": SourceFormat.PARQUET,
        ".feather": SourceFormat.FEATHER,
        ".arrow": SourceFormat.FEATHER,
        ".ipc": SourceFormat.FEATHER,
        ".sqlite": SourceFormat.SQLITE,
        ".sqlite3": SourceFormat.SQLITE,
        ".db": SourceFormat.SQLITE,
        ".jsonl": SourceFormat.JSON_LINES,
        ".ndjson": SourceFormat.JSON_LINES,
    }.get(suffix, SourceFormat.UNKNOWN)


def _format_from_text(path: Path, compression: str) -> str:
    """Classify an uncompressed, non-magic file.

    Args:
        path: The file.
        compression: Its container format.

    Returns:
        ``JSON_LINES`` when the first non-blank line is a JSON object,
        otherwise ``CSV``. Extension is consulted first.
    """
    by_suffix = _format_from_suffix(path.suffix.lower())
    if by_suffix not in (SourceFormat.UNKNOWN, SourceFormat.CSV):
        return by_suffix

    sample = _read_sample(path, compression, 4096)
    encoding, _ = detect_encoding(sample)
    for line in sample.decode(encoding, errors="replace").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        return SourceFormat.JSON_LINES if stripped.startswith("{") else SourceFormat.CSV
    return SourceFormat.CSV


def _detect_delimiter(lines: Sequence[str]) -> tuple[str, float, str]:
    """Choose the field separator.

    Args:
        lines: Non-empty sample lines.

    Returns:
        A ``(delimiter, score, reason)`` triple. The score is the share of
        sampled rows that produced the modal field count.

    The winning delimiter is the one whose field count is both **greater than
    one** and **most consistent** across rows. Consistency rather than
    frequency: a comma appears in every row of a semicolon-separated European
    file as the decimal mark, so counting occurrences picks the wrong one,
    while splitting on it yields a field count that varies row to row.
    """
    sample = lines[: min(len(lines), 50)]
    best = (",", 0.0, 1)
    for candidate in _DELIMITERS:
        # Counted through the quote-aware splitter rather than with `str.count`:
        # a quoted field holding the delimiter - `"ACME, Inc"` - would otherwise
        # make a perfectly consistent file look like it had a varying field
        # count, and the file would be refused as unreadable.
        counts = [len(_split(line, candidate)) for line in sample]
        modal = max(set(counts), key=counts.count)
        if modal < _MINIMUM_FIELDS:
            continue
        agreement = counts.count(modal) / len(counts)
        # Prefer higher agreement; break ties by more fields, since a file that
        # splits consistently into eight columns is more likely correct than
        # one that splits consistently into two.
        if (agreement, modal) > (best[1], best[2]):
            best = (candidate, agreement, modal)

    delimiter, score, fields = best
    if score < _CONSISTENCY_THRESHOLD:
        return (
            delimiter,
            score,
            (
                f"weak: best candidate {delimiter!r} agreed on {fields} fields "
                f"in only {score:.0%} of sampled rows"
            ),
        )
    return delimiter, score, f"{delimiter!r} splits {score:.0%} of rows into {fields} fields"


def _detect_header(lines: Sequence[str], delimiter: str) -> tuple[int, int | None, str]:
    """Locate the header row and any preamble above it.

    Args:
        lines: Non-empty sample lines.
        delimiter: The chosen field separator.

    Returns:
        A ``(skip_rows, header_row, reason)`` triple. ``header_row`` is
        ``None`` when the file starts straight into data.

    A header is a row whose cells are *not* numeric while the row after it
    is. That test is more robust than looking for known column names, because
    it works for a vendor nobody has seen before and for a file whose columns
    are in another language.
    """
    limit = min(len(lines) - 1, 10)
    for index in range(limit):
        cells = _split(lines[index], delimiter)
        following = _split(lines[index + 1], delimiter)
        if len(cells) < _MINIMUM_FIELDS or len(following) < _MINIMUM_FIELDS:
            continue
        if not _mostly_numeric(cells) and _mostly_numeric(following):
            reason = (
                f"row {index} is non-numeric and row {index + 1} is numeric"
                if index == 0
                else f"row {index} is the header; {index} preamble row(s) above it"
            )
            return index, index, reason

    if lines and _mostly_numeric(_split(lines[0], delimiter)):
        return 0, None, "first row is numeric: file has no header"
    return 0, 0, "assumed row 0 is the header"


def _classify_separator(value: str) -> tuple[str, bool]:
    """Say what a numeric cell reveals about its decimal mark.

    Args:
        value: A cell that matched :data:`_NUMERIC`.

    Returns:
        A ``(mark, decisive)`` pair. ``mark`` is ``.``, ``,`` or empty when the
        cell says nothing; ``decisive`` distinguishes proof from a hint.

    The three kinds of evidence:

    **Both separators present.** The last one is the decimal mark - in
    ``1.234,56`` the comma, in ``1,234.56`` the dot. Proof.

    **One separator, repeated.** ``1,234,567`` is grouped, so the *other*
    character is the decimal mark. Proof.

    **One separator, not followed by exactly three digits.** ``1,10000``
    cannot be grouped, so the comma is a decimal mark. Proof - and the case a
    detector that only counts occurrences misses, turning 1.10 into 110000
    with nothing to show that anything went wrong.

    **One separator followed by exactly three digits.** ``1,234`` is one
    thousand two hundred or one point two three four. A hint only.
    """
    dots, commas = value.count("."), value.count(",")
    if not dots and not commas:
        return "", False

    if dots and commas:
        return (".", True) if value.rfind(".") > value.rfind(",") else (",", True)

    separator = "." if dots else ","
    other = "," if dots else "."
    occurrences = dots or commas
    if occurrences > 1:
        return other, True

    trailing = len(value) - value.rfind(separator) - 1
    if trailing == _THOUSANDS_GROUP:
        # Ambiguous: this separator *might* be grouping, which would make the
        # other one the decimal mark. Reported as a hint towards `other`.
        return other, False
    return separator, True


def _detect_decimal(lines: Sequence[str], delimiter: str) -> tuple[str, str, str]:
    """Choose the decimal and thousands marks.

    Args:
        lines: Sample data rows, header excluded.
        delimiter: The field separator, so it is not itself considered.

    Returns:
        A ``(decimal, thousands, reason)`` triple.

    Conclusive evidence outweighs any amount of the ambiguous kind: one cell
    reading ``1,10000`` settles a file that a thousand cells reading ``1,234``
    leave open.
    """
    decisive: dict[str, int] = {".": 0, ",": 0}
    hints: dict[str, int] = {".": 0, ",": 0}

    for line in lines[: min(len(lines), 50)]:
        for cell in _split(line, delimiter):
            value = cell.strip().strip('"')
            if not value or not _NUMERIC.match(value):
                continue
            mark, conclusive = _classify_separator(value)
            if not mark:
                continue
            (decisive if conclusive else hints)[mark] += 1

    if decisive["."] or decisive[","]:
        if decisive["."] >= decisive[","]:
            return ".", ",", f"a dot is the decimal mark in {decisive['.']} conclusive cell(s)"
        return ",", ".", f"a comma is the decimal mark in {decisive[',']} conclusive cell(s)"

    if hints["."] or hints[","]:
        # Only three-digit groups were seen, which are ambiguous by nature. The
        # weakest evidence the detector acts on, and the reason says so.
        if hints["."] >= hints[","]:
            return ".", ",", f"weak: {hints['.']} cell(s) show a comma grouping three digits"
        return ",", ".", f"weak: {hints[',']} cell(s) show a dot grouping three digits"

    return ".", "", "no separators seen in numeric cells; assuming a dot decimal mark"


def _split(line: str, delimiter: str) -> list[str]:
    """Split a line on a delimiter, honouring simple double quoting.

    Args:
        line: The raw line.
        delimiter: The separator.

    Returns:
        The fields, with surrounding whitespace and quotes retained - the
        callers here inspect the raw text.
    """
    if '"' not in line:
        return line.split(delimiter)

    fields: list[str] = []
    current: list[str] = []
    quoted = False
    for character in line:
        if character == '"':
            quoted = not quoted
            current.append(character)
        elif character == delimiter and not quoted:
            fields.append("".join(current))
            current = []
        else:
            current.append(character)
    fields.append("".join(current))
    return fields


def _mostly_numeric(cells: Sequence[str]) -> bool:
    """Return whether most non-empty cells in a row look like numbers.

    Args:
        cells: The row's fields.

    Returns:
        ``True`` when over half parse as a number in some convention. Over
        half rather than all, because a data row usually carries a symbol or a
        timestamp alongside its numbers.
    """
    values = [cell.strip().strip('"') for cell in cells]
    populated = [value for value in values if value]
    if not populated:
        return False
    numeric = sum(1 for value in populated if _NUMERIC.match(value))
    return numeric > len(populated) / 2
