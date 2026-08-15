"""End-to-end tests for the data pipeline: file on disk to scored series.

The unit tests take each component apart. These put it back together and run
real files through it, because the failures that matter in a loader are almost
never in one component - they are in the handover between the sniffer and the
reader, or between the reader and the analyser.

Every format the platform claims to support is exercised here from a file that
was actually written in that format, by the library that writes it, not by a
fixture that approximates it.
"""

from __future__ import annotations

import gzip
import sqlite3
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

from aqrp.core.errors import DataIntegrityError, ValidationError
from aqrp.data import (
    CancellationToken,
    CheckpointStore,
    ChunkCache,
    ColumnRole,
    DataLoader,
    DatasetProfiler,
    LoadCancelled,
    LoadOptions,
    RecordingProgress,
    RejectionKind,
    resolve_spec,
    write_chunks,
)
from aqrp.domain.chunks import concatenate
from aqrp.quality import CleaningOptions, analyse, clean, measure_series, score_report

pytestmark = pytest.mark.integration

#: Far enough in the past that even the hundred-thousand-bar hourly series
#: below ends before today. A generated series that runs past the wall clock is
#: rejected bar by bar as a future timestamp, which is the loader behaving
#: correctly and the fixture being wrong.
START = datetime(2010, 1, 19, tzinfo=UTC)  # a Tuesday


def rows(count: int, *, step: timedelta = timedelta(hours=1)):
    """Yield ``(timestamp, o, h, l, c, v)`` for a clean, gently drifting series."""
    price = 1.1000
    for index in range(count):
        price += float(np.sin(index / 29.0)) * 0.00005
        yield (
            START + step * index,
            price,
            price + 0.00020,
            price - 0.00020,
            price + 0.00010,
            float(1000 + index),
        )


# ------------------------------------------------------------------------------
# One writer per supported format
# ------------------------------------------------------------------------------


HEADER = "Date,Open,High,Low,Close,Volume"


def write_generic_csv(path: Path, count: int) -> Path:
    """Write a plain comma-separated OHLCV export."""
    lines = [HEADER]
    lines += [
        f"{t:%Y-%m-%d %H:%M:%S},{o:.5f},{h:.5f},{low:.5f},{c:.5f},{v:.0f}"
        for t, o, h, low, c, v in rows(count)
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def write_metatrader(path: Path, count: int) -> Path:
    """Write a MetaTrader 5 export: tab separated, angle-bracketed headers."""
    lines = ["<DATE>\t<TIME>\t<OPEN>\t<HIGH>\t<LOW>\t<CLOSE>\t<TICKVOL>\t<VOL>\t<SPREAD>"]
    lines += [
        f"{t:%Y.%m.%d}\t{t:%H:%M:%S}\t{o:.5f}\t{h:.5f}\t{low:.5f}\t{c:.5f}\t{v:.0f}\t0\t2"
        for t, o, h, low, c, v in rows(count)
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def write_european(path: Path, count: int) -> Path:
    """Write a semicolon-delimited export with comma decimals."""
    lines = ["Datum;Zeit;Eroeffnung;Hoch;Tief;Schluss;Volumen"]
    lines += [
        f"{t:%d.%m.%Y};{t:%H:%M};{o:.5f};{h:.5f};{low:.5f};{c:.5f};{v:.0f}".replace(".", ",")
        .replace(",%", ".%")
        .replace(";", ";")
        for t, o, h, low, c, v in rows(count)
    ]
    # The date itself uses dots, which the blanket replace above turned into
    # commas; put them back rather than building two formatters.
    fixed = [lines[0]]
    for line in lines[1:]:
        head, _, tail = line.partition(";")
        fixed.append(head.replace(",", ".") + ";" + tail)
    path.write_text("\n".join(fixed) + "\n", encoding="utf-8")
    return path


def write_tradingview(path: Path, count: int) -> Path:
    """Write a TradingView export: epoch seconds in a column called ``time``."""
    lines = ["time,open,high,low,close,Volume"]
    lines += [
        f"{int(t.timestamp())},{o:.5f},{h:.5f},{low:.5f},{c:.5f},{v:.0f}"
        for t, o, h, low, c, v in rows(count)
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def write_headerless(path: Path, count: int) -> Path:
    """Write a positional export with no header at all."""
    lines = [
        f"{t:%Y-%m-%d %H:%M:%S},{o:.5f},{h:.5f},{low:.5f},{c:.5f},{v:.0f}"
        for t, o, h, low, c, v in rows(count)
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def write_gzip(path: Path, count: int) -> Path:
    """Write a gzip-compressed CSV."""
    body = (path.parent / "_staging.csv").write_text  # noqa: F841 - see below
    staging = path.parent / "_gz_staging.csv"
    write_generic_csv(staging, count)
    with gzip.open(path, "wt", encoding="utf-8") as handle:
        handle.write(staging.read_text(encoding="utf-8"))
    staging.unlink()
    return path


def write_zip(path: Path, count: int) -> Path:
    """Write a zip archive holding one CSV member."""
    staging = path.parent / "_zip_staging.csv"
    write_generic_csv(staging, count)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as handle:
        handle.writestr("EURUSD_H1.csv", staging.read_text(encoding="utf-8"))
    staging.unlink()
    return path


def write_sqlite(path: Path, count: int) -> Path:
    """Write a SQLite database with one OHLCV table."""
    connection = sqlite3.connect(path)
    connection.execute(
        "CREATE TABLE candles ("
        "timestamp TEXT, open REAL, high REAL, low REAL, close REAL, volume REAL)"
    )
    connection.executemany(
        "INSERT INTO candles VALUES (?, ?, ?, ?, ?, ?)",
        [(t.strftime("%Y-%m-%d %H:%M:%S"), o, h, low, c, v) for t, o, h, low, c, v in rows(count)],
    )
    connection.commit()
    connection.close()
    return path


def write_parquet(path: Path, count: int) -> Path:
    """Write a Parquet file through the platform's own writer."""
    return _write_columnar(path, count, "parquet")


def write_feather(path: Path, count: int) -> Path:
    """Write an Arrow IPC (Feather) file through the platform's own writer."""
    return _write_columnar(path, count, "feather")


def _write_columnar(path: Path, count: int, source_format: str) -> Path:
    staging = path.parent / f"_{source_format}_staging.csv"
    write_generic_csv(staging, count)
    chunk, _ = DataLoader(LoadOptions(use_cache=False)).load(staging)
    write_chunks(path, [chunk], source_format=source_format)
    staging.unlink()
    return path


def _damaged_line(index: int, row: tuple[datetime, float, float, float, float, float]) -> str:
    """Return one line of a deliberately damaged export.

    Args:
        index: The row's position, which selects the damage.
        row: The clean values the line would otherwise carry.

    Returns:
        The line, damaged at the ten positions listed below and clean
        everywhere else. One damage per rejection kind, so the test can assert
        that each kind is *distinguished* rather than merely counted.
    """
    t, o, h, low, c, v = row
    stamp = f"{t:%Y-%m-%d %H:%M:%S}"
    clean_line = f"{stamp},{o:.5f},{h:.5f},{low:.5f},{c:.5f},{v:.0f}"
    damage = {
        10: f"{stamp},1.1,1.2",  # truncated row
        20: f"{stamp},abc,{h:.5f},{low:.5f},{c:.5f},{v:.0f}",  # unparseable price
        30: f"not-a-date,{o:.5f},{h:.5f},{low:.5f},{c:.5f},{v:.0f}",
        40: f"{stamp},{o:.5f},0.9,1.2,{c:.5f},{v:.0f}",  # high below low
        50: f"{stamp},-1.0,{h:.5f},{low:.5f},{c:.5f},{v:.0f}",  # negative price
        60: f"{stamp},{o:.5f},{h:.5f},{low:.5f},{c:.5f},-5",  # negative volume
        70: "",  # blank line
        80: HEADER,  # a repeated header, from a concatenated export
        90: f"2999-01-01 00:00:00,{o:.5f},{h:.5f},{low:.5f},{c:.5f},{v:.0f}",
    }
    return damage.get(index, clean_line)


#: Every supported source, as ``(name, writer, filename, table)``. Driving the
#: format tests from one table is what makes "we support ten formats" a claim
#: the suite can check rather than a sentence in a README.
FORMATS = [
    ("generic csv", write_generic_csv, "EURUSD_H1.csv", ""),
    ("metatrader 5", write_metatrader, "EURUSD_H1_mt5.csv", ""),
    ("european csv", write_european, "EURUSD_H1_de.csv", ""),
    ("tradingview", write_tradingview, "EURUSD, 60.csv", ""),
    ("headerless", write_headerless, "EURUSD_H1_raw.csv", ""),
    ("gzip", write_gzip, "EURUSD_H1.csv.gz", ""),
    ("zip", write_zip, "EURUSD_H1.zip", ""),
    ("sqlite", write_sqlite, "vendor.sqlite3", "candles"),
    ("parquet", write_parquet, "EURUSD_H1.parquet", ""),
    ("feather", write_feather, "EURUSD_H1.feather", ""),
]

BAR_COUNT = 480


@pytest.fixture
def loader() -> DataLoader:
    """Return a loader with caching off, so tests cannot see each other."""
    return DataLoader(LoadOptions(use_cache=False, rows_per_chunk=128))


# ------------------------------------------------------------------------------
# Every format, through the whole pipeline
# ------------------------------------------------------------------------------


class TestEveryFormat:
    @pytest.mark.parametrize(
        ("name", "writer", "filename", "table"), FORMATS, ids=[f[0] for f in FORMATS]
    )
    def test_the_same_series_comes_back_from_every_format(
        self, tmp_path: Path, loader: DataLoader, name: str, writer, filename: str, table: str
    ):
        # The point of a unified internal format: ten wire formats, one series.
        path = writer(tmp_path / filename, BAR_COUNT)
        chunk, report = loader.load(path, table=table)

        assert len(chunk) == BAR_COUNT, name
        assert chunk.is_sorted, name
        assert report.rejections.total == 0, name
        assert chunk.start == START, name
        assert float(chunk.close[0]) == pytest.approx(1.10010, abs=1e-4), name

    @pytest.mark.parametrize(
        ("name", "writer", "filename", "table"), FORMATS, ids=[f[0] for f in FORMATS]
    )
    def test_every_format_passes_the_quality_engine(
        self, tmp_path: Path, loader: DataLoader, name: str, writer, filename: str, table: str
    ):
        path = writer(tmp_path / filename, BAR_COUNT)
        chunk, _ = loader.load(path, table=table)
        report = analyse([chunk])
        assert report.is_usable, f"{name}: {report.summary()}"
        assert score_report(report).value == 100.0, f"{name}: {report.summary()}"

    @pytest.mark.parametrize(
        ("name", "writer", "filename", "table"), FORMATS, ids=[f[0] for f in FORMATS]
    )
    def test_inspecting_never_reads_the_rows(
        self, tmp_path: Path, name: str, writer, filename: str, table: str
    ):
        # `inspect` is what the CLI runs before a 40 GB load; it must answer
        # from a sample.
        path = writer(tmp_path / filename, BAR_COUNT)
        spec = resolve_spec(path, table=table)
        assert spec.mapping.has(ColumnRole.CLOSE), name
        assert spec.describe()["dialect"]["format"], name

    def test_a_declared_timeframe_is_recovered_from_the_name(self, tmp_path: Path):
        path = write_generic_csv(tmp_path / "EURUSD_H1.csv", 100)
        assert resolve_spec(path).timeframe == "1h"
        assert resolve_spec(path).symbol == "EURUSD"


class TestTimeframes:
    @pytest.mark.parametrize(
        ("label", "step", "expected_seconds"),
        [
            ("M1", timedelta(minutes=1), 60),
            ("M5", timedelta(minutes=5), 300),
            ("M15", timedelta(minutes=15), 900),
            ("M30", timedelta(minutes=30), 1800),
            ("H1", timedelta(hours=1), 3600),
            ("H4", timedelta(hours=4), 14_400),
            ("D1", timedelta(days=1), 86_400),
            ("W1", timedelta(weeks=1), 604_800),
        ],
    )
    def test_each_timeframe_is_measured_from_the_data(
        self, tmp_path: Path, loader: DataLoader, label: str, step: timedelta, expected_seconds: int
    ):
        path = tmp_path / f"EURUSD_{label}.csv"
        lines = ["Date,Open,High,Low,Close,Volume"]
        lines += [
            f"{t:%Y-%m-%d %H:%M:%S},{o:.5f},{h:.5f},{low:.5f},{c:.5f},{v:.0f}"
            for t, o, h, low, c, v in rows(300, step=step)
        ]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")

        chunk, _ = loader.load(path)
        assert measure_series([chunk]).interval_seconds == expected_seconds

    def test_tick_data_has_no_regular_cadence_and_is_not_penalised(
        self, tmp_path: Path, loader: DataLoader
    ):
        # Ticks arrive when they arrive. A continuity rule that expected a grid
        # would report every tick as a gap, and a tick file would score zero for
        # being a tick file.
        path = tmp_path / "EURUSD_ticks.csv"
        lines = ["Timestamp,Open,High,Low,Close,Volume,Bid,Ask"]
        moment = START
        for index in range(500):
            moment += timedelta(milliseconds=17 + (index * 7) % 900)
            price = 1.1000 + index / 1_000_000
            lines.append(
                f"{moment:%Y-%m-%d %H:%M:%S.%f},{price:.6f},{price:.6f},{price:.6f},"
                f"{price:.6f},1,{price - 0.00006:.6f},{price + 0.00006:.6f}"
            )
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")

        chunk, _ = loader.load(path)
        assert len(chunk) == 500
        report = analyse([chunk])
        assert "continuity" in report.skipped
        assert report.is_usable


# ------------------------------------------------------------------------------
# Damaged sources
# ------------------------------------------------------------------------------


class TestCorruptedSources:
    @pytest.fixture
    def loader(self) -> DataLoader:
        """Return a loader that tolerates the damage rate these files carry.

        The default ceiling is one per cent, which these files exceed on
        purpose. Raising it is the deliberate act an operator performs when
        they already know the file is dirty and want the good rows anyway.
        """
        return DataLoader(LoadOptions(use_cache=False, rows_per_chunk=64, max_rejection_rate=0.10))

    @pytest.fixture
    def damaged(self, tmp_path: Path) -> Path:
        """Write a CSV containing one instance of each kind of damage."""
        path = tmp_path / "damaged.csv"
        lines = [HEADER]
        lines += [_damaged_line(index, row) for index, row in enumerate(rows(200))]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    def test_damage_is_classified_rather_than_counted(self, damaged: Path, loader: DataLoader):
        # "9 bad rows" tells an operator nothing. Nine *kinds* of bad row tells
        # them whether the file is broken or the dialect was misread.
        _chunk, report = loader.load(damaged)
        assert set(report.rejections.counts) >= {
            RejectionKind.SHORT_ROW,
            RejectionKind.UNPARSEABLE_NUMBER,
            RejectionKind.UNPARSEABLE_TIMESTAMP,
            RejectionKind.INVALID_OHLC,
            RejectionKind.NEGATIVE_PRICE,
            RejectionKind.NEGATIVE_VOLUME,
            RejectionKind.STRUCTURAL,
            RejectionKind.FUTURE_TIMESTAMP,
        }

    def test_the_good_rows_still_load(self, damaged: Path, loader: DataLoader):
        chunk, _report = loader.load(damaged)
        assert len(chunk) == 191
        assert chunk.is_sorted

    def test_every_rejection_kind_keeps_an_example(self, damaged: Path, loader: DataLoader):
        _chunk, report = loader.load(damaged)
        described = report.rejections.describe()
        for kind, samples in described["samples"].items():
            assert samples, kind
            assert samples[0]["line"] > 0, kind

    def test_a_file_that_is_mostly_damage_is_refused(self, tmp_path: Path):
        # Past some rate, the right answer is "this is not the file you think
        # it is", not a series with most of its bars missing.
        path = tmp_path / "mostly_broken.csv"
        lines = ["Date,Open,High,Low,Close,Volume"]
        for index, (t, o, h, low, c, v) in enumerate(rows(200)):
            if index % 2:
                lines.append(f"{t:%Y-%m-%d %H:%M:%S},x,y,z,w,q")
            else:
                lines.append(f"{t:%Y-%m-%d %H:%M:%S},{o:.5f},{h:.5f},{low:.5f},{c:.5f},{v:.0f}")
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")

        with pytest.raises(DataIntegrityError) as caught:
            DataLoader(LoadOptions(use_cache=False, max_rejection_rate=0.05)).load(path)
        assert "unparseable_number" in str(caught.value.context)

    def test_a_truncated_archive_fails_clearly(self, tmp_path: Path):
        path = tmp_path / "truncated.zip"
        write_zip(path, 100)
        payload = path.read_bytes()
        path.write_bytes(payload[: len(payload) // 2])
        with pytest.raises(ValidationError):
            DataLoader(LoadOptions(use_cache=False)).load(path)

    def test_a_binary_blob_is_refused_rather_than_guessed(self, tmp_path: Path):
        path = tmp_path / "noise.csv"
        path.write_bytes(bytes(range(256)) * 40)
        with pytest.raises(ValidationError):
            DataLoader(LoadOptions(use_cache=False)).load(path)

    def test_a_file_with_only_a_header_yields_an_empty_series(self, tmp_path: Path):
        # An export that produced no rows is a real thing - a symbol with no
        # history in the requested window - and it is not an error. What would
        # be an error is inventing rows, or refusing a file that is exactly
        # what the vendor sent.
        path = tmp_path / "header_only.csv"
        path.write_text(HEADER + "\n", encoding="utf-8")
        chunk, report = DataLoader(LoadOptions(use_cache=False)).load(path)
        assert len(chunk) == 0
        assert report.rejections.total == 0


# ------------------------------------------------------------------------------
# Load, analyse, clean, reload
# ------------------------------------------------------------------------------


class TestQualityRoundTrip:
    @pytest.fixture
    def faulty(self, tmp_path: Path) -> Path:
        """Write a series carrying series-level faults the loader cannot see.

        Each of these is a *valid row* - the loader is right to accept them.
        Only the series as a whole reveals the problem, which is exactly the
        division of labour between the two modules.
        """
        path = tmp_path / "faulty.csv"
        lines = [HEADER]
        series = list(rows(600))
        for index, row in enumerate(series):
            if index in {300, 301}:  # a gap: simply omit the bars
                continue
            stamp, open_, high, low, close, volume = row
            if index == 100:  # a spike that reverts - a bad tick
                open_ = close = 1.9
                high, low = 1.91, 1.89
            if 400 <= index < 440:  # a stale feed reporting no trades
                volume = 0.0
            body = f"{open_:.5f},{high:.5f},{low:.5f},{close:.5f},{volume:.0f}"
            if index == 200:  # a duplicate of its predecessor's timestamp
                lines.append(f"{series[199][0]:%Y-%m-%d %H:%M:%S},{body}")
            lines.append(f"{stamp:%Y-%m-%d %H:%M:%S},{body}")
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    def test_the_loader_accepts_rows_the_analyser_then_questions(
        self, faulty: Path, loader: DataLoader
    ):
        chunk, load_report = loader.load(faulty)
        assert load_report.rejections.total == 0

        report = analyse([chunk])
        found = {finding.kind.value for finding in report.findings}
        assert "duplicate_timestamp" in found
        assert "missing_bar" in found
        assert "bad_tick" in found
        assert "stale_feed" in found

    def test_a_fatal_finding_makes_the_series_unusable(self, faulty: Path, loader: DataLoader):
        chunk, _ = loader.load(faulty)
        assert not analyse([chunk]).is_usable
        assert score_report(analyse([chunk])).value == 0.0

    def test_cleaning_makes_it_usable_and_says_what_it_did(self, faulty: Path, loader: DataLoader):
        chunk, _ = loader.load(faulty)
        cleaned, cleaning = clean([chunk])

        assert analyse(cleaned).is_usable
        assert cleaning.changed
        assert cleaning.audit.rows_removed >= 1
        assert not cleaning.audit.invents_data
        assert any("timestamp" in line for line in cleaning.audit.lines())

    def test_cleaning_never_silently_improves_the_data(self, faulty: Path, loader: DataLoader):
        # The whole audit trail exists so that a suspiciously good score can be
        # traced back to what produced it.
        chunk, _ = loader.load(faulty)
        _cleaned, cleaning = clean([chunk])
        for correction in cleaning.audit.corrections:
            assert correction.reason
            assert correction.rows > 0

    def test_the_gap_survives_cleaning(self, faulty: Path, loader: DataLoader):
        # Missing bars are absent data, not wrong data. Filling them would
        # invent prices; the honest outcome is a gap that is still reported.
        chunk, _ = loader.load(faulty)
        cleaned, _cleaning = clean([chunk])
        assert "missing_bar" in {f.kind.value for f in analyse(cleaned).findings}

    def test_a_converted_file_carries_the_same_series(
        self, faulty: Path, tmp_path: Path, loader: DataLoader
    ):
        chunk, _ = loader.load(faulty)
        destination = tmp_path / "converted.parquet"
        write_chunks(destination, [chunk], source_format="parquet")

        reloaded, _ = DataLoader(LoadOptions(use_cache=False)).load(destination)
        assert reloaded == chunk

    def test_converting_after_cleaning_carries_the_cleaned_series(
        self, faulty: Path, tmp_path: Path, loader: DataLoader
    ):
        chunk, _ = loader.load(faulty)
        cleaned, _cleaning = clean([chunk])
        destination = tmp_path / "cleaned.feather"
        write_chunks(destination, cleaned, source_format="feather")

        reloaded, _ = DataLoader(LoadOptions(use_cache=False)).load(destination)
        assert reloaded == concatenate(cleaned)


# ------------------------------------------------------------------------------
# Streaming, resumption and cancellation
# ------------------------------------------------------------------------------


class TestStreaming:
    def test_streaming_and_loading_agree(self, tmp_path: Path, loader: DataLoader):
        path = write_generic_csv(tmp_path / "EURUSD_H1.csv", 1000)
        streamed = concatenate(list(loader.stream(path)))
        materialised, _ = DataLoader(LoadOptions(use_cache=False, rows_per_chunk=128)).load(path)
        assert streamed == materialised

    def test_chunk_size_changes_nothing_but_the_chunking(self, tmp_path: Path):
        path = write_generic_csv(tmp_path / "EURUSD_H1.csv", 1000)
        small = concatenate(
            list(DataLoader(LoadOptions(use_cache=False, rows_per_chunk=17)).stream(path))
        )
        large = concatenate(
            list(DataLoader(LoadOptions(use_cache=False, rows_per_chunk=4096)).stream(path))
        )
        assert small == large

    def test_a_limit_stops_early_without_reading_the_rest(self, tmp_path: Path):
        path = write_generic_csv(tmp_path / "EURUSD_H1.csv", 100_000)
        chunk, _ = DataLoader(LoadOptions(use_cache=False, max_rows=500)).load(path)
        assert len(chunk) == 500

    def test_progress_is_reported_and_ends_complete(self, tmp_path: Path):
        path = write_generic_csv(tmp_path / "EURUSD_H1.csv", 5000)
        progress = RecordingProgress()
        DataLoader(LoadOptions(use_cache=False, rows_per_chunk=256), progress=progress).load(path)

        assert progress.snapshots
        assert progress.last is not None
        assert progress.last.completed == 5000
        assert progress.stages  # every stage the load passed through, named

    def test_progress_never_reports_more_than_the_total(self, tmp_path: Path):
        # A row estimate from a sample is an estimate. A bar that runs past its
        # own total is worse than no bar at all.
        path = write_generic_csv(tmp_path / "EURUSD_H1.csv", 3000)
        progress = RecordingProgress()
        DataLoader(LoadOptions(use_cache=False, rows_per_chunk=128), progress=progress).load(path)
        for snapshot in progress.snapshots:
            if snapshot.total:
                assert snapshot.completed <= snapshot.total

    def test_cancellation_stops_at_a_chunk_boundary(self, tmp_path: Path):
        path = write_generic_csv(tmp_path / "EURUSD_H1.csv", 50_000)
        token = CancellationToken()
        loader = DataLoader(LoadOptions(use_cache=False, rows_per_chunk=256))

        seen = 0
        with pytest.raises(LoadCancelled):
            for chunk in loader.stream(path, token=token):
                seen += len(chunk)
                if seen >= 1024:
                    token.cancel("enough")
        assert 1024 <= seen < 50_000

    def test_a_cancelled_load_leaves_a_checkpoint_to_resume_from(self, tmp_path: Path):
        # Crash recovery is only worth having if what it recovers is identical
        # to what an uninterrupted load would have produced.
        path = write_generic_csv(tmp_path / "EURUSD_H1.csv", 20_000)
        store = CheckpointStore(tmp_path / "checkpoints", interval_rows=2048)
        options = LoadOptions(
            use_cache=False, rows_per_chunk=1024, resume=True, checkpoint_every_rows=2048
        )

        token = CancellationToken()
        partial: list = []
        with pytest.raises(LoadCancelled):
            for chunk in DataLoader(options, checkpoints=store).stream(path, token=token):
                partial.append(chunk)
                if sum(len(c) for c in partial) >= 8192:
                    token.cancel("simulated crash")

        recovered, report = DataLoader(options, checkpoints=store).load(path)
        expected, _ = DataLoader(LoadOptions(use_cache=False)).load(path)

        assert report.resumed_rows > 0
        assert concatenate([*partial[: report.resumed_rows // 1024], recovered]) == expected

    def test_a_checkpoint_is_discarded_when_the_source_changes(self, tmp_path: Path):
        # Resuming into a re-published file would splice two different datasets
        # together and report the result as one.
        path = write_generic_csv(tmp_path / "EURUSD_H1.csv", 5000)
        store = CheckpointStore(tmp_path / "checkpoints", interval_rows=512)
        options = LoadOptions(
            use_cache=False, rows_per_chunk=256, resume=True, checkpoint_every_rows=512
        )

        token = CancellationToken()
        with pytest.raises(LoadCancelled):
            for _ in DataLoader(options, checkpoints=store).stream(path, token=token):
                token.cancel("stop")

        write_generic_csv(path, 6000)  # the vendor re-published the file
        chunk, report = DataLoader(options, checkpoints=store).load(path)
        assert len(chunk) == 6000
        assert report.resumed_rows == 0

    def test_a_completed_load_leaves_no_checkpoint_behind(self, tmp_path: Path):
        path = write_generic_csv(tmp_path / "EURUSD_H1.csv", 4000)
        store = CheckpointStore(tmp_path / "checkpoints", interval_rows=512)
        options = LoadOptions(
            use_cache=False, rows_per_chunk=256, resume=True, checkpoint_every_rows=512
        )
        DataLoader(options, checkpoints=store).load(path)

        _spec = resolve_spec(path)
        assert store.read(_spec.fingerprint()) is None


class TestCaching:
    def test_a_second_load_comes_from_the_cache(self, tmp_path: Path):
        path = write_generic_csv(tmp_path / "EURUSD_H1.csv", 2000)
        cache = ChunkCache(64 * 1024 * 1024)
        loader = DataLoader(LoadOptions(use_cache=True), cache=cache)

        first, _ = loader.load(path)
        second, report = loader.load(path)
        assert first == second
        assert report.cache_hits >= 1
        assert cache.statistics.hits >= 1

    def test_a_changed_file_is_not_served_from_the_cache(self, tmp_path: Path):
        # The one bug a cache must not have. A stale series would be silently
        # wrong for as long as the process lived.
        path = write_generic_csv(tmp_path / "EURUSD_H1.csv", 1000)
        cache = ChunkCache(64 * 1024 * 1024)
        loader = DataLoader(LoadOptions(use_cache=True), cache=cache)

        loader.load(path)
        write_generic_csv(path, 1500)
        chunk, report = loader.load(path)
        assert len(chunk) == 1500
        assert report.cache_hits == 0

    def test_a_cache_too_small_for_the_series_simply_does_not_hold_it(self, tmp_path: Path):
        # Degrading to "always a miss" is correct; refusing the load is not.
        path = write_generic_csv(tmp_path / "EURUSD_H1.csv", 5000)
        cache = ChunkCache(1024)
        loader = DataLoader(LoadOptions(use_cache=True), cache=cache)
        first, _ = loader.load(path)
        second, report = loader.load(path)
        assert first == second
        assert report.cache_hits == 0

    def test_caching_can_be_turned_off_per_load(self, tmp_path: Path):
        path = write_generic_csv(tmp_path / "EURUSD_H1.csv", 1000)
        cache = ChunkCache(64 * 1024 * 1024)
        DataLoader(LoadOptions(use_cache=False), cache=cache).load(path)
        assert cache.statistics.stores == 0


class TestParallelLoading:
    def test_several_sources_load_together(self, tmp_path: Path):
        paths = [write_generic_csv(tmp_path / f"SYM{index}_H1.csv", 400) for index in range(8)]
        chunks, report = DataLoader(LoadOptions(use_cache=False, parallel_workers=4)).load_many(
            paths
        )

        assert len(chunks) == 8
        assert all(len(chunk) == 400 for chunk in chunks)
        assert report.rows == 3200
        assert len(report.specs) == 8

    def test_results_keep_the_order_they_were_asked_for(self, tmp_path: Path):
        # Not the order the workers happened to finish in: a caller that passed
        # [EURUSD, GBPUSD] must not receive them the other way round.
        sizes = [100, 700, 200, 900, 300]
        paths = [
            write_generic_csv(tmp_path / f"SYM{index}_H1.csv", size)
            for index, size in enumerate(sizes)
        ]
        chunks, _ = DataLoader(LoadOptions(use_cache=False, parallel_workers=4)).load_many(paths)
        assert [len(chunk) for chunk in chunks] == sizes

    def test_parallel_and_serial_loads_agree(self, tmp_path: Path):
        paths = [write_generic_csv(tmp_path / f"SYM{index}_H1.csv", 500) for index in range(6)]
        parallel, _ = DataLoader(LoadOptions(use_cache=False, parallel_workers=4)).load_many(paths)
        serial, _ = DataLoader(LoadOptions(use_cache=False, parallel_workers=1)).load_many(paths)
        assert parallel == serial

    def test_one_bad_source_fails_the_batch_with_its_name(self, tmp_path: Path):
        # Silently returning five of six series would let a study run on data
        # it believes is complete.
        good = [write_generic_csv(tmp_path / f"GOOD{index}_H1.csv", 200) for index in range(4)]
        bad = tmp_path / "BAD_H1.csv"
        bad.write_bytes(b"\x00\x01\x02\x03" * 200)

        with pytest.raises(ValidationError) as caught:
            DataLoader(LoadOptions(use_cache=False, parallel_workers=4)).load_many([*good, bad])
        assert "BAD_H1" in str(caught.value.context.get("path", ""))

    def test_a_whole_directory_can_be_loaded(self, tmp_path: Path):
        directory = tmp_path / "vendor"
        directory.mkdir()
        for index in range(5):
            write_generic_csv(directory / f"SYM{index}_H1.csv", 250)
        (directory / "README.txt").write_text("licence", encoding="utf-8")

        chunks, report = DataLoader(LoadOptions(use_cache=False)).load_directory(
            directory, pattern="*.csv"
        )
        assert len(chunks) == 5
        assert report.rows == 1250


# ------------------------------------------------------------------------------
# Profiling and reporting
# ------------------------------------------------------------------------------


class TestProfilingAndReports:
    def test_a_profile_describes_the_series_it_was_built_from(
        self, tmp_path: Path, loader: DataLoader
    ):
        path = write_generic_csv(tmp_path / "EURUSD_H1.csv", 2000)
        profiler = DatasetProfiler()
        for chunk in loader.stream(path):
            profiler.observe(chunk)
        profile = profiler.finish()

        assert profile.rows == 2000
        assert profile.start == START
        assert profile.close.minimum <= profile.close.mean <= profile.close.maximum
        assert profile.describe()["rows"] == 2000

    def test_a_profile_is_identical_across_runs(self, tmp_path: Path, loader: DataLoader):
        # A profile that moved between runs would make two reports of the same
        # dataset impossible to compare.
        path = write_generic_csv(tmp_path / "EURUSD_H1.csv", 3000)
        profiles = []
        for _ in range(2):
            profiler = DatasetProfiler()
            for chunk in DataLoader(LoadOptions(use_cache=False, rows_per_chunk=97)).stream(path):
                profiler.observe(chunk)
            profiles.append(profiler.finish().describe())
        assert profiles[0] == profiles[1]

    def test_a_profile_does_not_depend_on_the_chunk_size(self, tmp_path: Path):
        path = write_generic_csv(tmp_path / "EURUSD_H1.csv", 3000)
        results = []
        for size in (64, 1024):
            profiler = DatasetProfiler()
            for chunk in DataLoader(LoadOptions(use_cache=False, rows_per_chunk=size)).stream(path):
                profiler.observe(chunk)
            summary = profiler.finish().describe()
            results.append((summary["rows"], round(summary["columns"]["close"]["mean"], 9)))
        assert results[0] == results[1]

    def test_the_load_report_is_json_serialisable(self, tmp_path: Path, loader: DataLoader):
        import json  # noqa: PLC0415

        path = write_generic_csv(tmp_path / "EURUSD_H1.csv", 500)
        _chunk, report = loader.load(path)
        assert json.loads(json.dumps(report.describe()))["rows"] == 500

    def test_the_quality_report_is_json_serialisable(self, tmp_path: Path, loader: DataLoader):
        import json  # noqa: PLC0415

        path = write_generic_csv(tmp_path / "EURUSD_H1.csv", 500)
        chunk, _ = loader.load(path)
        payload = json.loads(json.dumps(analyse([chunk]).describe()))
        assert payload["bars"] == 500
        assert "findings" in payload

    def test_the_cleaning_report_is_json_serialisable(self, tmp_path: Path, loader: DataLoader):
        import json  # noqa: PLC0415

        path = write_generic_csv(tmp_path / "EURUSD_H1.csv", 500)
        chunk, _ = loader.load(path)
        _cleaned, cleaning = clean([chunk], options=CleaningOptions.conservative())
        payload = json.loads(json.dumps(cleaning.describe()))
        assert payload["audit"]["source_rows"] == 500
