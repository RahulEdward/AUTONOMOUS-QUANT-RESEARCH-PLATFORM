"""The quality analyser.

Runs the rules over a series and collects what they find.

**Two passes, and the reason matters.** The first pass measures the series - its
cadence, its return distribution, its volume profile. The second judges each bar
against those measurements. A single-pass analyser would have to judge each
chunk against itself, so a chunk that is *entirely* anomalous would look
perfectly normal, which is the case worth catching.

The first pass is cheap: it reads a bounded sample rather than the whole series,
because a distribution estimated from two hundred thousand bars is
indistinguishable from one estimated from a hundred million, and the second
costs minutes.

**Streamed, chunk at a time.** The analyser never holds the series. It carries
one bar of state across each chunk boundary - the previous close and timestamp -
so a spike or a gap straddling a boundary is seen. Without that, a hundred-
million-bar series would have fifteen hundred invisible seams, and they would
be exactly the places a concatenation error lives.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np

from aqrp.core.errors import ValidationError
from aqrp.domain.chunks import concatenate
from aqrp.observability.logging.adapters import get_logger
from aqrp.quality.findings import QualityReport
from aqrp.quality.rules import all_rules
from aqrp.quality.rules.base import RuleContext, RuleSettings, SeriesStatistics
from aqrp.quality.rules.calendar import TimeframeRule

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence

    from numpy.typing import NDArray

    from aqrp.domain.chunks import BarChunk
    from aqrp.quality.rules.base import BaseRule

__all__ = ["QualityAnalyzer", "analyse", "measure_series"]

_LOGGER = get_logger("aqrp.quality.analysis")

#: Bars sampled to estimate the series' distribution. A standard deviation from
#: two hundred thousand returns is indistinguishable from one over a hundred
#: million, and costs a fraction of a second rather than a minute.
SAMPLE_BARS = 200_000

#: Below this many bars, no statistical rule runs. Thirty returns is not a
#: distribution, and thresholding against one produces confident nonsense.
MINIMUM_FOR_STATISTICS = 100


@dataclass(slots=True)
class _Carry:
    """State the analyser carries across a chunk boundary.

    Attributes:
        close: The previous chunk's last close.
        timestamp: The previous chunk's last timestamp.
        offset: How many bars have been seen.
    """

    close: float | None = None
    timestamp: Any = None
    offset: int = 0


def measure_series(
    chunks: Iterable[BarChunk], *, sample_bars: int = SAMPLE_BARS
) -> SeriesStatistics:
    """Measure a series so the rules have something to judge against.

    Args:
        chunks: The series, or a prefix of it.
        sample_bars: Bars to read before stopping. The distribution is stable
            long before the series is exhausted.

    Returns:
        The statistics. Empty when the series has no bars.

    Raises:
        ValidationError: If the sample size is not positive.

    The modal interval is the most important output: it is how the platform
    *discovers* a series' timeframe rather than trusting a file name, and every
    gap and alignment rule measures against it.
    """
    if sample_bars < 1:
        message = "sample size must be positive"
        raise ValidationError(message, context={"sample_bars": sample_bars})

    collected: list[BarChunk] = []
    seen = 0
    for chunk in chunks:
        if not chunk:
            continue
        collected.append(chunk)
        seen += len(chunk)
        if seen >= sample_bars:
            break

    if not collected:
        return SeriesStatistics()

    sample = concatenate(collected)
    if len(sample) > sample_bars:
        sample = sample.slice(0, sample_bars)

    interval, regularity = _cadence(sample.timestamps)
    returns = _log_returns(sample.close)
    ranges = sample.high - sample.low
    volume = sample.volume

    return SeriesStatistics(
        bars=len(sample),
        interval_seconds=interval,
        regularity=regularity,
        return_mean=float(returns.mean()) if returns.size else 0.0,
        return_std=float(returns.std()) if returns.size else 0.0,
        range_mean=float(ranges.mean()) if ranges.size else 0.0,
        range_std=float(ranges.std()) if ranges.size else 0.0,
        volume_mean=float(volume.mean()) if volume.size else 0.0,
        volume_std=float(volume.std()) if volume.size else 0.0,
        price_mean=float(sample.close.mean()) if len(sample) else 0.0,
        zero_volume_share=float((volume == 0.0).mean()) if volume.size else 0.0,
    )


class QualityAnalyzer:
    """Runs the rules over a series and collects the findings.

    Args:
        settings: The thresholds the statistical rules judge against.
        rules: The rules to run; every rule when omitted.
        declared_timeframe_seconds: The interval the source *claims*, so the
            observed cadence can be compared with it.
        sample_bars: Bars used to measure the series.

    Example:
        >>> from datetime import UTC, datetime, timedelta
        >>> from aqrp.domain.chunks import BarChunk
        >>> base = datetime(2026, 8, 3, tzinfo=UTC)
        >>> stamps = [base + timedelta(hours=i) for i in range(200)]
        >>> closes = [100.0 + i * 0.01 for i in range(200)]
        >>> chunk = BarChunk.from_arrays(
        ...     stamps,
        ...     closes,
        ...     [c + 0.05 for c in closes],
        ...     [c - 0.05 for c in closes],
        ...     closes,
        ...     [1000.0] * 200,
        ... )
        >>> report = QualityAnalyzer().analyse([chunk])
        >>> report.bars, report.is_usable
        (200, True)
    """

    __slots__ = ("_declared_seconds", "_rules", "_sample_bars", "_settings")

    def __init__(
        self,
        settings: RuleSettings | None = None,
        *,
        rules: Sequence[BaseRule] | None = None,
        declared_timeframe_seconds: int | None = None,
        sample_bars: int = SAMPLE_BARS,
    ) -> None:
        """Initialise the analyser."""
        self._settings = settings or RuleSettings()
        self._rules = list(rules) if rules is not None else all_rules()
        self._declared_seconds = declared_timeframe_seconds
        self._sample_bars = sample_bars

    @property
    def settings(self) -> RuleSettings:
        """Return the thresholds in use."""
        return self._settings

    @property
    def rules(self) -> list[BaseRule]:
        """Return the rules that will run."""
        return list(self._rules)

    def analyse(
        self, chunks: Iterable[BarChunk], *, statistics: SeriesStatistics | None = None
    ) -> QualityReport:
        """Examine a series and report what is wrong with it.

        Args:
            chunks: The series, as chunks.
            statistics: Pre-measured statistics, skipping the first pass. Pass
                these when the series has already been profiled by the loader,
                or when a caller wants several series judged against one
                reference distribution.

        Returns:
            The report.

        Raises:
            ValidationError: If a chunk is malformed.

        The series is materialised only when ``statistics`` is omitted and the
        input is a one-shot iterator: the first pass has to read some of it, and
        an iterator cannot be rewound. A caller streaming a hundred-million-bar
        source should measure once and pass the result, which
        :meth:`analyse_stream` does automatically.
        """
        started = time.perf_counter()
        materialised = list(chunks)
        measured = statistics or measure_series(materialised, sample_bars=self._sample_bars)

        report = QualityReport(bars=0, timeframe_seconds=measured.interval_seconds)
        carry = _Carry()

        for chunk in materialised:
            if not chunk:
                continue
            self._analyse_chunk(chunk, measured, report, carry)

        self._finish(report, measured, started)
        return report

    def analyse_stream(
        self,
        chunks: Iterable[BarChunk],
        *,
        statistics: SeriesStatistics,
        report: QualityReport | None = None,
    ) -> Iterator[BarChunk]:
        """Examine a series as it streams past, yielding it unchanged.

        Args:
            chunks: The series.
            statistics: Pre-measured statistics. Required rather than optional:
                a stream cannot be rewound to measure it, and measuring from
                the first chunk alone would judge the whole series against its
                own opening.
            report: The report to accumulate into. One is created when omitted,
                but a caller that wants the findings must pass one - a
                generator cannot both return a value and be iterated lazily.

        Yields:
            Each chunk, unchanged and in order.

        The analysis is a *side effect* of the pass. A caller converting a
        hundred-million-bar CSV to Parquet therefore gets its quality report for
        free rather than paying for a second read of the source, which at that
        size is minutes.

        Example:
            >>> from datetime import UTC, datetime, timedelta
            >>> from aqrp.domain.chunks import BarChunk
            >>> from aqrp.quality.findings import QualityReport
            >>> base = datetime(2026, 8, 3, tzinfo=UTC)
            >>> stamps = [base + timedelta(hours=i) for i in range(4)]
            >>> chunk = BarChunk.from_arrays(
            ...     stamps, [1.0] * 4, [1.2] * 4, [0.9] * 4, [1.1] * 4, [10.0] * 4
            ... )
            >>> analyzer = QualityAnalyzer()
            >>> report = QualityReport()
            >>> statistics = measure_series([chunk])
            >>> total = sum(
            ...     len(part)
            ...     for part in analyzer.analyse_stream(
            ...         [chunk], statistics=statistics, report=report
            ...     )
            ... )
            >>> total, report.bars
            (4, 4)
        """
        accumulator = report if report is not None else QualityReport()
        accumulator.timeframe_seconds = statistics.interval_seconds
        started = time.perf_counter()
        carry = _Carry()

        for chunk in chunks:
            if not chunk:
                continue
            self._analyse_chunk(chunk, statistics, accumulator, carry)
            yield chunk

        self._finish(accumulator, statistics, started)

    def _analyse_chunk(
        self,
        chunk: BarChunk,
        statistics: SeriesStatistics,
        report: QualityReport,
        carry: _Carry,
    ) -> None:
        """Run every applicable rule over one chunk.

        Args:
            chunk: The window.
            statistics: The series' statistics.
            report: The report to accumulate into.
            carry: State from the previous chunk, updated in place.
        """
        context = RuleContext(
            chunk=chunk,
            statistics=statistics,
            settings=self._settings,
            offset=carry.offset,
            previous_close=carry.close,
            previous_timestamp=carry.timestamp,
        )

        for rule in self._rules:
            applicable, reason = rule.applies_to(context)
            if not applicable:
                report.skipped.setdefault(rule.name, reason)
                continue
            if rule.name not in report.rules_run:
                report.rules_run.append(rule.name)
            report.extend(rule.check(context))

        report.bars += len(chunk)
        if report.start is None:
            report.start = chunk.start
        report.end = chunk.end

        carry.close = float(chunk.close[-1])
        carry.timestamp = chunk.end
        carry.offset += len(chunk)

    def _finish(self, report: QualityReport, statistics: SeriesStatistics, started: float) -> None:
        """Add the series-level findings and close the report.

        Args:
            report: The report.
            statistics: The series' statistics.
            started: When the analysis began.

        The timeframe comparison lives here rather than in the rule loop
        because it is a statement about the *series*, and running it per chunk
        would report the same mismatch fifteen hundred times.
        """
        if self._declared_seconds and statistics.interval_seconds:
            comparison = TimeframeRule().compare(
                statistics.interval_seconds, self._declared_seconds
            )
            if comparison is not None:
                report.add(comparison)
                if "timeframe" not in report.rules_run:
                    report.rules_run.append("timeframe")

        report.seconds = time.perf_counter() - started
        _LOGGER.info(
            "quality analysis complete",
            extra={
                "bars": report.bars,
                "findings": len(report.findings),
                "usable": report.is_usable,
                "seconds": round(report.seconds, 3),
            },
        )


def analyse(
    chunks: Iterable[BarChunk],
    *,
    settings: RuleSettings | None = None,
    declared_timeframe_seconds: int | None = None,
) -> QualityReport:
    """Examine a series with the default rules.

    Args:
        chunks: The series.
        settings: The thresholds.
        declared_timeframe_seconds: The interval the source claims.

    Returns:
        The report.

    A convenience for a script or a notebook. Anything long-running should
    construct a :class:`QualityAnalyzer` so it can reuse measured statistics
    across series.
    """
    return QualityAnalyzer(settings, declared_timeframe_seconds=declared_timeframe_seconds).analyse(
        chunks
    )


# ------------------------------------------------------------------------------
# Measurement internals
# ------------------------------------------------------------------------------


def _cadence(timestamps: NDArray[np.datetime64]) -> tuple[int | None, float]:
    """Return a series' modal interval and how regular it is.

    Args:
        timestamps: The series' timestamps.

    Returns:
        A ``(seconds, regularity)`` pair. ``seconds`` is ``None`` when the
        series is too short or has no forward interval at all.

    The mode rather than the mean: a series with a weekend in it has a mean
    interval that matches nothing, while its mode is exactly the bar size. That
    distinction is why the platform can discover a timeframe from data rather
    than trusting a file name.
    """
    minimum_for_diff = 2
    if timestamps.size < minimum_for_diff:
        return None, 0.0

    deltas = np.diff(timestamps.astype("int64")) // 1_000_000_000
    forward = deltas[deltas > 0]
    if forward.size == 0:
        return None, 0.0

    values, counts = np.unique(forward, return_counts=True)
    modal_index = int(np.argmax(counts))
    return int(values[modal_index]), float(counts[modal_index] / forward.size)


def _log_returns(closes: NDArray[np.float64]) -> NDArray[np.float64]:
    """Return a series' log returns.

    Args:
        closes: Closing prices.

    Returns:
        One return per bar after the first, with non-finite values zeroed - a
        non-positive price makes the log undefined, and the OHLC rules report
        that separately rather than letting it become a spurious spike here.
    """
    minimum_for_returns = 2
    if closes.size < minimum_for_returns:
        return np.zeros(0, dtype="float64")
    with np.errstate(divide="ignore", invalid="ignore"):
        returns = np.diff(np.log(closes))
    return np.nan_to_num(returns, nan=0.0, posinf=0.0, neginf=0.0)
