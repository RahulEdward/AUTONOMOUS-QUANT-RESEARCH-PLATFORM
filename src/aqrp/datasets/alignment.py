"""Putting several instruments onto one timeline, deterministically.

Two instruments almost never share a trading calendar. A dataset over EURUSD and
the S&P has to decide what a row *is* - an instant EURUSD traded, an instant both
traded, or an instant one nominated - and the choice materially changes what a
study measures. So it is declared in
:class:`~aqrp.datasets.spec.AlignmentSpec` and applied here, exactly as written.

**Nothing is forward-filled unless the specification named the column.** The
default outcome for a bar an instrument did not print is ``nan``, and a boolean
provenance column records that it was absent. Forward-filling a close would put
a trade at a price nobody quoted on a bar the venue was closed for, and the
result is indistinguishable from a real quiet period in every chart and every
statistic.

**The grid is built by set operations on the timestamps, not by generating a
calendar.** A union is :func:`numpy.union1d` over the instruments' own instants;
an intersection is :func:`numpy.intersect1d`; a reference alignment is one
instrument's instants unchanged. Each is deterministic, each is a pure function
of the data, and none of them invents an instant no instrument traded - which a
generated calendar would do on every holiday the platform's rules do not know
about.

**A source series must be strictly increasing.** Two bars at one instant make
``searchsorted`` ambiguous, and an ambiguous alignment silently picks one of
them. Module 007 detects duplicate timestamps and Module 006 reports them at
load; this module refuses them, because by the time a series reaches a research
dataset the question has already been answered somewhere.

Everything the alignment did is counted and returned in an
:class:`AlignmentReport`, so a dataset that lost a third of its sample to an
intersection says so rather than merely being small.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import numpy as np

from aqrp.datasets.enums import AlignmentPolicy, MissingPolicy
from aqrp.datasets.errors import AlignmentError, MissingDataError
from aqrp.domain.chunks import BarChunk
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from numpy.typing import NDArray

    from aqrp.datasets.spec import AlignmentSpec, MissingDataSpec

__all__ = [
    "AlignedPanel",
    "AlignmentReport",
    "align_series",
    "apply_missing_policy",
    "forward_fill",
]


def forward_fill(values: NDArray[np.float64]) -> NDArray[np.float64]:
    """Carry each finite value forward over the gaps that follow it.

    Args:
        values: The column, with ``nan`` where a value is missing.

    Returns:
        A new column. Leading ``nan`` values stay ``nan``: there is nothing
        before them to carry, and substituting the first later value would be a
        *backward* fill, which is look-ahead.

    Vectorised with a running maximum over the indices of the finite entries -
    one pass rather than a Python loop, because this runs over every permitted
    column of every instrument.

    Example:
        >>> import numpy as np
        >>> forward_fill(np.array([np.nan, 1.0, np.nan, np.nan, 2.0])).tolist()
        [nan, 1.0, 1.0, 1.0, 2.0]
    """
    finite = np.isfinite(values)
    if not finite.any():
        return values.copy()
    positions = np.where(finite, np.arange(values.shape[0]), 0)
    filled = values[np.maximum.accumulate(positions)]
    result = np.where(np.maximum.accumulate(finite), filled, np.nan)
    return np.asarray(result, dtype=np.float64)


@dataclass(frozen=True, slots=True)
class AlignmentReport:
    """What the alignment did, in counts a reader can act on.

    Attributes:
        policy: Which rule produced the grid.
        reference: The instrument whose instants became the rows, where one was
            named.
        rows: How many rows the aligned panel holds.
        source_rows: How many rows each instrument contributed.
        absent_bars: How many rows each instrument had no bar for.
        filled_values: How many values a permitted forward fill produced, per
            column.
        dropped_rows: How many rows the missing-data policy removed.
        missing_policy: Which missing-data rule was applied.

    Example:
        >>> report = AlignmentReport(
        ...     policy=AlignmentPolicy.UNION,
        ...     rows=100,
        ...     source_rows={"EURUSD": 100, "GBPUSD": 90},
        ...     absent_bars={"GBPUSD": 10},
        ...     missing_policy=MissingPolicy.PRESERVE,
        ... )
        >>> round(report.completeness, 3)
        0.95
        >>> report.invents_data
        False
    """

    policy: AlignmentPolicy
    rows: int
    source_rows: dict[str, int] = field(default_factory=dict)
    absent_bars: dict[str, int] = field(default_factory=dict)
    filled_values: dict[str, int] = field(default_factory=dict)
    dropped_rows: int = 0
    reference: str = ""
    missing_policy: MissingPolicy = MissingPolicy.PRESERVE

    @property
    def completeness(self) -> float:
        """Return the share of instrument-rows that carry a real bar.

        Returns:
            One minus the absent cells over the total cells, or ``0.0`` for an
            empty panel. The single number that says whether an alignment
            produced a panel or a lattice of holes.
        """
        cells = self.rows * max(len(self.source_rows), 1)
        if cells <= 0:
            return 0.0
        return 1.0 - sum(self.absent_bars.values()) / cells

    @property
    def invents_data(self) -> bool:
        """Return whether any value in the panel was manufactured.

        Returns:
            ``True`` when a forward fill produced at least one value. Named the
            way Module 007's cleaning audit names it, and reported just as
            prominently: a dataset holding invented values must say so wherever
            it is described.
        """
        return bool(sum(self.filled_values.values()))

    def describe(self) -> dict[str, Any]:
        """Return the report as a JSON-ready mapping.

        Returns:
            Every count, with the mappings sorted so the rendering is stable.
        """
        return {
            "policy": self.policy.value,
            "reference": self.reference,
            "rows": self.rows,
            "source_rows": dict(sorted(self.source_rows.items())),
            "absent_bars": dict(sorted(self.absent_bars.items())),
            "filled_values": dict(sorted(self.filled_values.items())),
            "dropped_rows": self.dropped_rows,
            "missing_policy": self.missing_policy.value,
            "completeness": self.completeness,
            "invents_data": self.invents_data,
        }

    def lines(self) -> list[str]:
        """Return the report as human-readable lines.

        Returns:
            A summary line, then one line per instrument that lost bars, then
            the invented-data warning where one applies.
        """
        header = (
            f"{self.policy.value} alignment: {self.rows} row(s) across "
            f"{len(self.source_rows)} instrument(s), "
            f"{self.completeness * 100:.2f}% complete"
        )
        absent = [
            f"  {symbol}: {count} row(s) with no bar"
            for symbol, count in sorted(self.absent_bars.items())
            if count
        ]
        dropped = (
            [f"  {self.dropped_rows} row(s) removed by the {self.missing_policy.value} policy"]
            if self.dropped_rows
            else []
        )
        invented = (
            [
                (
                    f"  CONTAINS INVENTED DATA: {sum(self.filled_values.values())} "
                    f"value(s) forward-filled in {', '.join(sorted(self.filled_values))}"
                )
            ]
            if self.invents_data
            else []
        )
        return [header, *absent, *dropped, *invented]


@dataclass(frozen=True, slots=True)
class AlignedPanel:
    """Several instruments on one timeline: instrument x timestamp x column.

    The canonical multi-instrument representation. Columns rather than rows, for
    the reason :class:`~aqrp.domain.chunks.BarChunk` is columnar: a hundred
    million instrument-bars as objects is tens of gigabytes and as arrays is a
    few.

    Attributes:
        timestamps: The row instants, ascending and strictly increasing.
        bars: Symbol to bar column name to values, ``nan`` where the instrument
            printed no bar.
        columns: Symbol to auxiliary column name to values.
        present: Symbol to a boolean per row - whether the source held a bar for
            that instrument at that instant. The provenance that makes a ``nan``
            readable: an absent bar and a bar whose price was genuinely ``nan``
            are different facts, and only this column separates them.
        report: What the alignment did.

    Example:
        >>> import numpy as np
        >>> stamps = np.array(["2026-01-01", "2026-01-02"], dtype="datetime64[ns]")
        >>> panel = AlignedPanel(
        ...     timestamps=stamps,
        ...     bars={"EURUSD": {"close": np.array([1.0, 2.0])}},
        ...     present={"EURUSD": np.array([True, True])},
        ...     report=AlignmentReport(policy=AlignmentPolicy.UNION, rows=2),
        ... )
        >>> len(panel), panel.symbols()
        (2, ('EURUSD',))
    """

    timestamps: NDArray[np.datetime64]
    bars: dict[str, dict[str, NDArray[np.float64]]]
    present: dict[str, NDArray[np.bool_]]
    report: AlignmentReport
    columns: dict[str, dict[str, NDArray[np.float64]]] = field(default_factory=dict)

    def __len__(self) -> int:
        """Return how many rows the panel holds."""
        return int(self.timestamps.shape[0])

    def symbols(self) -> tuple[str, ...]:
        """Return every instrument, in the order the universe named them."""
        return tuple(self.bars)

    def chunk(self, symbol: str) -> BarChunk:
        """Return one instrument's bars as a columnar chunk.

        Args:
            symbol: The instrument.

        Returns:
            A chunk on the panel's timeline, holding ``nan`` where the
            instrument printed no bar. The shape every Module 011 and Module 012
            computation consumes, so a feature over an aligned panel is computed
            by the same code that computes one over a raw series.

        Raises:
            AlignmentError: If the panel does not hold the instrument.
        """
        held = self.bars.get(symbol)
        if held is None:
            message = "this panel holds no such instrument"
            raise AlignmentError(message, context={"symbol": symbol, "available": list(self.bars)})
        blank = np.full(len(self), np.nan, dtype=np.float64)
        return BarChunk(
            timestamps=self.timestamps,
            open=held.get("open", blank),
            high=held.get("high", blank),
            low=held.get("low", blank),
            close=held.get("close", blank),
            volume=held.get("volume", blank),
        )

    def slice(self, start: int, stop: int | None = None) -> AlignedPanel:
        """Return a row range of the whole panel.

        Args:
            start: Inclusive first row.
            stop: Exclusive last row, or ``None`` for the end.

        Returns:
            A new panel of NumPy views, which costs no memory. The report is
            carried unchanged: it describes the alignment that produced the
            panel, and a slice of a panel was produced by that same alignment.
        """
        return AlignedPanel(
            timestamps=self.timestamps[start:stop],
            bars={
                symbol: {name: values[start:stop] for name, values in held.items()}
                for symbol, held in self.bars.items()
            },
            present={symbol: mask[start:stop] for symbol, mask in self.present.items()},
            report=self.report,
            columns={
                symbol: {name: values[start:stop] for name, values in held.items()}
                for symbol, held in self.columns.items()
            },
        )

    def fingerprint(self) -> str:
        """Return a content digest of the aligned data.

        Returns:
            A hex digest over the raw bytes of the timestamps and of every
            column, per instrument. The *bytes* rather than a summary, for the
            reason :func:`aqrp.instruments.pipeline.series_fingerprint` gives: a
            digest over shape and span collides with any series that had one
            price corrected in the middle, which is exactly the change a
            reproducibility check most needs to catch.
        """
        return hash_value(
            {
                "timestamps": np.ascontiguousarray(self.timestamps).tobytes().hex(),
                "bars": {
                    symbol: {
                        name: np.ascontiguousarray(values).tobytes().hex()
                        for name, values in sorted(held.items())
                    }
                    for symbol, held in sorted(self.bars.items())
                },
                "columns": {
                    symbol: {
                        name: np.ascontiguousarray(values).tobytes().hex()
                        for name, values in sorted(held.items())
                    }
                    for symbol, held in sorted(self.columns.items())
                },
            }
        )


def align_series(
    series: Mapping[str, BarChunk],
    spec: AlignmentSpec,
    *,
    universe: Sequence[str],
    bar_columns: Sequence[str],
    auxiliary: Mapping[str, Mapping[str, NDArray[np.float64]]] | None = None,
) -> AlignedPanel:
    """Place several instruments on one timeline.

    Args:
        series: Symbol to that instrument's bars, ascending and strictly
            increasing.
        spec: Which rule builds the grid.
        universe: The instruments in declaration order, which fixes the panel's
            instrument ordering on every machine.
        bar_columns: Which of the six OHLCV columns to carry.
        auxiliary: Symbol to vendor column name to values, aligned to that
            instrument's own bars.

    Returns:
        The panel, with a report of what the alignment did.

    Raises:
        AlignmentError: If an instrument is missing from ``series``, if a series
            is not strictly increasing, if a reference instrument has no bars, or
            if the grid is empty. Each is refused rather than worked around: an
            alignment that silently fell back to the union would change what the
            study measures without changing what it recorded.
    """
    ordered = tuple(symbol.strip().upper() for symbol in universe)
    missing = sorted(set(ordered) - set(series))
    if missing:
        message = "the source supplied no bars for these instruments"
        raise AlignmentError(message, context={"symbols": missing, "available": sorted(series)})
    for symbol in ordered:
        if not series[symbol].is_strictly_sorted:
            message = "a dataset series must have strictly increasing timestamps"
            raise AlignmentError(message, context={"symbol": symbol, "bars": len(series[symbol])})

    grid = _grid(series, spec, ordered)
    if grid.shape[0] == 0:
        message = "this alignment selects no instants at all"
        raise AlignmentError(
            message,
            context={
                "policy": spec.policy.value,
                "reference": spec.reference,
                "source_rows": {symbol: len(series[symbol]) for symbol in ordered},
            },
        )

    wanted = tuple(bar_columns)
    supplied = auxiliary or {}
    bars: dict[str, dict[str, NDArray[np.float64]]] = {}
    columns: dict[str, dict[str, NDArray[np.float64]]] = {}
    present: dict[str, NDArray[np.bool_]] = {}
    absent: dict[str, int] = {}

    for symbol in ordered:
        chunk = series[symbol]
        rows, found = _projection(chunk.timestamps, grid)
        present[symbol] = found
        absent[symbol] = int((~found).sum())
        source = chunk.to_arrays()
        bars[symbol] = {
            name: _gather(np.asarray(source[name], dtype=np.float64), rows, found)
            for name in wanted
        }
        held = supplied.get(symbol, {})
        if held:
            columns[symbol] = {
                name: _gather(np.asarray(values, dtype=np.float64), rows, found)
                for name, values in held.items()
            }

    report = AlignmentReport(
        policy=spec.policy,
        reference=spec.reference,
        rows=int(grid.shape[0]),
        source_rows={symbol: len(series[symbol]) for symbol in ordered},
        absent_bars=absent,
    )
    return AlignedPanel(timestamps=grid, bars=bars, present=present, report=report, columns=columns)


def apply_missing_policy(panel: AlignedPanel, spec: MissingDataSpec) -> AlignedPanel:
    """Apply the declared missing-data rule to an aligned panel.

    Args:
        panel: The aligned panel.
        spec: The declared policy.

    Returns:
        A new panel with the policy applied and its effect counted in the
        report. Under :attr:`~aqrp.datasets.enums.MissingPolicy.PRESERVE` the
        panel is returned with its report annotated and nothing else changed.

    Raises:
        MissingDataError: Under :attr:`~aqrp.datasets.enums.MissingPolicy.REJECT`
            when any judged column has a missing value, and under any policy
            when the share of affected rows exceeds the declared ceiling.

    The four policies differ in exactly one respect - what happens to a cell the
    source did not supply - and in nothing else. In particular, a forward fill
    touches only the columns the specification named, never a price, and never a
    column of another instrument: a fill that spread across instruments would
    put one market's last quote into another's history.
    """
    judged = spec.judges(_bar_columns(panel))
    match spec.policy:
        case MissingPolicy.REJECT:
            return _reject(panel, spec, judged)
        case MissingPolicy.DROP_ROWS:
            return _drop_rows(panel, spec, judged)
        case MissingPolicy.FORWARD_FILL:
            return _forward_fill_panel(panel, spec)
        case _:
            return _annotated(panel, spec)


def _grid(
    series: Mapping[str, BarChunk],
    spec: AlignmentSpec,
    universe: Sequence[str],
) -> NDArray[np.datetime64]:
    """Return the instants that become the panel's rows.

    Args:
        series: Symbol to bars.
        spec: Which rule builds the grid.
        universe: The instruments, in declaration order.

    Returns:
        The instants, ascending and strictly increasing.

    Raises:
        AlignmentError: If a reference alignment names an instrument with no
            bars. Refused rather than falling back: the reference instrument's
            history *is* the sample, and an empty one means the study asked for
            a period the reference does not cover.
    """
    if spec.policy is AlignmentPolicy.REFERENCE:
        reference = spec.reference.strip().upper()
        stamps = series[reference].timestamps
        if stamps.shape[0] == 0:
            message = "the reference instrument has no bars over this period"
            raise AlignmentError(
                message, context={"reference": reference, "universe": list(universe)}
            )
        return stamps
    if spec.policy is AlignmentPolicy.INTERSECTION:
        grid = series[universe[0]].timestamps
        for symbol in universe[1:]:
            grid = np.intersect1d(grid, series[symbol].timestamps, assume_unique=True)
        return grid
    grid = series[universe[0]].timestamps
    for symbol in universe[1:]:
        grid = np.union1d(grid, series[symbol].timestamps)
    return grid


def _projection(
    stamps: NDArray[np.datetime64], grid: NDArray[np.datetime64]
) -> tuple[NDArray[np.intp], NDArray[np.bool_]]:
    """Return, for each grid instant, the source row holding it.

    Args:
        stamps: One instrument's instants, strictly increasing.
        grid: The panel's instants.

    Returns:
        The source row per grid row, clipped into range, and a boolean saying
        whether that row's instant actually equals the grid's. The second array
        is what stops a clipped index from being read as a real bar - without
        it, every instant after the instrument's last bar would silently repeat
        that bar for the rest of the sample.
    """
    rows = np.searchsorted(stamps, grid, side="left").astype(np.intp)
    clipped = np.clip(rows, 0, max(stamps.shape[0] - 1, 0))
    found = (
        np.zeros(grid.shape[0], dtype=bool)
        if stamps.shape[0] == 0
        else (rows < stamps.shape[0]) & (stamps[clipped] == grid)
    )
    return (clipped, found)


def _gather(
    values: NDArray[np.float64], rows: NDArray[np.intp], found: NDArray[np.bool_]
) -> NDArray[np.float64]:
    """Project one source column onto the grid.

    Args:
        values: The source column.
        rows: The source row per grid row.
        found: Whether that row holds the grid's instant.

    Returns:
        One value per grid row, ``nan`` where the instrument printed no bar.
    """
    result = np.full(rows.shape[0], np.nan, dtype=np.float64)
    if values.shape[0]:
        result[found] = values[rows[found]]
    return result


def _bar_columns(panel: AlignedPanel) -> tuple[str, ...]:
    """Return the bar columns the panel carries, in a stable order.

    Args:
        panel: The panel.

    Returns:
        The column names of the first instrument, which every instrument shares
        because the alignment builds them all from one declared list.
    """
    for held in panel.bars.values():
        return tuple(held)
    return ()


def _missing_rows(panel: AlignedPanel, judged: Sequence[str]) -> NDArray[np.bool_]:
    """Return which rows have a missing value in a judged column.

    Args:
        panel: The panel.
        judged: The columns a completeness check applies to.

    Returns:
        One boolean per row, ``True`` where at least one instrument's judged
        column is not finite.
    """
    flawed = np.zeros(len(panel), dtype=bool)
    for held in panel.bars.values():
        for name in judged:
            values = held.get(name)
            if values is not None:
                flawed |= ~np.isfinite(values)
    return flawed


def _reject(panel: AlignedPanel, spec: MissingDataSpec, judged: Sequence[str]) -> AlignedPanel:
    """Refuse the panel when anything is missing.

    Args:
        panel: The panel.
        spec: The declared policy.
        judged: The columns judged.

    Returns:
        The panel, annotated, when nothing is missing.

    Raises:
        MissingDataError: When any judged column has a missing value.
    """
    flawed = _missing_rows(panel, judged)
    affected = int(flawed.sum())
    if affected:
        message = "the dataset has missing values and its policy refuses them"
        raise MissingDataError(
            message,
            context={
                "rows": len(panel),
                "affected_rows": affected,
                "judged_columns": list(judged),
                "absent_bars": dict(sorted(panel.report.absent_bars.items())),
            },
        )
    return _annotated(panel, spec)


def _drop_rows(panel: AlignedPanel, spec: MissingDataSpec, judged: Sequence[str]) -> AlignedPanel:
    """Remove every row with a missing value in a judged column.

    Args:
        panel: The panel.
        spec: The declared policy.
        judged: The columns judged.

    Returns:
        A new panel holding only the complete rows, with the removal counted.

    Raises:
        MissingDataError: If the removal exceeds the declared ceiling, or would
            leave no rows at all.
    """
    keep = ~_missing_rows(panel, judged)
    dropped = len(panel) - int(keep.sum())
    _check_ceiling(spec, dropped, len(panel), "dropped")
    if not keep.any():
        message = "dropping incomplete rows would leave the dataset empty"
        raise MissingDataError(
            message, context={"rows": len(panel), "judged_columns": list(judged)}
        )
    report = _replace_report(panel.report, spec, dropped_rows=dropped, rows=int(keep.sum()))
    return AlignedPanel(
        timestamps=panel.timestamps[keep],
        bars={
            symbol: {name: values[keep] for name, values in held.items()}
            for symbol, held in panel.bars.items()
        },
        present={symbol: mask[keep] for symbol, mask in panel.present.items()},
        report=report,
        columns={
            symbol: {name: values[keep] for name, values in held.items()}
            for symbol, held in panel.columns.items()
        },
    )


def _forward_fill_panel(panel: AlignedPanel, spec: MissingDataSpec) -> AlignedPanel:
    """Carry the permitted columns forward over their gaps.

    Args:
        panel: The panel.
        spec: The declared policy, naming the permitted columns.

    Returns:
        A new panel with the permitted columns filled and every filled value
        counted. Columns the specification did not name keep their ``nan``,
        which is why this policy is narrower than it sounds: it is
        :attr:`~aqrp.datasets.enums.MissingPolicy.PRESERVE` with a named
        exception, not a blanket fill.

    Raises:
        MissingDataError: If the filled share exceeds the declared ceiling.
    """
    filled: dict[str, int] = {}
    bars: dict[str, dict[str, NDArray[np.float64]]] = {}
    columns: dict[str, dict[str, NDArray[np.float64]]] = {}

    for symbol, held in panel.bars.items():
        bars[symbol] = {
            name: _fill_column(values, name, spec, symbol, filled) for name, values in held.items()
        }
    for symbol, held in panel.columns.items():
        columns[symbol] = {
            name: _fill_column(values, name, spec, symbol, filled) for name, values in held.items()
        }

    total = sum(filled.values())
    _check_ceiling(spec, total, max(len(panel), 1), "filled")
    report = _replace_report(panel.report, spec, filled_values=filled)
    return AlignedPanel(
        timestamps=panel.timestamps,
        bars=bars,
        present=dict(panel.present),
        report=report,
        columns=columns,
    )


def _fill_column(
    values: NDArray[np.float64],
    name: str,
    spec: MissingDataSpec,
    symbol: str,
    filled: dict[str, int],
) -> NDArray[np.float64]:
    """Forward-fill one column when the specification permits it.

    Args:
        values: The column.
        name: The column name.
        spec: The declared policy.
        symbol: The instrument, for the count's key.
        filled: The running count, mutated in place.

    Returns:
        The filled column, or the original when the column is not permitted.
    """
    if not spec.permits_fill(name):
        return values
    result = forward_fill(values)
    produced = int((np.isfinite(result) & ~np.isfinite(values)).sum())
    if produced:
        filled[f"{symbol}.{name}"] = filled.get(f"{symbol}.{name}", 0) + produced
    return result


def _check_ceiling(spec: MissingDataSpec, affected: int, total: int, what: str) -> None:
    """Refuse a panel whose policy affected too much of it.

    Args:
        spec: The declared policy, carrying the ceiling.
        affected: How many rows or values the policy touched.
        total: How many rows the panel held.
        what: The verb, for the error message.

    Raises:
        MissingDataError: If the share exceeds the ceiling. The ceiling exists
            because "the policy worked" and "the policy rewrote a third of the
            sample" are the same outcome to every downstream consumer, and only
            a declared threshold separates them.
    """
    if spec.max_missing_fraction >= 1.0 or total <= 0:
        return
    share = affected / total
    if share > spec.max_missing_fraction:
        message = f"the missing-data policy {what} more of the dataset than it permits"
        raise MissingDataError(
            message,
            context={
                "policy": spec.policy.value,
                "affected": affected,
                "rows": total,
                "share": share,
                "ceiling": spec.max_missing_fraction,
            },
        )


def _annotated(panel: AlignedPanel, spec: MissingDataSpec) -> AlignedPanel:
    """Return the panel with its report naming the policy that was applied.

    Args:
        panel: The panel.
        spec: The declared policy.

    Returns:
        A new panel sharing every array, whose report names the policy - so a
        preserved panel and an untouched one are distinguishable in the record.
    """
    return AlignedPanel(
        timestamps=panel.timestamps,
        bars=panel.bars,
        present=panel.present,
        report=_replace_report(panel.report, spec),
        columns=panel.columns,
    )


def _replace_report(
    report: AlignmentReport,
    spec: MissingDataSpec,
    *,
    dropped_rows: int | None = None,
    filled_values: dict[str, int] | None = None,
    rows: int | None = None,
) -> AlignmentReport:
    """Return a report with the missing-data outcome recorded.

    Args:
        report: The alignment's own report.
        spec: The declared policy.
        dropped_rows: How many rows the policy removed.
        filled_values: How many values the policy produced, per column.
        rows: The row count after the policy.

    Returns:
        A new report.
    """
    return AlignmentReport(
        policy=report.policy,
        rows=report.rows if rows is None else rows,
        source_rows=dict(report.source_rows),
        absent_bars=dict(report.absent_bars),
        filled_values=dict(report.filled_values if filled_values is None else filled_values),
        dropped_rows=report.dropped_rows if dropped_rows is None else dropped_rows,
        reference=report.reference,
        missing_policy=spec.policy,
    )
