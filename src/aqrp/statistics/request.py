"""What a caller asked to have measured, as one recordable value.

A :class:`PerformanceRequest` carries the source, the conventions, the metric
selection, the optional benchmark, and the breakdowns the caller wants - and
nothing else. It fingerprints, it serialises, and it reads no clock, which is what
lets a result identity be derived before the run rather than after it.

**The caller names everything.** Which metrics, which annualisation, which
risk-free rate, which benchmark, which groupings, which time grains. This module
supplies no benchmark, chooses no grain and picks no grouping. Every default here
is either "all of them" - the whole metric catalogue - or "none of them" - no
benchmark, no groupings, no period breakdowns - and never "the one that suits".

**Groupings are values, not callables.** A caller groups by a recorded trade
attribute from a closed set. That is what lets a grouping fingerprint, and it is
what stops a grouping being an arbitrary predicate that could select a favourable
subset without leaving a trace of having done so.

**Nothing is ranked.** The request has no notion of a primary metric, a sort order
or a comparison. Groups come back in sorted key order; metrics come back in
identifier order; and nothing anywhere returns "the best".
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Final

from aqrp.statistics.config import StatisticsConfig
from aqrp.statistics.observations import Observations, observations_from_backtest
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Sequence

    from aqrp.engine.result import BacktestResult
    from aqrp.execution.costing import CostBreakdown
    from aqrp.statistics.benchmark import BenchmarkSeries
    from aqrp.statistics.enums import PeriodGrain, TradeGroupBy

__all__ = ["REQUEST_ID_PREFIX", "PerformanceRequest"]

#: Prefix on every performance request identifier.
REQUEST_ID_PREFIX: Final[str] = "pq-"


@dataclass(frozen=True, slots=True, kw_only=True)
class PerformanceRequest:
    """One measurement, fully specified.

    Attributes:
        observations: The normalised result to measure.
        config: The conventions to measure it under.
        metrics: Which metrics to compute, by identifier. Every registered metric
            when empty, which is the usual case: a performance report that omitted
            metrics without saying which would be a report a reader could not
            interpret.
        benchmark: The benchmark to compare against, supplied explicitly or not at
            all.
        groupings: Trade attributes to break the statistics down by. Empty by
            default; the caller names them.
        grains: Calendar buckets to break the statistics down by. Empty by default.
        sides: Produce the long and short breakdowns. On by default, and skipped
            for a side the result never traded - a long-only rule has no short
            statistics rather than short statistics that are all zero.
        name: A label for the measurement, for a human reader.

    Example:
        >>> import numpy as np
        >>> series = Observations.of(
        ...     timestamps=np.array(["2026-01-01", "2026-01-02"], dtype="datetime64[ns]"),
        ...     equity=[100.0, 110.0],
        ... )
        >>> request = PerformanceRequest(observations=series)
        >>> request.request_id.startswith("pq-")
        True
        >>> PerformanceRequest(observations=series).request_id == request.request_id
        True
    """

    observations: Observations
    config: StatisticsConfig = field(default_factory=StatisticsConfig)
    metrics: tuple[str, ...] = ()
    benchmark: BenchmarkSeries | None = None
    groupings: tuple[TradeGroupBy, ...] = ()
    grains: tuple[PeriodGrain, ...] = ()
    sides: bool = True
    name: str = ""

    def __post_init__(self) -> None:
        """Normalise the selections so two equivalent requests fingerprint alike.

        The metric identifiers, the groupings and the grains are held sorted and
        de-duplicated. A request that asked for the same three metrics in a
        different order is the same request, and one whose identity said otherwise
        would defeat the cache it exists to key.
        """
        object.__setattr__(self, "metrics", tuple(sorted(set(self.metrics))))
        object.__setattr__(
            self, "groupings", tuple(sorted(set(self.groupings), key=lambda item: item.value))
        )
        object.__setattr__(
            self, "grains", tuple(sorted(set(self.grains), key=lambda item: item.value))
        )

    @classmethod
    def of(
        cls,
        result: BacktestResult,
        *,
        breakdowns: Sequence[CostBreakdown] | None = None,
        session_ids: Sequence[str] = (),
        **overrides: Any,
    ) -> PerformanceRequest:
        """Build a request over a completed backtest.

        Args:
            result: The completed run. Read, never modified.
            breakdowns: Module 014 cost breakdowns for the same run, when the
                caller has them. Without them, market impact and venue fees are
                reported ``NOT_APPLICABLE`` rather than zero.
            session_ids: A session label per observation, when the caller has
                labelled the replay.
            **overrides: Any other field of the request.

        Returns:
            The request, with the source's name carried onto it.
        """
        observations = observations_from_backtest(
            result, breakdowns=breakdowns, session_ids=session_ids
        )
        overrides.setdefault("name", result.name)
        return cls(observations=observations, **overrides)

    @classmethod
    def over(
        cls,
        observations: Observations,
        **overrides: Any,
    ) -> PerformanceRequest:
        """Build a request over an already-normalised result.

        Args:
            observations: The normalised result.
            **overrides: Any other field.

        Returns:
            The request.
        """
        return cls(observations=observations, **overrides)

    def with_config(self, config: StatisticsConfig) -> PerformanceRequest:
        """Return a copy measured under different conventions.

        Args:
            config: The conventions.

        Returns:
            A new request; this one is unchanged.
        """
        return replace(self, config=config)

    def with_benchmark(self, benchmark: BenchmarkSeries) -> PerformanceRequest:
        """Return a copy compared against a benchmark.

        Args:
            benchmark: The benchmark, supplied explicitly.

        Returns:
            A new request; this one is unchanged.
        """
        return replace(self, benchmark=benchmark)

    def selecting(self, *metric_ids: str) -> PerformanceRequest:
        """Return a copy computing only the named metrics.

        Args:
            *metric_ids: The identifiers.

        Returns:
            A new request; this one is unchanged.
        """
        return replace(self, metrics=tuple(metric_ids))

    @property
    def request_id(self) -> str:
        """Return the request's deterministic identifier.

        Returns:
            The fingerprint under the ``pq-`` prefix. Two requests that would
            produce the same result share it.
        """
        return f"{REQUEST_ID_PREFIX}{self.fingerprint()}"

    def fingerprint(self) -> str:
        """Return a content digest over everything the request asks for.

        Returns:
            A hex digest over the source's identity and column digest, the
            configuration, the selection, the benchmark and the breakdowns. No
            clock is read.
        """
        return hash_value(
            {
                "source": self.observations.identity.describe(),
                "digest": self.observations.content_digest(),
                "config": self.config.fingerprint(),
                "metrics": list(self.metrics),
                "benchmark": (self.benchmark.fingerprint() if self.benchmark is not None else ""),
                "groupings": [item.value for item in self.groupings],
                "grains": [item.value for item in self.grains],
                "sides": self.sides,
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the request as a JSON-ready mapping.

        Returns:
            What was asked for, never the columns themselves: a ten-million-point
            equity curve does not belong in a request record, and its digest
            identifies it exactly.
        """
        return {
            "request_id": self.request_id,
            "name": self.name,
            "source": self.observations.describe(),
            "config": self.config.describe(),
            "metrics": list(self.metrics) or "all",
            "benchmark": (self.benchmark.describe() if self.benchmark is not None else None),
            "groupings": [item.value for item in self.groupings],
            "grains": [item.value for item in self.grains],
            "sides": self.sides,
        }

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        selection = "all" if not self.metrics else f"{len(self.metrics)} metric(s)"
        return (
            f"PerformanceRequest(source={self.observations.identity.source_id!r}, "
            f"metrics={selection}, benchmark={self.benchmark is not None})"
        )
