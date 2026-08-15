"""Where a strategy's indicator and feature values come from during a replay.

The engine offers two modes, both safe, and records which one a run used. They
answer different objections and a study that cares about the answer should say
which it wants.

**Precomputed** builds the whole series once, through Module 011's and 012's
vectorised pipelines, and exposes it through :class:`~aqrp.engine.view.SeriesView`
- so a strategy still cannot read a value past the cursor. What this mode does
*not* prove by construction is that the computation itself never looked forward;
that is Module 011's truncation sweep, which every shipped feature and indicator
passes and which a bespoke one must.

**Streamed** allocates the same arrays and fills them one bar at a time from
:class:`~aqrp.indicators.streaming.IndicatorStream`, which recomputes over a
bounded buffer containing only bars at or before the current one. It is three
orders of magnitude slower and it needs no argument about the computation: at
bar *i* the value in slot *i* was produced from bars ``<= i`` and every later
slot is still ``nan``. It is the mode to reach for when a custom indicator's
causality is the thing in question.

Both modes write into an array of the replay's length, and the view refuses any
index past the cursor - so the *only* difference is when a slot gets its value,
never who can read it.

**Columns are computed on an instrument's own bars.** In a multi-instrument run
the replay timeline is the union of every instrument's timestamps, which for any
one instrument contains instants at which it did not trade. Computing an
indicator over the forward-filled series would feed it fabricated flat bars and
change every rolling window. The columns are therefore built on the original
series and *projected* onto the timeline afterwards.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import numpy as np

from aqrp.engine.enums import IndicatorMode
from aqrp.engine.errors import EngineConfigurationError
from aqrp.engine.view import ColumnViews, SeriesView

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from numpy.typing import NDArray

    from aqrp.engine.request import AlignedDataset
    from aqrp.engine.view import ReplayCursor

__all__ = ["ColumnEngine"]


class ColumnEngine:
    """Builds and serves the indicator and feature columns for one run.

    Example:
        >>> import numpy as np
        >>> from aqrp.domain.chunks import BarChunk
        >>> from aqrp.engine.request import align_dataset
        >>> from aqrp.engine.view import ReplayCursor
        >>> stamps = np.arange(
        ...     np.datetime64("2026-01-01T00:00", "ns"),
        ...     np.datetime64("2026-01-01T01:00", "ns"),
        ...     np.timedelta64(1, "m"),
        ... )
        >>> close = 100.0 + np.sin(np.arange(len(stamps)) / 5.0)
        >>> chunk = BarChunk.from_arrays(
        ...     stamps, close, close + 0.2, close - 0.2, close, np.full(len(stamps), 10.0)
        ... )
        >>> aligned = align_dataset({"X": chunk})
        >>> cursor = ReplayCursor(length=len(aligned))
        >>> columns = ColumnEngine(
        ...     aligned=aligned,
        ...     cursor=cursor,
        ...     indicators=("rsi",),
        ...     features=(),
        ... )
        >>> _ = cursor.advance()
        >>> "indicator_rsi_14" in columns.indicators("X")
        True
    """

    __slots__ = (
        "_aligned",
        "_cursor",
        "_feature_fingerprints",
        "_feature_views",
        "_indicator_fingerprints",
        "_indicator_views",
        "_mode",
        "_streams",
        "_targets",
        "_warnings",
    )

    def __init__(
        self,
        *,
        aligned: AlignedDataset,
        cursor: ReplayCursor,
        indicators: Sequence[Any] = (),
        features: Sequence[Any] = (),
        mode: IndicatorMode = IndicatorMode.PRECOMPUTED,
        timezone: str = "UTC",
    ) -> None:
        """Build every column the run needs.

        Args:
            aligned: The replay timeline and the projected series.
            cursor: The cursor every view reads through.
            indicators: Indicators to compute, in Module 012's shorthand.
            features: Features to compute, in Module 011's shorthand.
            mode: Where the values come from.
            timezone: Zone the session-anchored computations reckon a day in.

        Raises:
            EngineConfigurationError: If a named indicator or feature cannot be
                resolved, naming it - a strategy reading a column nobody built
                would otherwise fail on the first bar with a ``KeyError``.
        """
        self._aligned = aligned
        self._cursor = cursor
        self._mode = mode
        self._indicator_views: dict[str, ColumnViews] = {}
        self._feature_views: dict[str, ColumnViews] = {}
        self._indicator_fingerprints: dict[str, str] = {}
        self._feature_fingerprints: dict[str, str] = {}
        self._streams: list[tuple[str, Any, tuple[str, ...], tuple[str, ...]]] = []
        self._targets: dict[str, NDArray[np.float64]] = {}
        self._warnings: list[str] = []

        for symbol in aligned.symbols:
            self._build_features(symbol, features)
            if mode is IndicatorMode.STREAMED and indicators:
                self._build_streamed_indicators(symbol, indicators, timezone)
            else:
                self._build_precomputed_indicators(symbol, indicators, timezone)

    @property
    def mode(self) -> IndicatorMode:
        """Return which mode the run is using."""
        return self._mode

    @property
    def warnings(self) -> tuple[str, ...]:
        """Return anything a reader of the result must know about the columns."""
        return tuple(self._warnings)

    def indicators(self, symbol: str) -> ColumnViews:
        """Return one instrument's indicator columns.

        Args:
            symbol: The instrument.

        Returns:
            The columns, empty when none were requested.
        """
        return self._indicator_views.get(symbol, ColumnViews({}))

    def features(self, symbol: str) -> ColumnViews:
        """Return one instrument's feature columns.

        Args:
            symbol: The instrument.

        Returns:
            The columns, empty when none were requested.
        """
        return self._feature_views.get(symbol, ColumnViews({}))

    def indicator_views(self) -> dict[str, ColumnViews]:
        """Return the indicator columns for every instrument."""
        return dict(self._indicator_views)

    def feature_views(self) -> dict[str, ColumnViews]:
        """Return the feature columns for every instrument."""
        return dict(self._feature_views)

    def fingerprints(self) -> dict[str, Any]:
        """Return what identifies the computed columns, for the run manifest.

        Returns:
            The mode and each instrument's pipeline digests. An indicator
            convention is versioned, so a set recorded today and rebuilt after
            the convention changes produces a different digest - which is the
            point.
        """
        return {
            "mode": str(self._mode),
            "indicators": dict(sorted(self._indicator_fingerprints.items())),
            "features": dict(sorted(self._feature_fingerprints.items())),
        }

    def advance(self, index: int, bars: Mapping[str, Any]) -> None:
        """Fill this bar's slot in every streamed column.

        Args:
            index: The replay index just reached.
            bars: The bar snapshot per instrument.

        A no-op in precomputed mode. In streamed mode this is where the cost
        lives: one bounded recomputation per indicator per bar.
        """
        if self._mode is not IndicatorMode.STREAMED or not self._streams:
            return
        for symbol, stream, columns, outputs in self._streams:
            bar = bars.get(symbol)
            if bar is None or not self._aligned.alive[symbol][index]:
                # The instrument did not print a bar at this instant. Feeding
                # the stream a forward-filled duplicate would advance its window
                # by a bar that never traded; leaving the slot `nan` is the
                # honest record that no value existed.
                continue
            update = stream.update(
                timestamp=np.datetime64(bar.timestamp.replace(tzinfo=None), "ns"),
                open=bar.open,
                high=bar.high,
                low=bar.low,
                close=bar.close,
                volume=bar.volume,
            )
            for column, output in zip(columns, outputs, strict=True):
                self._targets[column][index] = update.values.get(output, float("nan"))

    # -- construction ----------------------------------------------------------

    def _build_precomputed_indicators(
        self,
        symbol: str,
        indicators: Sequence[Any],
        timezone: str,
    ) -> None:
        """Compute a whole indicator set and project it onto the timeline.

        Args:
            symbol: The instrument.
            indicators: The shorthand entries.
            timezone: Zone for the session-anchored indicators.

        Raises:
            EngineConfigurationError: If the set cannot be built.
        """
        if not indicators:
            return
        from aqrp.features.context import FeatureContext  # noqa: PLC0415 - heavy import, on demand
        from aqrp.indicators import IndicatorPipeline  # noqa: PLC0415 - heavy import, on demand

        chunk = self._original(symbol)
        try:
            pipeline = IndicatorPipeline.of(*indicators)
            result = pipeline.build(FeatureContext(chunk=chunk, timezone=timezone))
        except Exception as exc:  # noqa: BLE001 - re-raised as a typed engine error below
            self._raise_build_failure("indicator", symbol, indicators, exc)

        views = {
            name: SeriesView(
                f"{symbol}.{name}", self._aligned.project(symbol, result.frame[name]), self._cursor
            )
            for name in result.names()
        }
        self._indicator_views[symbol] = ColumnViews(views)
        self._indicator_fingerprints[symbol] = result.fingerprint
        if not result.is_usable:
            self._warnings.append(
                f"{symbol}: the indicator set reported validation findings; "
                "see the pipeline's validation report"
            )

    def _build_streamed_indicators(
        self,
        symbol: str,
        indicators: Sequence[Any],
        timezone: str,
    ) -> None:
        """Allocate streamed indicator columns, filled bar by bar.

        Args:
            symbol: The instrument.
            indicators: The shorthand entries.
            timezone: Zone for the session-anchored indicators.

        Raises:
            EngineConfigurationError: If an indicator cannot be bound.
        """
        from aqrp.indicators import IndicatorPipeline  # noqa: PLC0415 - heavy import, on demand
        from aqrp.indicators.contract import StreamingSemantics  # noqa: PLC0415 - on demand
        from aqrp.indicators.streaming import IndicatorStream  # noqa: PLC0415 - on demand

        try:
            pipeline = IndicatorPipeline.of(*indicators)
        except Exception as exc:  # noqa: BLE001 - re-raised as a typed engine error below
            self._raise_build_failure("indicator", symbol, indicators, exc)

        length = len(self._aligned)
        views: dict[str, SeriesView] = {}
        for binding in pipeline.bindings:
            columns = binding.column_names()
            outputs = tuple(output.name for output in binding.outputs())
            for column in columns:
                target = np.full(length, np.nan, dtype=np.float64)
                self._targets[column] = target
                views[column] = SeriesView(f"{symbol}.{column}", target, self._cursor)
            self._streams.append(
                (symbol, IndicatorStream(binding, timezone=timezone), columns, outputs)
            )
            if binding.definition.streaming is not StreamingSemantics.EXACT:
                self._warnings.append(
                    f"{symbol}: '{binding.name}' streams "
                    f"{binding.definition.streaming} rather than exactly; "
                    "its replayed values approach the whole-series values without matching them"
                )
        self._indicator_views[symbol] = ColumnViews(views)
        self._indicator_fingerprints[symbol] = pipeline.fingerprint()

    def _build_features(self, symbol: str, features: Sequence[Any]) -> None:
        """Compute a whole feature set and project it onto the timeline.

        Args:
            symbol: The instrument.
            features: The shorthand entries.

        Raises:
            EngineConfigurationError: If the set cannot be built.

        Features have no streamed mode. Module 011's incremental path is a
        chunked build rather than a bar-at-a-time one, so there is nothing here
        to offer that would be exact; a study needing a bar-at-a-time feature
        expresses it as an indicator, which has one.
        """
        if not features:
            return
        from aqrp.features import FeaturePipeline  # noqa: PLC0415 - heavy import, on demand
        from aqrp.features.context import FeatureContext  # noqa: PLC0415 - heavy import, on demand

        chunk = self._original(symbol)
        try:
            pipeline = FeaturePipeline.of(*features)
            result = pipeline.build(FeatureContext(chunk=chunk))
        except Exception as exc:  # noqa: BLE001 - re-raised as a typed engine error below
            self._raise_build_failure("feature", symbol, features, exc)

        views = {
            name: SeriesView(
                f"{symbol}.{name}", self._aligned.project(symbol, result.frame[name]), self._cursor
            )
            for name in result.names()
        }
        self._feature_views[symbol] = ColumnViews(views)
        self._feature_fingerprints[symbol] = result.fingerprint
        unbounded = pipeline.unbounded_features
        if unbounded:
            self._warnings.append(
                f"{symbol}: features {list(unbounded)} depend on every earlier bar; "
                "their values are exact here because the whole series was built at once"
            )

    def _original(self, symbol: str) -> Any:
        """Return an instrument's bars as supplied, before projection.

        Args:
            symbol: The instrument.

        Returns:
            The original chunk - the series an indicator must be computed on,
            because the projected one contains instants the instrument did not
            trade.
        """
        projected = self._aligned.chunks[symbol]
        index = self._aligned.source_index[symbol]
        rows = self._aligned.rows[symbol]
        if len(projected) == rows and bool(np.array_equal(index, np.arange(rows))):
            return projected
        first = np.zeros(rows, dtype=np.intp)
        seen = np.full(rows, fill_value=False)
        for position, source in enumerate(index):
            if not seen[source]:
                first[source] = position
                seen[source] = True
        return projected.take(first)

    def _raise_build_failure(
        self,
        kind: str,
        symbol: str,
        entries: Sequence[Any],
        cause: Exception,
    ) -> None:
        """Re-raise a pipeline failure as a typed engine error.

        Args:
            kind: ``indicator`` or ``feature``.
            symbol: The instrument being built for.
            entries: What was requested.
            cause: The originating failure.

        Raises:
            EngineConfigurationError: Always.
        """
        message = f"the requested {kind} set could not be built"
        raise EngineConfigurationError(
            message,
            context={
                "symbol": symbol,
                "requested": [str(entry) for entry in entries],
                "cause": str(cause),
            },
            cause=cause,
        ) from cause

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return (
            f"ColumnEngine(mode={self._mode}, "
            f"indicators={sorted(self._indicator_views)}, "
            f"features={sorted(self._feature_views)})"
        )
