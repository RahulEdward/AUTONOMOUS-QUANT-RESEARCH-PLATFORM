"""Unit tests for the reader edge cases the pipeline tests do not reach.

The integration suite drives every reader through the loader, which is how they
are actually used. These go at the readers directly, for the paths a healthy
pipeline never takes: an unreadable source, a column of the wrong SQL type, a
row the database returns as ``NULL``, a table name that is an injection
attempt.

**PostgreSQL is exercised only as far as a driverless environment allows.** The
connection path needs a server; what is testable here is that its absence is
reported as a `DatabaseError` naming what to install, rather than as an
``ImportError`` from inside a probe.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

from aqrp.core.errors import DatabaseError, ValidationError
from aqrp.data.columns import ColumnMapping, ColumnRole, infer_mapping
from aqrp.data.readers.base import chunk_capacity
from aqrp.data.readers.columnar import ColumnarReader, read_schema, write_chunks
from aqrp.data.readers.relational import (
    RelationalReader,
    list_tables,
    table_columns,
)
from aqrp.domain.chunks import BarChunk

START = datetime(2015, 1, 20, tzinfo=UTC)


def bar_rows(count: int = 200) -> list[tuple[str, float, float, float, float, float]]:
    """Return clean rows as a SQLite table would hold them."""
    rows = []
    for index in range(count):
        moment = START + timedelta(hours=index)
        price = 1.1000 + index / 100_000
        rows.append(
            (
                moment.strftime("%Y-%m-%d %H:%M:%S"),
                price,
                price + 0.0002,
                price - 0.0002,
                price + 0.0001,
                float(1000 + index),
            )
        )
    return rows


def make_database(
    path: Path,
    *,
    table: str = "bars",
    columns: str = "timestamp TEXT, open REAL, high REAL, low REAL, close REAL, volume REAL",
    rows: list[tuple] | None = None,
) -> Path:
    """Write a SQLite database holding one table and return its path."""
    connection = sqlite3.connect(path)
    connection.execute(f"CREATE TABLE {table} ({columns})")
    payload = bar_rows() if rows is None else rows
    if payload:
        placeholders = ", ".join("?" * len(payload[0]))
        # The table name is a literal from this file, never external input;
        # the values are bound. S608 cannot tell the difference.
        connection.executemany(
            f"INSERT INTO {table} VALUES ({placeholders})",  # noqa: S608
            payload,
        )
    connection.commit()
    connection.close()
    return path


@pytest.fixture
def database(tmp_path: Path) -> Path:
    """Return a clean SQLite source of 200 hourly bars."""
    return make_database(tmp_path / "vendor.sqlite3")


@pytest.fixture
def mapping(database: Path) -> ColumnMapping:
    """Return the mapping inferred from the fixture database."""
    return infer_mapping(table_columns(database, "bars"))


# ------------------------------------------------------------------------------
# Shared reader helpers
# ------------------------------------------------------------------------------


class TestChunkCapacity:
    def test_no_budget_means_the_requested_size(self):
        assert chunk_capacity(65_536, 0, 900_000) == 65_536

    def test_a_budget_smaller_than_a_chunk_shrinks_the_chunk(self):
        assert chunk_capacity(65_536, 500, 0) == 500

    def test_the_last_chunk_is_exactly_what_remains(self):
        # Otherwise a limit of 500 with a chunk size of 64 returns 512.
        assert chunk_capacity(64, 500, 480) == 20


# ------------------------------------------------------------------------------
# Relational
# ------------------------------------------------------------------------------


class TestRelationalDiscovery:
    def test_tables_are_listed_alphabetically(self, tmp_path: Path):
        path = tmp_path / "many.sqlite3"
        connection = sqlite3.connect(path)
        for name in ("zeta", "alpha", "middle"):
            connection.execute(f"CREATE TABLE {name} (a INTEGER)")
        connection.commit()
        connection.close()
        assert list_tables(path) == ["alpha", "middle", "zeta"]

    def test_sqlite_internal_tables_are_hidden(self, tmp_path: Path):
        # A vendor's file has a `sqlite_sequence`; offering it as a candidate
        # bar table is noise.
        path = tmp_path / "auto.sqlite3"
        connection = sqlite3.connect(path)
        connection.execute("CREATE TABLE bars (id INTEGER PRIMARY KEY AUTOINCREMENT, a REAL)")
        connection.execute("INSERT INTO bars (a) VALUES (1.0)")
        connection.commit()
        connection.close()
        assert list_tables(path) == ["bars"]

    def test_a_missing_database_is_refused(self, tmp_path: Path):
        with pytest.raises(DatabaseError):
            list_tables(tmp_path / "absent.sqlite3")

    def test_a_file_that_is_not_a_database_is_refused(self, tmp_path: Path):
        path = tmp_path / "not_really.sqlite3"
        path.write_text("plain text", encoding="utf-8")
        with pytest.raises(DatabaseError):
            list_tables(path)

    def test_columns_are_returned_in_declaration_order(self, database: Path):
        assert table_columns(database, "bars") == [
            "timestamp",
            "open",
            "high",
            "low",
            "close",
            "volume",
        ]

    def test_an_absent_table_is_refused(self, database: Path):
        with pytest.raises(ValidationError):
            table_columns(database, "nonexistent")

    def test_an_injection_attempt_is_refused_as_an_identifier(self, database: Path):
        # The table name reaches SQL as an identifier, which cannot be
        # parameterised. It is validated instead, at the boundary.
        with pytest.raises(ValidationError):
            table_columns(database, "bars; DROP TABLE bars")

    def test_a_reader_refuses_an_unsafe_table_name_at_construction(
        self, database: Path, mapping: ColumnMapping
    ):
        with pytest.raises(ValidationError):
            RelationalReader(database, "bars--", mapping)


class TestRelationalReading:
    def test_the_source_is_described_without_reading_it(
        self, database: Path, mapping: ColumnMapping
    ):
        info = RelationalReader(database, "bars", mapping).inspect()
        assert info.estimated_rows == 200
        assert info.exact  # a database can count; a CSV can only extrapolate
        assert "timestamp" in info.columns

    def test_rows_stream_in_timestamp_order(self, database: Path, mapping: ColumnMapping):
        reader = RelationalReader(database, "bars", mapping)
        chunks = list(reader.read(rows_per_chunk=64))
        assert sum(len(chunk) for chunk in chunks) == 200
        assert all(chunk.is_sorted for chunk in chunks)
        assert reader.rejections.total == 0

    def test_a_row_budget_is_honoured_exactly(self, database: Path, mapping: ColumnMapping):
        reader = RelationalReader(database, "bars", mapping, max_rows=50)
        assert sum(len(chunk) for chunk in reader.read(rows_per_chunk=64)) == 50

    def test_skipped_rows_resume_where_a_load_stopped(self, database: Path, mapping: ColumnMapping):
        full = list(RelationalReader(database, "bars", mapping).read())
        rest = list(RelationalReader(database, "bars", mapping, skip_rows=150).read())
        assert sum(len(chunk) for chunk in rest) == 50
        assert rest[0].start == full[0].slice(150).start

    def test_a_missing_database_is_refused(self, tmp_path: Path, mapping: ColumnMapping):
        reader = RelationalReader(tmp_path / "absent.sqlite3", "bars", mapping)
        with pytest.raises(DatabaseError):
            list(reader.read())

    def test_an_absent_table_is_refused_when_read(self, database: Path, mapping: ColumnMapping):
        reader = RelationalReader(database, "no_such_table", mapping)
        with pytest.raises(DatabaseError):
            list(reader.read())

    def test_a_where_clause_narrows_the_read(self, database: Path, mapping: ColumnMapping):
        reader = RelationalReader(database, "bars", mapping, where=("close > ?", [1.10100]))
        rows = sum(len(chunk) for chunk in reader.read())
        assert 0 < rows < 200


class TestRelationalRejections:
    def test_a_null_price_is_rejected_rather_than_read_as_zero(self, tmp_path: Path):
        rows = bar_rows(50)
        rows[10] = (rows[10][0], None, *rows[10][2:])
        path = make_database(tmp_path / "nulls.sqlite3", rows=rows)
        reader = RelationalReader(path, "bars", infer_mapping(table_columns(path, "bars")))
        chunks = list(reader.read())
        assert sum(len(chunk) for chunk in chunks) == 49
        assert reader.rejections.total == 1

    def test_a_null_volume_reads_as_no_volume(self, tmp_path: Path):
        # A venue that does not report volume is normal; the bar is still real.
        rows = bar_rows(50)
        rows[10] = (*rows[10][:5], None)
        path = make_database(tmp_path / "novol.sqlite3", rows=rows)
        reader = RelationalReader(path, "bars", infer_mapping(table_columns(path, "bars")))
        chunk = next(iter(reader.read()))
        assert float(chunk.volume[10]) == 0.0
        assert reader.rejections.total == 0

    def test_an_unparseable_timestamp_is_rejected(self, tmp_path: Path):
        rows = bar_rows(50)
        rows[10] = ("not a timestamp", *rows[10][1:])
        path = make_database(tmp_path / "badtime.sqlite3", rows=rows)
        reader = RelationalReader(path, "bars", infer_mapping(table_columns(path, "bars")))
        list(reader.read())
        assert reader.rejections.total == 1

    def test_a_future_timestamp_is_rejected(self, tmp_path: Path):
        rows = bar_rows(50)
        rows[10] = ("2999-01-01 00:00:00", *rows[10][1:])
        path = make_database(tmp_path / "future.sqlite3", rows=rows)
        reader = RelationalReader(path, "bars", infer_mapping(table_columns(path, "bars")))
        list(reader.read())
        assert reader.rejections.total == 1

    def test_an_impossible_bar_is_rejected(self, tmp_path: Path):
        rows = bar_rows(50)
        rows[10] = (rows[10][0], 1.1, 0.9, 1.2, 1.1, 100.0)  # high below low
        path = make_database(tmp_path / "ohlc.sqlite3", rows=rows)
        reader = RelationalReader(path, "bars", infer_mapping(table_columns(path, "bars")))
        list(reader.read())
        assert reader.rejections.total == 1

    def test_a_negative_price_is_rejected(self, tmp_path: Path):
        rows = bar_rows(50)
        rows[10] = (rows[10][0], -1.0, 1.2, -1.0, 1.1, 100.0)
        path = make_database(tmp_path / "negative.sqlite3", rows=rows)
        reader = RelationalReader(path, "bars", infer_mapping(table_columns(path, "bars")))
        list(reader.read())
        assert reader.rejections.total == 1

    def test_a_negative_volume_is_rejected(self, tmp_path: Path):
        rows = bar_rows(50)
        rows[10] = (*rows[10][:5], -5.0)
        path = make_database(tmp_path / "negvol.sqlite3", rows=rows)
        reader = RelationalReader(path, "bars", infer_mapping(table_columns(path, "bars")))
        list(reader.read())
        assert reader.rejections.total == 1


class TestRelationalTimestampForms:
    def test_an_epoch_column_is_read(self, tmp_path: Path):
        rows = [
            (int((START + timedelta(hours=index)).timestamp()), 1.1, 1.2, 1.0, 1.15, 100.0)
            for index in range(50)
        ]
        path = make_database(
            tmp_path / "epoch.sqlite3",
            columns="timestamp INTEGER, open REAL, high REAL, low REAL, close REAL, volume REAL",
            rows=rows,
        )
        reader = RelationalReader(path, "bars", infer_mapping(table_columns(path, "bars")))
        chunk = next(iter(reader.read()))
        assert chunk.start == START

    def test_a_split_date_and_time_are_combined(self, tmp_path: Path):
        rows = [
            (
                (START + timedelta(hours=index)).strftime("%Y-%m-%d"),
                (START + timedelta(hours=index)).strftime("%H:%M:%S"),
                1.1,
                1.2,
                1.0,
                1.15,
                100.0,
            )
            for index in range(50)
        ]
        path = make_database(
            tmp_path / "split.sqlite3",
            columns=(
                "date TEXT, time TEXT, open REAL, high REAL, low REAL, close REAL, volume REAL"
            ),
            rows=rows,
        )
        mapping = infer_mapping(table_columns(path, "bars"))
        assert mapping.has_split_timestamp

        chunk = next(iter(RelationalReader(path, "bars", mapping).read()))
        assert len(chunk) == 50
        assert chunk.start == START

    def test_a_time_that_does_not_parse_rejects_the_row(self, tmp_path: Path):
        rows = [
            (
                (START + timedelta(hours=index)).strftime("%Y-%m-%d"),
                "not a time" if index == 5 else (START + timedelta(hours=index)).strftime("%H:%M"),
                1.1,
                1.2,
                1.0,
                1.15,
                100.0,
            )
            for index in range(50)
        ]
        path = make_database(
            tmp_path / "badsplit.sqlite3",
            columns=(
                "date TEXT, time TEXT, open REAL, high REAL, low REAL, close REAL, volume REAL"
            ),
            rows=rows,
        )
        reader = RelationalReader(path, "bars", infer_mapping(table_columns(path, "bars")))
        list(reader.read())
        assert reader.rejections.total == 1


class TestPostgresWithoutADriver:
    def test_the_missing_driver_is_named_rather_than_raised_through(self, mapping: ColumnMapping):
        # Whether this path runs depends on the environment. When no driver is
        # installed the platform must say which one to install; when one is
        # installed the connection fails against a DSN pointing nowhere. Both
        # are `DatabaseError`, which is the contract being asserted.
        reader = RelationalReader(
            Path("unused"),
            "bars",
            mapping,
            dsn="postgresql://nobody@127.0.0.1:1/nothing",
        )
        assert reader.is_postgres
        with pytest.raises(DatabaseError) as caught:
            list(reader.read())
        assert "postgres" in str(caught.value).lower()


# ------------------------------------------------------------------------------
# Columnar
# ------------------------------------------------------------------------------


def sample_chunk(count: int = 200) -> BarChunk:
    """Return a clean chunk built directly."""
    index = np.arange(count, dtype="float64")
    close = 1.1000 + index / 100_000
    stamps = np.datetime64(START.replace(tzinfo=None), "ns") + (
        index.astype("int64") * 3600 * 1_000_000_000
    ).astype("timedelta64[ns]")
    return BarChunk(
        timestamps=stamps,
        open=close.copy(),
        high=close + 0.0002,
        low=close - 0.0002,
        close=close.copy(),
        volume=1000.0 + index,
    )


class TestColumnarWriting:
    @pytest.mark.parametrize("source_format", ["parquet", "feather"])
    def test_a_chunk_round_trips_unchanged(self, tmp_path: Path, source_format: str):
        path = tmp_path / f"bars.{source_format}"
        chunk = sample_chunk()
        assert write_chunks(path, [chunk], source_format=source_format) == 200

        mapping = infer_mapping(read_schema(path, source_format))
        reloaded = next(iter(ColumnarReader(path, source_format, mapping).read()))
        assert reloaded == chunk

    @pytest.mark.parametrize("source_format", ["parquet", "feather"])
    def test_many_chunks_write_as_one_file(self, tmp_path: Path, source_format: str):
        # The streaming write: a forty-gigabyte conversion must never hold the
        # whole series to write it.
        path = tmp_path / f"many.{source_format}"
        parts = [sample_chunk().slice(start, start + 50) for start in range(0, 200, 50)]
        assert write_chunks(path, parts, source_format=source_format) == 200

        mapping = infer_mapping(read_schema(path, source_format))
        rows = sum(len(part) for part in ColumnarReader(path, source_format, mapping).read())
        assert rows == 200

    def test_writing_nothing_produces_a_readable_empty_file(self, tmp_path: Path):
        path = tmp_path / "empty.parquet"
        assert write_chunks(path, [], source_format="parquet") == 0
        assert path.exists()

    def test_an_unknown_target_format_is_refused(self, tmp_path: Path):
        with pytest.raises(ValidationError):
            write_chunks(tmp_path / "bars.xyz", [sample_chunk()], source_format="xyz")

    def test_the_written_schema_names_every_role(self, tmp_path: Path):
        path = tmp_path / "bars.parquet"
        write_chunks(path, [sample_chunk()], source_format="parquet")
        assert read_schema(path, "parquet") == [
            "timestamp",
            "open",
            "high",
            "low",
            "close",
            "volume",
        ]


class TestColumnarReading:
    @pytest.fixture
    def parquet(self, tmp_path: Path) -> Path:
        """Return a Parquet file of 200 bars."""
        path = tmp_path / "bars.parquet"
        write_chunks(path, [sample_chunk()], source_format="parquet")
        return path

    def test_the_source_is_described_exactly(self, parquet: Path):
        mapping = infer_mapping(read_schema(parquet, "parquet"))
        info = ColumnarReader(parquet, "parquet", mapping).inspect()
        assert info.estimated_rows == 200
        assert info.exact  # Parquet stores the count in its footer
        assert info.size_bytes > 0

    def test_a_row_budget_truncates_the_last_chunk(self, parquet: Path):
        mapping = infer_mapping(read_schema(parquet, "parquet"))
        reader = ColumnarReader(parquet, "parquet", mapping, max_rows=70)
        assert sum(len(part) for part in reader.read(rows_per_chunk=64)) == 70

    def test_skipped_rows_resume_where_a_load_stopped(self, parquet: Path):
        mapping = infer_mapping(read_schema(parquet, "parquet"))
        rest = list(ColumnarReader(parquet, "parquet", mapping, skip_rows=150).read())
        assert sum(len(part) for part in rest) == 50

    def test_a_missing_file_is_refused(self, tmp_path: Path):
        mapping = infer_mapping(["timestamp", "open", "high", "low", "close", "volume"])
        with pytest.raises(ValidationError):
            ColumnarReader(tmp_path / "absent.parquet", "parquet", mapping).inspect()

    def test_a_truncated_file_is_refused(self, parquet: Path):
        payload = parquet.read_bytes()
        parquet.write_bytes(payload[: len(payload) // 2])
        mapping = infer_mapping(["timestamp", "open", "high", "low", "close", "volume"])
        with pytest.raises(ValidationError):
            list(ColumnarReader(parquet, "parquet", mapping).read())

    def test_a_column_the_mapping_does_not_name_is_ignored(self, tmp_path: Path):
        # A vendor's own field must not stop the read, and must not be silently
        # mistaken for one of the roles.
        import pyarrow as pa  # noqa: PLC0415 - only this test writes raw Arrow
        import pyarrow.parquet as pq  # noqa: PLC0415

        chunk = sample_chunk(50)
        table = pa.table(
            {
                "timestamp": pa.array(chunk.timestamps),
                "open": pa.array(chunk.open),
                "high": pa.array(chunk.high),
                "low": pa.array(chunk.low),
                "close": pa.array(chunk.close),
                "volume": pa.array(chunk.volume),
                "vendor_note": pa.array(["ok"] * 50),
            }
        )
        path = tmp_path / "extra.parquet"
        pq.write_table(table, path)

        mapping = infer_mapping(read_schema(path, "parquet"))
        assert "vendor_note" in mapping.extras
        assert mapping.index(ColumnRole.CLOSE) == 4

        reloaded = next(iter(ColumnarReader(path, "parquet", mapping).read()))
        assert len(reloaded) == 50

    def test_an_epoch_timestamp_column_is_read(self, tmp_path: Path):
        import pyarrow as pa  # noqa: PLC0415 - only this test writes raw Arrow
        import pyarrow.parquet as pq  # noqa: PLC0415

        seconds = [int((START + timedelta(hours=index)).timestamp()) for index in range(50)]
        table = pa.table(
            {
                "timestamp": pa.array(seconds, type=pa.int64()),
                "open": pa.array([1.1] * 50),
                "high": pa.array([1.2] * 50),
                "low": pa.array([1.0] * 50),
                "close": pa.array([1.15] * 50),
                "volume": pa.array([100.0] * 50),
            }
        )
        path = tmp_path / "epoch.parquet"
        pq.write_table(table, path)

        mapping = infer_mapping(read_schema(path, "parquet"))
        chunk = next(iter(ColumnarReader(path, "parquet", mapping).read()))
        assert chunk.start == START

    def test_a_row_carrying_a_null_price_is_rejected(self, tmp_path: Path):
        import pyarrow as pa  # noqa: PLC0415 - only this test writes raw Arrow
        import pyarrow.parquet as pq  # noqa: PLC0415

        chunk = sample_chunk(50)
        opens = list(chunk.open)
        opens[10] = None
        table = pa.table(
            {
                "timestamp": pa.array(chunk.timestamps),
                "open": pa.array(opens, type=pa.float64()),
                "high": pa.array(chunk.high),
                "low": pa.array(chunk.low),
                "close": pa.array(chunk.close),
                "volume": pa.array(chunk.volume),
            }
        )
        path = tmp_path / "nulls.parquet"
        pq.write_table(table, path)

        mapping = infer_mapping(read_schema(path, "parquet"))
        reader = ColumnarReader(path, "parquet", mapping)
        rows = sum(len(part) for part in reader.read())
        assert rows == 49
        assert reader.rejections.total == 1
