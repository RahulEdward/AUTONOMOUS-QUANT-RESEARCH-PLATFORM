"""Unit tests for the Module 006 market data loader.

Organised by the component under test: source sniffing, column-role inference,
timestamp parsing, the columnar chunk type, the three readers, the resolved
spec, the cache, checkpoints, progress and profiling.

Every test builds its own file. Market data is the one thing a data-loading
test cannot mock: the whole module exists to cope with what real files actually
contain, and a fixture that produced clean input would test nothing.
"""

from __future__ import annotations

import gzip
import os
import sqlite3
import time as clock
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from aqrp.core.errors import DataIntegrityError, ValidationError
from aqrp.data import (
    BarChunk,
    CancellationToken,
    Checkpoint,
    CheckpointStore,
    ChunkBuilder,
    ChunkCache,
    ColumnMapping,
    ColumnRole,
    Compression,
    DataLoader,
    DatasetProfiler,
    DelimitedReader,
    LoadCancelled,
    LoadOptions,
    ProgressSnapshot,
    RecordingProgress,
    RejectionKind,
    RejectionLog,
    SourceFormat,
    ThrottledProgress,
    concatenate,
    detect_dialect,
    detect_format,
    empty_chunk,
    infer_mapping,
    infer_timestamp_format,
    resolve_spec,
    write_chunks,
)
from aqrp.data.columns import normalise_header
from aqrp.data.detection import detect_encoding
from aqrp.data.timestamps import EpochUnit, parse_timestamp, resolve_timezone

BASE = datetime(2026, 1, 5, tzinfo=UTC)  # a Monday


def bars(count: int = 100, *, step_minutes: int = 60, start: datetime = BASE):
    """Yield ``(timestamp, o, h, l, c, v)`` tuples for a clean series."""
    for index in range(count):
        moment = start + timedelta(minutes=step_minutes * index)
        price = 1.1000 + index / 100_000
        yield moment, price, price + 0.0002, price - 0.0002, price + 0.0001, 100.0 + index


def write_csv(path: Path, count: int = 100, **kwargs) -> Path:
    """Write a plain OHLCV CSV and return its path."""
    lines = ["Date,Open,High,Low,Close,Volume"]
    lines += [
        f"{t:%Y-%m-%d %H:%M},{o:.5f},{high:.5f},{low:.5f},{c:.5f},{v}"
        for t, o, high, low, c, v in bars(count, **kwargs)
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


@pytest.fixture
def csv_source(tmp_path: Path) -> Path:
    """Return a clean hourly CSV of 200 bars."""
    return write_csv(tmp_path / "EURUSD_H1.csv", 200)


@pytest.fixture
def loader() -> DataLoader:
    """Return a loader with caching off, so tests do not see each other."""
    return DataLoader(LoadOptions(use_cache=False, rows_per_chunk=64))


# ------------------------------------------------------------------------------
# Source sniffing
# ------------------------------------------------------------------------------


class TestFormatDetection:
    def test_a_plain_csv_is_recognised(self, csv_source: Path):
        assert detect_format(csv_source) == (SourceFormat.CSV, Compression.NONE)

    def test_magic_bytes_beat_the_extension(self, tmp_path: Path):
        # A vendor compresses in place and forgets to rename. Trusting the
        # extension would produce a confident misread.
        path = tmp_path / "bars.csv"
        with gzip.open(path, "wt", encoding="utf-8") as handle:
            handle.write("Date,Open,High,Low,Close\n2026-01-05,1,2,0.5,1.5\n")
        assert detect_format(path)[1] == Compression.GZIP

    def test_a_zip_reports_its_inner_format(self, tmp_path: Path, csv_source: Path):
        archive = tmp_path / "bundle.zip"
        with zipfile.ZipFile(archive, "w") as handle:
            handle.writestr("EURUSD_H1.csv", csv_source.read_text(encoding="utf-8"))
        assert detect_format(archive) == (SourceFormat.CSV, Compression.ZIP)

    def test_the_largest_member_is_chosen_over_the_first(self, tmp_path: Path, csv_source: Path):
        # Alphabetical order picks the readme; size picks the data.
        archive = tmp_path / "bundle.zip"
        with zipfile.ZipFile(archive, "w") as handle:
            handle.writestr("aaa_readme.txt", "licence")
            handle.writestr("zzz_bars.csv", csv_source.read_text(encoding="utf-8"))
        assert detect_dialect(archive).member == "zzz_bars.csv"

    def test_an_empty_file_is_refused(self, tmp_path: Path):
        path = tmp_path / "empty.csv"
        path.write_text("", encoding="utf-8")
        with pytest.raises(ValidationError):
            detect_format(path)

    def test_a_missing_file_is_refused(self, tmp_path: Path):
        with pytest.raises(ValidationError):
            detect_format(tmp_path / "absent.csv")

    def test_parquet_and_feather_are_recognised(self, tmp_path: Path, csv_source: Path):
        loader = DataLoader(LoadOptions(use_cache=False))
        chunk, _ = loader.load(csv_source)
        for source_format, extension in (("parquet", "parquet"), ("feather", "feather")):
            path = tmp_path / f"bars.{extension}"
            write_chunks(path, [chunk], source_format=source_format)
            assert detect_format(path) == (source_format, Compression.NONE)

    def test_sqlite_is_recognised(self, tmp_path: Path):
        path = tmp_path / "vendor.sqlite3"
        connection = sqlite3.connect(path)
        connection.execute("CREATE TABLE bars (a INTEGER)")
        connection.commit()
        connection.close()
        assert detect_format(path) == (SourceFormat.SQLITE, Compression.NONE)


class TestEncodingDetection:
    def test_a_bom_is_decisive(self):
        encoding, reason = detect_encoding(b"\xef\xbb\xbfDate,Open\n")
        assert encoding == "utf-8-sig"
        assert "byte-order mark" in reason

    def test_utf16_is_recognised(self):
        assert detect_encoding("Date,Open\n".encode("utf-16-le"))[0] in {"utf-16-le", "utf-8"}

    def test_plain_ascii_decodes_as_utf8(self):
        assert detect_encoding(b"Date,Open,High\n1,2,3\n")[0] == "utf-8"

    def test_a_latin1_byte_falls_back_without_raising(self):
        # Some vendor headers carry a cp1252 smart quote. Whatever the answer,
        # detection must not raise - an undecodable file is still a file.
        encoding, reason = detect_encoding(b"Date;Er\xf6ffnung\n1;2\n")
        assert encoding in {"cp1252", "latin-1"}
        assert reason


class TestDialectDetection:
    @pytest.mark.parametrize(
        ("delimiter", "expected"),
        [(",", ","), (";", ";"), ("\t", "\t"), ("|", "|")],
    )
    def test_every_supported_delimiter_is_found(
        self, tmp_path: Path, delimiter: str, expected: str
    ):
        path = tmp_path / "bars.csv"
        rows = [delimiter.join(["Date", "Open", "High", "Low", "Close"])]
        rows += [
            delimiter.join([f"{t:%Y-%m-%d}", f"{o:.5f}", f"{high:.5f}", f"{low:.5f}", f"{c:.5f}"])
            for t, o, high, low, c, _ in bars(20, step_minutes=1440)
        ]
        path.write_text("\n".join(rows) + "\n", encoding="utf-8")
        assert detect_dialect(path).delimiter == expected

    def test_a_comma_decimal_beside_a_semicolon_delimiter(self, tmp_path: Path):
        # Counting commas would pick the comma as the delimiter; splitting on it
        # yields a field count that varies, which is what settles it.
        path = tmp_path / "bars.csv"
        rows = ["Datum;Eroeffnung;Hoch;Tief;Schluss"]
        rows += [
            ";".join([f"{t:%d.%m.%Y}", *(f"{x:.5f}".replace(".", ",") for x in (o, high, low, c))])
            for t, o, high, low, c, _ in bars(40, step_minutes=1440)
        ]
        path.write_text("\n".join(rows) + "\n", encoding="utf-8")

        dialect = detect_dialect(path)
        assert dialect.delimiter == ";"
        assert dialect.decimal == ","
        assert dialect.thousands == "."

    def test_a_preamble_above_the_header_is_skipped(self, tmp_path: Path):
        path = tmp_path / "bars.csv"
        body = write_csv(tmp_path / "inner.csv", 20).read_text(encoding="utf-8")
        path.write_text("Exported by SomeTerminal 4.2\n\n" + body, encoding="utf-8")
        assert detect_dialect(path).header_row == 1

    def test_a_headerless_file_reports_no_header(self, tmp_path: Path):
        path = tmp_path / "bars.txt"
        path.write_text(
            "\n".join(
                f"{t:%Y-%m-%d},{o:.5f},{high:.5f},{low:.5f},{c:.5f},{v}"
                for t, o, high, low, c, v in bars(20, step_minutes=1440)
            )
            + "\n",
            encoding="utf-8",
        )
        assert detect_dialect(path).header_row is None

    def test_a_confident_dialect_reports_its_evidence(self, csv_source: Path):
        dialect = detect_dialect(csv_source)
        assert dialect.is_confident
        assert "delimiter" in dialect.evidence
        assert "decimal" in dialect.evidence

    def test_the_decimal_and_thousands_marks_cannot_be_the_same(self):
        from aqrp.data.detection import SourceDialect  # noqa: PLC0415

        with pytest.raises(ValidationError):
            SourceDialect(source_format=SourceFormat.CSV, decimal=",", thousands=",")


# ------------------------------------------------------------------------------
# Column-role inference
# ------------------------------------------------------------------------------


class TestColumnMapping:
    def test_headers_are_normalised_before_matching(self):
        assert normalise_header("<TICKVOL>") == "tickvol"
        assert normalise_header("  Adj. Close ") == "adj_close"

    @pytest.mark.parametrize(
        "headers",
        [
            ["Date", "Open", "High", "Low", "Close", "Volume"],
            ["timestamp", "o", "h", "l", "c", "v"],
            ["time", "open", "high", "low", "close", "Volume"],
            ["Fecha", "Apertura", "Maximo", "Minimo", "Cierre", "Volumen"],
            ["Datum", "Eroffnung", "Hoch", "Tief", "Schluss", "Volumen"],
        ],
    )
    def test_vendor_spellings_map_onto_roles(self, headers: list[str]):
        mapping = infer_mapping(headers)
        for role in (ColumnRole.OPEN, ColumnRole.HIGH, ColumnRole.LOW, ColumnRole.CLOSE):
            assert mapping.has(role)
        assert mapping.has(ColumnRole.TIMESTAMP)

    def test_a_metatrader_export_splits_date_and_time(self):
        mapping = infer_mapping(
            ["<DATE>", "<TIME>", "<OPEN>", "<HIGH>", "<LOW>", "<CLOSE>", "<TICKVOL>", "<SPREAD>"]
        )
        assert mapping.has_split_timestamp
        assert mapping.volume_role is ColumnRole.TICK_VOLUME
        assert mapping.has(ColumnRole.SPREAD)

    def test_real_volume_is_preferred_over_tick_volume(self):
        # They differ by orders of magnitude on FX; using one for the other
        # makes every volume-weighted statistic wrong.
        mapping = infer_mapping(["Date", "O", "H", "L", "C", "TickVol", "Volume"])
        assert mapping.volume_role is ColumnRole.VOLUME

    def test_open_interest_is_not_claimed_by_open(self):
        mapping = infer_mapping(["Date", "Open", "High", "Low", "Close", "OpenInterest"])
        assert mapping.index(ColumnRole.OPEN) == 1
        assert mapping.index(ColumnRole.OPEN_INTEREST) == 5

    def test_a_lone_time_column_becomes_the_timestamp(self):
        # TradingView writes a full epoch in a column called `time`.
        mapping = infer_mapping(["time", "open", "high", "low", "close"])
        assert mapping.index(ColumnRole.TIMESTAMP) == 0
        assert not mapping.has(ColumnRole.TIME)

    def test_a_date_with_no_time_becomes_the_timestamp(self):
        mapping = infer_mapping(["Date", "Open", "High", "Low", "Close"])
        assert mapping.index(ColumnRole.TIMESTAMP) == 0

    def test_missing_ohlc_columns_are_refused(self):
        with pytest.raises(ValidationError) as caught:
            infer_mapping(["Date", "Open", "Volume"])
        assert "high" in caught.value.context["missing"]

    def test_a_source_with_no_temporal_column_is_refused(self):
        with pytest.raises(ValidationError):
            infer_mapping(["Open", "High", "Low", "Close"])

    def test_an_override_wins_over_inference(self):
        mapping = infer_mapping(
            ["Date", "Open", "High", "Low", "Close", "AdjClose"],
            overrides={"close": "AdjClose"},
        )
        assert mapping.index(ColumnRole.CLOSE) == 5

    def test_an_override_naming_an_unknown_role_is_refused(self):
        with pytest.raises(ValidationError):
            infer_mapping(["Date", "O", "H", "L", "C"], overrides={"nonsense": "Date"})

    def test_an_override_naming_a_missing_column_is_refused(self):
        # Silently doing nothing would be worse: the operator believes it is
        # fixed.
        with pytest.raises(ValidationError):
            infer_mapping(["Date", "O", "H", "L", "C"], overrides={"close": "Absent"})

    def test_a_headerless_file_is_mapped_by_position(self):
        mapping = infer_mapping(None, column_count=6)
        assert mapping.inferred_positionally
        assert mapping.index(ColumnRole.CLOSE) == 4

    def test_a_headerless_file_with_split_date_and_time(self):
        mapping = infer_mapping(None, column_count=7)
        assert mapping.has_split_timestamp

    def test_too_few_columns_to_hold_a_bar_are_refused(self):
        with pytest.raises(ValidationError):
            infer_mapping(None, column_count=3)

    def test_unmatched_columns_survive_as_extras(self):
        mapping = infer_mapping(["Date", "O", "H", "L", "C", "SomethingElse"])
        assert "SomethingElse" in mapping.extras

    def test_two_roles_cannot_claim_one_column(self):
        with pytest.raises(ValidationError):
            ColumnMapping(
                roles={
                    ColumnRole.TIMESTAMP: 0,
                    ColumnRole.OPEN: 1,
                    ColumnRole.HIGH: 1,
                    ColumnRole.LOW: 2,
                    ColumnRole.CLOSE: 3,
                }
            )


# ------------------------------------------------------------------------------
# Timestamps
# ------------------------------------------------------------------------------


class TestTimestampInference:
    @pytest.mark.parametrize(
        ("sample", "expected"),
        [
            ("2026-01-05 14:30:00", "%Y-%m-%d %H:%M:%S"),
            ("2026-01-05T14:30:00", "%Y-%m-%dT%H:%M:%S"),
            ("2026-01-05", "%Y-%m-%d"),
            ("2026.01.05 14:30", "%Y.%m.%d %H:%M"),
            ("20260105", "%Y%m%d"),
        ],
    )
    def test_common_layouts_are_inferred(self, sample: str, expected: str):
        assert infer_timestamp_format([sample]).pattern == expected

    @pytest.mark.parametrize(
        ("value", "unit"),
        [(1_785_000_000, "s"), (1_785_000_000_000, "ms"), (1_785_000_000_000_000, "us")],
    )
    def test_epoch_units_are_inferred_from_magnitude(self, value: int, unit: str):
        assert infer_timestamp_format([str(value)]).epoch_unit == unit
        assert EpochUnit.infer(value) == unit

    def test_a_day_above_twelve_settles_the_order(self):
        fmt = infer_timestamp_format(["05.01.2026", "25.01.2026"])
        assert fmt.day_first
        assert not fmt.ambiguous

    def test_a_month_above_twelve_settles_the_order_the_other_way(self):
        fmt = infer_timestamp_format(["01/05/2026", "01/25/2026"])
        assert not fmt.day_first
        assert not fmt.ambiguous

    def test_an_unsettleable_order_is_reported_rather_than_guessed(self):
        # A file covering only the first twelve days of a month genuinely
        # cannot say. Guessing shifts the whole series by months.
        fmt = infer_timestamp_format(["05.01.2026", "06.01.2026", "07.01.2026"])
        assert fmt.ambiguous

    def test_a_split_date_and_time_is_inferred(self):
        fmt = infer_timestamp_format(["2026.01.05"], time_samples=["14:30:00"])
        assert fmt.time_pattern == "%H:%M:%S"

    def test_an_unparseable_sample_is_refused(self):
        with pytest.raises(ValidationError):
            infer_timestamp_format(["the fifth of January"])

    def test_an_empty_sample_is_refused(self):
        with pytest.raises(ValidationError):
            infer_timestamp_format([])


class TestTimestampParsing:
    def test_a_parsed_timestamp_is_aware_and_utc(self):
        fmt = infer_timestamp_format(["2026-01-05 14:30:00"])
        parsed = parse_timestamp("2026-01-05 14:30:00", fmt)
        assert parsed.tzinfo is not None
        assert parsed.utcoffset() == timedelta(0)

    def test_a_source_offset_is_converted_to_utc(self):
        fmt = infer_timestamp_format(["2026-01-05 14:30:00"], source_timezone="UTC+2")
        assert parse_timestamp("2026-01-05 14:30:00", fmt).hour == 12

    def test_an_epoch_ignores_a_declared_offset(self):
        # An epoch is UTC by definition; applying an offset would shift every
        # bar.
        fmt = infer_timestamp_format(["1785000000"], source_timezone="UTC+2")
        assert parse_timestamp("1785000000", fmt) == datetime.fromtimestamp(1785000000, tz=UTC)

    def test_a_split_source_needs_both_cells(self):
        fmt = infer_timestamp_format(["2026.01.05"], time_samples=["14:30:00"])
        with pytest.raises(ValidationError):
            parse_timestamp("2026.01.05", fmt, time_value="")

    def test_a_mismatched_cell_is_refused(self):
        fmt = infer_timestamp_format(["2026-01-05 14:30:00"])
        with pytest.raises(ValidationError):
            parse_timestamp("05/01/2026", fmt)


class TestTimezoneResolution:
    @pytest.mark.parametrize("name", ["", "UTC", "GMT", "Z"])
    def test_utc_spellings_resolve_to_utc(self, name: str):
        assert resolve_timezone(name)[1] == "UTC"

    @pytest.mark.parametrize(
        ("name", "display"),
        [("UTC+2", "UTC+02:00"), ("-05:00", "UTC-05:00"), ("+0530", "UTC+05:30")],
    )
    def test_fixed_offsets_resolve(self, name: str, display: str):
        assert resolve_timezone(name)[1] == display

    def test_a_named_region_is_refused_with_a_reason(self):
        # A reader that applied DST rules would be wrong for one hour twice a
        # year and look like a vendor fault. `aqrp.sessions.zones` resolves named
        # regions correctly, so the refusal points there rather than guessing.
        with pytest.raises(ValidationError) as caught:
            resolve_timezone("Europe/London")
        assert "aqrp.sessions" in str(caught.value.context)


# ------------------------------------------------------------------------------
# Chunks
# ------------------------------------------------------------------------------


class TestBarChunk:
    def test_a_chunk_reports_its_span_and_footprint(self):
        chunk = BarChunk.from_arrays(
            *zip(*[(t, o, high, low, c, v) for t, o, high, low, c, v in bars(10)], strict=True)
        )
        assert len(chunk) == 10
        assert chunk.start == BASE
        assert chunk.nbytes > 0

    def test_columns_of_different_lengths_are_refused(self):
        with pytest.raises(ValidationError):
            BarChunk(
                timestamps=np.array(["2026-01-05"], dtype="datetime64[ns]"),
                open=np.array([1.0, 2.0]),
                high=np.array([1.0, 2.0]),
                low=np.array([1.0, 2.0]),
                close=np.array([1.0, 2.0]),
                volume=np.array([1.0, 2.0]),
            )

    def test_a_chunk_is_read_only(self):
        # A chunk is handed to the profiler, the rules and the writer; one of
        # them mutating it would corrupt the others invisibly.
        chunk = BarChunk.from_arrays([BASE], [1.0], [2.0], [0.5], [1.5])
        with pytest.raises(ValueError, match="read-only"):
            chunk.close[0] = 99.0

    def test_a_naive_datetime_is_converted_rather_than_stripped(self):
        chunk = BarChunk.from_arrays([datetime(2026, 1, 5)], [1.0], [2.0], [0.5], [1.5])  # noqa: DTZ001
        assert chunk.start == BASE

    def test_volume_defaults_to_zero(self):
        chunk = BarChunk.from_arrays([BASE], [1.0], [2.0], [0.5], [1.5])
        assert chunk.volume[0] == 0.0

    def test_slicing_produces_a_view_not_a_copy(self):
        chunk = BarChunk.from_arrays(*zip(*list(bars(100)), strict=True))
        assert chunk.slice(10, 20).close.base is not None

    def test_sorting_returns_the_original_when_already_ordered(self):
        chunk = BarChunk.from_arrays(*zip(*list(bars(10)), strict=True))
        assert chunk.sorted_by_time() is chunk

    def test_sorting_is_stable(self):
        # Two bars sharing a timestamp keep their file order, which is what
        # makes "keep the first" deduplication reproducible.
        stamps = [BASE + timedelta(hours=h) for h in (2, 1, 1, 0)]
        chunk = BarChunk.from_arrays(
            stamps, [4.0, 2.0, 3.0, 1.0], [5.0] * 4, [0.0] * 4, [4.0, 2.0, 3.0, 1.0]
        )
        ordered = chunk.sorted_by_time()
        assert list(ordered.open) == [1.0, 2.0, 3.0, 4.0]

    def test_a_mask_of_the_wrong_length_is_refused(self):
        chunk = BarChunk.from_arrays(*zip(*list(bars(10)), strict=True))
        with pytest.raises(ValidationError):
            chunk.mask(np.ones(5, dtype=bool))

    def test_bars_round_trip_through_a_chunk(self):
        original = BarChunk.from_arrays(*zip(*list(bars(50)), strict=True))
        assert BarChunk.from_bars(original.to_bars()) == original

    def test_an_impossible_bar_is_refused_on_materialisation(self):
        chunk = BarChunk.from_arrays([BASE], [1.0], [0.5], [2.0], [1.5])
        with pytest.raises(DataIntegrityError):
            chunk.to_bars()

    def test_concatenation_refuses_out_of_order_chunks(self):
        first = BarChunk.from_arrays(*zip(*list(bars(10)), strict=True))
        second = BarChunk.from_arrays(
            *zip(*list(bars(10, start=BASE - timedelta(days=30))), strict=True)
        )
        with pytest.raises(DataIntegrityError):
            concatenate([first, second])

    def test_concatenating_one_chunk_avoids_a_copy(self):
        chunk = BarChunk.from_arrays(*zip(*list(bars(10)), strict=True))
        assert concatenate([chunk, empty_chunk()]) is chunk

    def test_an_empty_chunk_is_falsy_and_typed(self):
        chunk = empty_chunk()
        assert not chunk
        assert chunk.timestamps.dtype == np.dtype("datetime64[ns]")


class TestChunkBuilder:
    def test_full_chunks_are_taken_and_the_remainder_kept(self):
        builder = ChunkBuilder(rows_per_chunk=4)
        for row in bars(6):
            builder.append(*row)
        assert len(builder.take()) == 4
        assert len(builder.flush()) == 2

    def test_taking_before_full_is_refused(self):
        builder = ChunkBuilder(rows_per_chunk=10)
        builder.append(BASE, 1.0, 2.0, 0.5, 1.5)
        with pytest.raises(ValidationError):
            builder.take()

    def test_an_invalid_chunk_size_is_refused(self):
        with pytest.raises(ValidationError):
            ChunkBuilder(rows_per_chunk=0)


# ------------------------------------------------------------------------------
# Readers
# ------------------------------------------------------------------------------


class TestDelimitedReader:
    def test_a_clean_file_is_read_whole(self, csv_source: Path, loader: DataLoader):
        chunk, report = loader.load(csv_source)
        assert len(chunk) == 200
        assert report.rejections.total == 0

    def test_chunks_come_out_at_the_requested_size(self, csv_source: Path):
        reader = _reader(csv_source)
        sizes = [len(chunk) for chunk in reader.read(rows_per_chunk=64)]
        assert sizes[:-1] == [64] * (len(sizes) - 1)
        assert sum(sizes) == 200

    def test_inspect_estimates_without_reading_everything(self, csv_source: Path):
        info = _reader(csv_source).inspect()
        assert not info.exact
        assert info.estimated_rows is not None
        assert 150 < info.estimated_rows < 260

    @pytest.mark.parametrize(
        ("row", "kind"),
        [
            ("2026-01-06 00:00,1.0", RejectionKind.SHORT_ROW),
            ("2026-01-06 00:00,x,1.2,0.9,1.1,10", RejectionKind.UNPARSEABLE_NUMBER),
            ("not-a-date,1.0,1.2,0.9,1.1,10", RejectionKind.UNPARSEABLE_TIMESTAMP),
            ("2026-01-06 00:00,1.0,0.5,2.0,1.1,10", RejectionKind.INVALID_OHLC),
            ("2026-01-06 00:00,-1.0,1.2,0.9,1.1,10", RejectionKind.NEGATIVE_PRICE),
            ("2026-01-06 00:00,1.0,1.2,0.9,1.1,-5", RejectionKind.NEGATIVE_VOLUME),
            ("2026-01-06 00:00,1.0,1.2,0.9,1.1,inf", RejectionKind.NON_FINITE),
            ("", RejectionKind.STRUCTURAL),
        ],
    )
    def test_each_bad_row_shape_is_classified(self, tmp_path: Path, row: str, kind: RejectionKind):
        path = write_csv(tmp_path / "EURUSD_H1.csv", 20)
        path.write_text(path.read_text(encoding="utf-8") + row + "\n", encoding="utf-8")

        reader = _reader(path)
        list(reader.read())
        assert kind in reader.rejections.counts

    def test_a_missing_price_is_missing_rather_than_unparseable(self, tmp_path: Path):
        path = write_csv(tmp_path / "EURUSD_H1.csv", 20)
        path.write_text(
            path.read_text(encoding="utf-8") + "2026-01-06 00:00,,1.2,0.9,1.1,10\n",
            encoding="utf-8",
        )
        reader = _reader(path)
        list(reader.read())
        assert RejectionKind.MISSING_VALUE in reader.rejections.counts

    def test_an_empty_volume_becomes_zero_rather_than_a_rejection(self, tmp_path: Path):
        # A venue that reports no volume is normal.
        path = write_csv(tmp_path / "EURUSD_H1.csv", 20)
        path.write_text(
            path.read_text(encoding="utf-8") + "2026-01-06 00:00,1.0,1.2,0.9,1.1,\n",
            encoding="utf-8",
        )
        reader = _reader(path)
        chunks = list(reader.read())
        assert reader.rejections.total == 0
        assert concatenate(chunks).volume[-1] == 0.0

    def test_a_repeated_header_is_structural_not_a_parse_failure(self, tmp_path: Path):
        # Files concatenated from monthly exports carry one every so often;
        # counting them as failures makes a good file look broken.
        path = write_csv(tmp_path / "EURUSD_H1.csv", 20)
        path.write_text(
            path.read_text(encoding="utf-8") + "Date,Open,High,Low,Close,Volume\n",
            encoding="utf-8",
        )
        reader = _reader(path)
        list(reader.read())
        assert reader.rejections.counts == {RejectionKind.STRUCTURAL: 1}

    def test_a_future_bar_is_rejected(self, tmp_path: Path):
        path = write_csv(tmp_path / "EURUSD_H1.csv", 20)
        future = datetime.now(tz=UTC) + timedelta(days=365)
        path.write_text(
            path.read_text(encoding="utf-8") + f"{future:%Y-%m-%d %H:%M},1.0,1.2,0.9,1.1,10\n",
            encoding="utf-8",
        )
        reader = _reader(path)
        list(reader.read())
        assert RejectionKind.FUTURE_TIMESTAMP in reader.rejections.counts

    def test_quoted_fields_with_embedded_delimiters(self, tmp_path: Path):
        path = tmp_path / "EURUSD_H1.csv"
        path.write_text(
            'Date,Symbol,Open,High,Low,Close\n2026-01-05 00:00,"ACME, Inc",1.0,1.2,0.9,1.1\n',
            encoding="utf-8",
        )
        chunk, report = DataLoader(LoadOptions(use_cache=False)).load(path)
        assert len(chunk) == 1
        assert report.rejections.total == 0

    def test_a_gzip_source_reads_the_same_as_its_original(
        self, tmp_path: Path, csv_source: Path, loader: DataLoader
    ):
        compressed = tmp_path / "EURUSD_H1_gz.csv.gz"
        with gzip.open(compressed, "wt", encoding="utf-8") as handle:
            handle.write(csv_source.read_text(encoding="utf-8"))
        assert len(loader.load(compressed)[0]) == len(loader.load(csv_source)[0])

    def test_a_zip_source_reads_the_same_as_its_original(
        self, tmp_path: Path, csv_source: Path, loader: DataLoader
    ):
        archive = tmp_path / "EURUSD_H1_zip.zip"
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as handle:
            handle.writestr("readme.txt", "licence")
            handle.writestr("EURUSD_H1.csv", csv_source.read_text(encoding="utf-8"))
        assert len(loader.load(archive)[0]) == 200

    def test_max_rows_stops_early(self, csv_source: Path):
        loader = DataLoader(LoadOptions(use_cache=False, rows_per_chunk=32, max_rows=64))
        assert len(loader.load(csv_source)[0]) == 64

    def test_skip_rows_resumes_partway(self, csv_source: Path):
        reader = _reader(csv_source, skip_rows=150)
        assert sum(len(chunk) for chunk in reader.read()) == 50


class TestColumnarReader:
    @pytest.fixture
    def written(self, tmp_path: Path, csv_source: Path) -> tuple[Path, Path]:
        """Write the same bars to Parquet and Feather."""
        chunk, _ = DataLoader(LoadOptions(use_cache=False)).load(csv_source)
        parquet = tmp_path / "bars.parquet"
        feather = tmp_path / "bars.feather"
        write_chunks(parquet, [chunk], source_format="parquet")
        write_chunks(feather, [chunk], source_format="feather")
        return parquet, feather

    def test_both_columnar_formats_round_trip(self, written, loader: DataLoader, csv_source: Path):
        parquet, feather = written
        original, _ = loader.load(csv_source)
        for path in (parquet, feather):
            restored, _ = loader.load(path)
            assert len(restored) == len(original)
            assert np.allclose(restored.close, original.close)
            assert restored.start == original.start

    def test_the_row_count_is_exact_not_estimated(self, written, loader: DataLoader):
        # Parquet records it in the footer; a progress bar over one is truthful
        # in a way it cannot be over compressed text.
        for path in written:
            spec = resolve_spec(path)
            reader = _columnar_reader(path, spec)
            info = reader.inspect()
            assert info.exact
            assert info.estimated_rows == 200

    def test_a_null_price_is_rejected_vectorised(self, tmp_path: Path):
        table = pa.table(
            {
                "timestamp": pa.array(
                    [BASE + timedelta(hours=i) for i in range(4)],
                    type=pa.timestamp("ns", tz="UTC"),
                ),
                "open": pa.array([1.0, None, 1.0, 1.0]),
                "high": pa.array([1.2, 1.2, 1.2, 1.2]),
                "low": pa.array([0.9, 0.9, 0.9, 0.9]),
                "close": pa.array([1.1, 1.1, 1.1, 1.1]),
                "volume": pa.array([10.0, 10.0, 10.0, 10.0]),
            }
        )
        path = tmp_path / "nulls.parquet"
        pq.write_table(table, path)

        loader = DataLoader(LoadOptions(use_cache=False, max_rejection_rate=0.5))
        chunk, report = loader.load(path)
        assert len(chunk) == 3
        assert RejectionKind.NON_FINITE in report.rejections.counts

    def test_an_integer_epoch_column_is_interpreted(self, tmp_path: Path):
        seconds = [int((BASE + timedelta(hours=i)).timestamp()) for i in range(4)]
        table = pa.table(
            {
                "time": pa.array(seconds),
                "open": pa.array([1.0] * 4),
                "high": pa.array([1.2] * 4),
                "low": pa.array([0.9] * 4),
                "close": pa.array([1.1] * 4),
            }
        )
        path = tmp_path / "epoch.parquet"
        pq.write_table(table, path)

        chunk, _ = DataLoader(LoadOptions(use_cache=False)).load(path)
        assert chunk.start == BASE

    def test_a_corrupt_columnar_file_is_refused_clearly(self, tmp_path: Path):
        path = tmp_path / "broken.parquet"
        path.write_bytes(b"PAR1" + b"\x00" * 512)
        with pytest.raises(ValidationError):
            resolve_spec(path)


class TestRelationalReader:
    @pytest.fixture
    def database(self, tmp_path: Path) -> Path:
        """Write a vendor SQLite file of 200 bars."""
        path = tmp_path / "vendor.sqlite3"
        connection = sqlite3.connect(path)
        connection.execute("CREATE TABLE bars (ts TEXT, o REAL, h REAL, l REAL, c REAL, v REAL)")
        connection.executemany(
            "INSERT INTO bars VALUES (?,?,?,?,?,?)",
            [(t.isoformat(), o, high, low, c, v) for t, o, high, low, c, v in bars(200)],
        )
        connection.commit()
        connection.close()
        return path

    def test_a_table_is_read_in_timestamp_order(self, database: Path, loader: DataLoader):
        chunk, report = loader.load(database, table="bars")
        assert len(chunk) == 200
        assert chunk.is_sorted
        assert report.rejections.total == 0

    def test_the_row_count_is_exact(self, database: Path):
        spec = resolve_spec(database, table="bars")
        from aqrp.data.readers.relational import RelationalReader  # noqa: PLC0415

        info = RelationalReader(database, "bars", spec.mapping).inspect()
        assert info.exact
        assert info.estimated_rows == 200

    def test_tables_and_columns_are_discoverable(self, database: Path):
        from aqrp.data.readers.relational import list_tables, table_columns  # noqa: PLC0415

        assert list_tables(database) == ["bars"]
        assert table_columns(database, "bars")[0] == "ts"

    def test_an_unsafe_table_name_is_refused(self, database: Path):
        from aqrp.data.readers.relational import RelationalReader  # noqa: PLC0415

        spec = resolve_spec(database, table="bars")
        with pytest.raises(ValidationError):
            RelationalReader(database, "bars; DROP TABLE bars", spec.mapping)

    def test_a_relational_spec_without_a_table_is_refused(self, database: Path):
        with pytest.raises(ValidationError):
            resolve_spec(database)

    def test_the_source_file_is_not_locked_after_reading(self, database: Path, loader: DataLoader):
        # sqlite3's context manager commits but does not close; leaving the
        # file locked makes it undeletable on Windows and leaks a descriptor
        # everywhere else.
        loader.load(database, table="bars")
        database.unlink()
        assert not database.exists()


# ------------------------------------------------------------------------------
# Spec resolution
# ------------------------------------------------------------------------------


class TestLoadSpec:
    def test_symbol_and_timeframe_come_from_the_file_name(self, tmp_path: Path):
        spec = resolve_spec(write_csv(tmp_path / "XAUUSD_M5_2024.csv", 20, step_minutes=5))
        assert spec.symbol == "XAUUSD"
        assert spec.timeframe == "5m"

    @pytest.mark.parametrize(
        ("name", "timeframe"),
        [("a_M1.csv", "1m"), ("a_H4.csv", "4h"), ("a_D1.csv", "1d"), ("a_1h.csv", "1h")],
    )
    def test_vendor_timeframe_tokens_are_translated(
        self, tmp_path: Path, name: str, timeframe: str
    ):
        assert resolve_spec(write_csv(tmp_path / name, 20)).timeframe == timeframe

    def test_explicit_values_win_over_the_file_name(self, tmp_path: Path):
        spec = resolve_spec(write_csv(tmp_path / "XAUUSD_M5.csv", 20), symbol="GOLD")
        assert spec.symbol == "GOLD"

    def test_the_fingerprint_covers_the_dialect(self, tmp_path: Path):
        source = write_csv(tmp_path / "EURUSD_H1.csv", 20)
        base = resolve_spec(source)
        altered = base.with_overrides(
            dialect=base.dialect.__class__(
                source_format=SourceFormat.CSV, delimiter=";", decimal=","
            )
        )
        assert base.fingerprint() != altered.fingerprint()

    def test_the_benign_utc_assumption_is_not_a_concern(self, csv_source: Path):
        # A warning that fires on every load is not a signal.
        spec = resolve_spec(csv_source)
        assert any("timezone" in item for item in spec.assumptions)
        assert spec.concerns == ()

    def test_a_positional_mapping_is_a_concern(self, tmp_path: Path):
        path = tmp_path / "bars.txt"
        path.write_text(
            "\n".join(
                f"{t:%Y-%m-%d},{o:.5f},{high:.5f},{low:.5f},{c:.5f},{v}"
                for t, o, high, low, c, v in bars(30, step_minutes=1440)
            )
            + "\n",
            encoding="utf-8",
        )
        assert any("position" in item for item in resolve_spec(path).concerns)


# ------------------------------------------------------------------------------
# Loader behaviour
# ------------------------------------------------------------------------------


class TestLoaderBehaviour:
    def test_an_unconfident_source_is_refused_by_default(self, tmp_path: Path):
        # Only the first twelve days of a month: the date order genuinely
        # cannot be determined.
        path = tmp_path / "bars.csv"
        rows = ["Date,Open,High,Low,Close"]
        rows += [
            f"{t:%d/%m/%Y},1.0,1.2,0.9,1.1"
            for t, *_ in bars(8, step_minutes=1440, start=datetime(2026, 1, 1, tzinfo=UTC))
        ]
        path.write_text("\n".join(rows) + "\n", encoding="utf-8")

        with pytest.raises(ValidationError) as caught:
            DataLoader(LoadOptions(use_cache=False)).load(path)
        assert caught.value.context["assumptions"]

    def test_an_unconfident_source_loads_when_forced(self, tmp_path: Path):
        path = tmp_path / "bars.csv"
        rows = ["Date,Open,High,Low,Close"]
        rows += [
            f"{t:%d/%m/%Y},1.0,1.2,0.9,1.1"
            for t, *_ in bars(8, step_minutes=1440, start=datetime(2026, 1, 1, tzinfo=UTC))
        ]
        path.write_text("\n".join(rows) + "\n", encoding="utf-8")

        loader = DataLoader(LoadOptions(use_cache=False, require_confident_spec=False))
        assert len(loader.load(path)[0]) == 8

    def test_too_many_rejections_fail_the_load(self, tmp_path: Path):
        # A file where one row in a hundred is unreadable was misread, and
        # returning the other 99% looks like success.
        path = write_csv(tmp_path / "EURUSD_H1.csv", 100)
        broken = path.read_text(encoding="utf-8").splitlines()
        broken += ["2026-06-01 00:00,x,y,z,w,v"] * 20
        path.write_text("\n".join(broken) + "\n", encoding="utf-8")

        with pytest.raises(DataIntegrityError) as caught:
            DataLoader(LoadOptions(use_cache=False)).load(path)
        assert caught.value.context["dominant"] == RejectionKind.UNPARSEABLE_NUMBER.value

    def test_a_tolerable_rejection_rate_warns_rather_than_fails(self, tmp_path: Path):
        path = write_csv(tmp_path / "EURUSD_H1.csv", 1000)
        path.write_text(
            path.read_text(encoding="utf-8") + "2026-06-01 00:00,x,y,z,w,v\n", encoding="utf-8"
        )
        _chunk, report = DataLoader(LoadOptions(use_cache=False)).load(path)
        assert report.rejections.total == 1
        assert report.warnings

    def test_cancellation_stops_at_a_chunk_boundary(self, tmp_path: Path):
        path = write_csv(tmp_path / "EURUSD_H1.csv", 5000)
        token = CancellationToken()
        loader = DataLoader(LoadOptions(use_cache=False, rows_per_chunk=64))

        with pytest.raises(LoadCancelled) as caught:
            for index, _chunk in enumerate(loader.stream(path, token=token)):
                if index == 3:
                    token.cancel("test asked to stop")
        assert caught.value.context["reason"] == "test asked to stop"
        assert caught.value.context["completed"] > 0

    def test_several_sources_load_in_source_order(self, tmp_path: Path):
        # A directory of monthly files must concatenate chronologically;
        # completion order would produce a series whose disordering surfaces
        # much later.
        paths = [
            write_csv(
                tmp_path / f"EURUSD_H1_{month:02d}.csv", 50, start=BASE + timedelta(days=40 * month)
            )
            for month in range(5)
        ]
        chunks, report = DataLoader(LoadOptions(use_cache=False, parallel_workers=4)).load_many(
            paths
        )

        assert report.sources == 5
        assert [chunk.start for chunk in chunks] == sorted(chunk.start for chunk in chunks)

    def test_a_directory_loads_in_name_order(self, tmp_path: Path):
        for month in range(3):
            write_csv(
                tmp_path / f"EURUSD_H1_{month:02d}.csv", 20, start=BASE + timedelta(days=40 * month)
            )
        chunks, report = DataLoader(LoadOptions(use_cache=False)).load_directory(
            tmp_path, pattern="*.csv"
        )
        assert report.sources == 3
        assert len(concatenate(chunks)) == 60

    def test_an_empty_directory_is_refused(self, tmp_path: Path):
        (tmp_path / "empty").mkdir()
        with pytest.raises(ValidationError):
            DataLoader(LoadOptions(use_cache=False)).load_directory(tmp_path / "empty")

    def test_out_of_order_bars_fail_when_ordering_is_required(self, tmp_path: Path):
        path = tmp_path / "EURUSD_H1.csv"
        rows = ["Date,Open,High,Low,Close,Volume"]
        rows += [
            f"{BASE + timedelta(hours=h):%Y-%m-%d %H:%M},1.0,1.2,0.9,1.1,10" for h in (0, 5, 2, 7)
        ]
        path.write_text("\n".join(rows) + "\n", encoding="utf-8")

        loader = DataLoader(LoadOptions(use_cache=False, rows_per_chunk=2, require_sorted=True))
        with pytest.raises(DataIntegrityError):
            loader.load(path)

    def test_progress_is_reported_with_a_rate(self, csv_source: Path):
        reporter = RecordingProgress()
        DataLoader(LoadOptions(use_cache=False, rows_per_chunk=32), progress=reporter).load(
            csv_source
        )
        assert reporter.stages
        assert reporter.last is not None
        assert reporter.last.completed == 200

    def test_invalid_options_are_refused(self):
        with pytest.raises(ValidationError):
            LoadOptions(rows_per_chunk=0)
        with pytest.raises(ValidationError):
            LoadOptions(max_rejection_rate=2.0)
        with pytest.raises(ValidationError):
            LoadOptions(parallel_workers=0)


# ------------------------------------------------------------------------------
# Cache, checkpoints, progress, profile
# ------------------------------------------------------------------------------


class TestChunkCache:
    def test_a_second_load_is_served_from_cache(self, csv_source: Path):
        cache = ChunkCache()
        loader = DataLoader(LoadOptions(rows_per_chunk=64), cache=cache)
        loader.load(csv_source)
        _chunk, report = loader.load(csv_source)
        assert report.cache_hits == 1
        assert cache.statistics.hit_rate > 0

    def test_a_changed_source_invalidates_rather_than_serving(self, csv_source: Path):
        cache = ChunkCache()
        loader = DataLoader(LoadOptions(rows_per_chunk=64), cache=cache)
        loader.load(csv_source)

        write_csv(csv_source, 300)
        future = clock.time() + 10
        os.utime(csv_source, (future, future))

        _chunk, report = loader.load(csv_source)
        assert report.cache_hits == 0
        assert cache.statistics.invalidations == 1

    def test_the_key_covers_only_what_affects_the_read(self, csv_source: Path):
        # A different symbol label reads the same bytes the same way, so it must
        # not miss the cache; a different decimal mark must.
        first = resolve_spec(csv_source)
        assert first.with_overrides(symbol="OTHER").fingerprint() == first.fingerprint()
        rekeyed = first.with_overrides(
            dialect=first.dialect.__class__(source_format=SourceFormat.CSV, decimal=",")
        )
        assert rekeyed.fingerprint() != first.fingerprint()

    def test_eviction_is_least_recently_used(self, tmp_path: Path):
        from aqrp.data.profile import DatasetProfile  # noqa: PLC0415

        chunk = BarChunk.from_arrays(*zip(*list(bars(1000)), strict=True))
        cache = ChunkCache(capacity_bytes=chunk.nbytes * 2 + 10)
        specs = [resolve_spec(write_csv(tmp_path / f"S{i}_H1.csv", 5)) for i in range(3)]

        for spec in specs:
            cache.put(spec, [chunk], DatasetProfile(rows=1000))
        assert len(cache) == 2
        assert cache.statistics.evictions == 1
        assert cache.get(specs[0]) is None

    def test_an_entry_larger_than_the_cache_is_not_stored(self, csv_source: Path):
        from aqrp.data.profile import DatasetProfile  # noqa: PLC0415

        chunk = BarChunk.from_arrays(*zip(*list(bars(1000)), strict=True))
        cache = ChunkCache(capacity_bytes=1024)
        assert cache.put(resolve_spec(csv_source), [chunk], DatasetProfile()) is False

    def test_an_invalid_capacity_is_refused(self):
        with pytest.raises(ValidationError):
            ChunkCache(capacity_bytes=0)


class TestCheckpoints:
    def test_a_checkpoint_round_trips(self, tmp_path: Path):
        store = CheckpointStore(tmp_path)
        original = Checkpoint(spec_fingerprint="abc", rows_written=5000, chunks_written=3)
        store.write("abc", original)
        assert store.read("abc") == original

    def test_a_missing_checkpoint_returns_none(self, tmp_path: Path):
        assert CheckpointStore(tmp_path).read("nothing") is None

    def test_a_corrupt_checkpoint_returns_none_rather_than_raising(self, tmp_path: Path):
        # A corrupt checkpoint means the load starts over, which is correct and
        # recoverable; raising would leave the operator unable to load at all.
        store = CheckpointStore(tmp_path)
        store.path_for("abc").write_text("{not json", encoding="utf-8")
        assert store.read("abc") is None

    def test_a_newer_checkpoint_format_is_ignored(self, tmp_path: Path):
        store = CheckpointStore(tmp_path)
        store.path_for("abc").write_text(
            '{"version": 99, "spec_fingerprint": "abc"}', encoding="utf-8"
        )
        assert store.read("abc") is None

    def test_a_checkpoint_stops_applying_when_the_source_changes(
        self, csv_source: Path, tmp_path: Path
    ):
        store = CheckpointStore(tmp_path / "checkpoints")
        spec = resolve_spec(csv_source)
        checkpoint = store.snapshot(spec, rows=100, chunks=2)

        write_csv(csv_source, 400)
        usable, reason = checkpoint.applies_to(spec)
        assert not usable
        assert "size" in reason

    def test_a_checkpoint_applies_to_an_unchanged_source(self, csv_source: Path, tmp_path: Path):
        store = CheckpointStore(tmp_path / "checkpoints")
        spec = resolve_spec(csv_source)
        usable, reason = store.snapshot(spec, rows=100, chunks=2).applies_to(spec)
        assert usable
        assert "resuming" in reason

    def test_a_resumed_load_skips_what_is_done(self, csv_source: Path, tmp_path: Path):
        store = CheckpointStore(tmp_path / "checkpoints", interval_rows=50)
        spec = resolve_spec(csv_source)
        store.write(spec.fingerprint(), store.snapshot(spec, rows=150, chunks=3))

        loader = DataLoader(
            LoadOptions(use_cache=False, rows_per_chunk=32, resume=True, checkpoint_every_rows=50),
            checkpoints=store,
        )
        chunk, report = loader.load(csv_source)
        assert len(chunk) == 50
        assert report.resumed_rows == 150

    def test_a_completed_load_clears_its_checkpoint(self, csv_source: Path, tmp_path: Path):
        # A stale checkpoint would make the *next* load skip most of the file.
        store = CheckpointStore(tmp_path / "checkpoints", interval_rows=50)
        loader = DataLoader(
            LoadOptions(use_cache=False, rows_per_chunk=32, checkpoint_every_rows=50),
            checkpoints=store,
        )
        loader.load(csv_source)
        assert store.read(resolve_spec(csv_source).fingerprint()) is None

    def test_an_unsafe_key_is_refused(self, tmp_path: Path):
        store = CheckpointStore(tmp_path)
        for key in ("", "../escape", "a/b"):
            with pytest.raises(ValidationError):
                store.path_for(key)

    def test_pruning_keeps_the_most_recent(self, tmp_path: Path):
        store = CheckpointStore(tmp_path)
        for index in range(10):
            store.write(f"k{index}", Checkpoint(spec_fingerprint=f"k{index}"))
        assert store.prune(keep=3) == 7


class TestProgressReporting:
    def test_a_snapshot_derives_rate_and_eta(self):
        snapshot = ProgressSnapshot(completed=250, total=1000, elapsed_seconds=5.0)
        assert snapshot.fraction == 0.25
        assert snapshot.rate == pytest.approx(50.0)
        assert snapshot.eta_seconds == pytest.approx(15.0)

    def test_an_unknown_total_gives_no_eta(self):
        # A fabricated ETA is read as a commitment.
        snapshot = ProgressSnapshot(completed=250, elapsed_seconds=5.0)
        assert snapshot.fraction is None
        assert snapshot.eta_seconds is None

    def test_throttling_drops_updates_but_never_transitions(self):
        now = [0.0]
        inner = RecordingProgress()
        reporter = ThrottledProgress(inner, interval_seconds=1.0, clock=lambda: now[0])

        reporter.start("loading")
        for _ in range(10):
            reporter.advance(ProgressSnapshot(completed=1))
        now[0] = 5.0
        reporter.advance(ProgressSnapshot(completed=2))
        reporter.finish(ProgressSnapshot(completed=3))

        assert len(inner.snapshots) == 3
        assert inner.stages == ["loading"]

    def test_cancellation_is_idempotent_and_keeps_the_first_reason(self):
        token = CancellationToken()
        token.cancel("first")
        token.cancel("second")
        assert token.reason == "first"


class TestProfiling:
    def test_the_modal_interval_discovers_the_timeframe(self):
        profiler = DatasetProfiler()
        profiler.observe(BarChunk.from_arrays(*zip(*list(bars(500, step_minutes=5)), strict=True)))
        assert profiler.finish().modal_interval_seconds == 300

    def test_intervals_across_a_chunk_boundary_are_counted(self):
        # Omitting them would lose one interval per chunk, at exactly the
        # boundaries and therefore not at random.
        rows = list(bars(100))
        profiler = DatasetProfiler()
        profiler.observe(BarChunk.from_arrays(*zip(*rows[:50], strict=True)))
        profiler.observe(BarChunk.from_arrays(*zip(*rows[50:], strict=True)))
        assert sum(profiler.finish().intervals.values()) == 99

    def test_statistics_match_a_direct_computation(self):
        rows = list(bars(1000))
        chunk = BarChunk.from_arrays(*zip(*rows, strict=True))
        profiler = DatasetProfiler()
        for start in range(0, 1000, 128):
            profiler.observe(chunk.slice(start, start + 128))
        profile = profiler.finish()

        assert profile.rows == 1000
        assert profile.close.mean == pytest.approx(float(chunk.close.mean()), rel=1e-9)
        assert profile.close.standard_deviation == pytest.approx(
            float(chunk.close.std(ddof=1)), rel=1e-6
        )
        assert profile.close.minimum == pytest.approx(float(chunk.close.min()))

    def test_duplicates_and_reversals_are_counted(self):
        stamps = [BASE, BASE + timedelta(hours=1), BASE + timedelta(hours=1), BASE]
        chunk = BarChunk.from_arrays(stamps, [1.0] * 4, [2.0] * 4, [0.5] * 4, [1.5] * 4)
        profiler = DatasetProfiler()
        profiler.observe(chunk)
        profile = profiler.finish()
        assert profile.duplicates == 1
        assert profile.out_of_order == 1

    def test_percentiles_are_labelled_as_estimates(self):
        profiler = DatasetProfiler()
        profiler.observe(BarChunk.from_arrays(*zip(*list(bars(1000)), strict=True)))
        assert profiler.finish().describe()["percentiles_are_estimates"] is True

    def test_a_profile_is_identical_across_runs(self):
        # A profile is a property of the data, so two loads of one file must
        # not look like two datasets.
        rows = list(bars(5000))
        results = []
        for _ in range(2):
            profiler = DatasetProfiler()
            profiler.observe(BarChunk.from_arrays(*zip(*rows, strict=True)))
            results.append(profiler.finish().close.percentiles())
        assert results[0] == results[1]


# ------------------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------------------


def _reader(path: Path, **kwargs) -> DelimitedReader:
    """Build a delimited reader for a source, resolving its spec first."""
    spec = resolve_spec(path)
    return DelimitedReader(path, spec.dialect, spec.mapping, spec.timestamp_format, **kwargs)


def _columnar_reader(path: Path, spec):
    """Build a columnar reader for a source."""
    from aqrp.data.readers.columnar import ColumnarReader  # noqa: PLC0415

    return ColumnarReader(path, spec.dialect.source_format, spec.mapping)


class TestRejectionLog:
    def test_the_rate_is_relative_to_what_was_examined(self):
        log = RejectionLog()
        log.accept(999)
        log.reject(RejectionKind.SHORT_ROW, line=1)
        assert log.rate == pytest.approx(0.001)

    def test_samples_are_bounded(self):
        log = RejectionLog()
        for line in range(100):
            log.reject(RejectionKind.SHORT_ROW, line=line, text="x")
        assert log.counts[RejectionKind.SHORT_ROW] == 100
        assert len(log.samples[RejectionKind.SHORT_ROW]) <= 5

    def test_merging_keeps_the_sample_cap(self):
        first, second = RejectionLog(), RejectionLog()
        for log in (first, second):
            for line in range(10):
                log.reject(RejectionKind.SHORT_ROW, line=line)
        first.merge(second)
        assert first.total == 20
        assert len(first.samples[RejectionKind.SHORT_ROW]) <= 5

    def test_the_dominant_kind_names_the_likely_cause(self):
        log = RejectionLog()
        log.reject(RejectionKind.SHORT_ROW, line=1)
        for line in range(5):
            log.reject(RejectionKind.UNPARSEABLE_NUMBER, line=line)
        assert log.dominant_kind is RejectionKind.UNPARSEABLE_NUMBER
