"""Which measurement this was, derived from its inputs alone.

A performance result is worth storing only if two runs that measured the same
result in the same way can be recognised as the same answer. That needs an
identity, and the identity has to come from the *inputs* rather than from the
outputs or from the clock.

**The identity covers five things.** Which source result, and which version of it.
The whole configuration - every convention, every threshold, every policy. The
metric set, as a digest over each selected metric's full specification including
its version. The benchmark, when one was supplied. And the engine's own version.
Change any of them and the result is a different answer to a different question;
change none and it is the same answer, whoever ran it and whenever.

**Time is not one of them.** A result records when it was produced, and that
timestamp is excluded from the identity and from every fingerprint. A result whose
identity moved every time it was regenerated could not be cached, could not be
compared, and could not be used to show that a strategy's measured performance had
not changed - which is most of what a stored performance record is for.

**The values are not one of them either.** Two runs over the same inputs produce
the same values, so including them would add nothing; and a result whose identity
depended on its own contents could not be looked up *before* the run, which is
exactly when a cache needs to look it up.

**The metric set has its own identifier.** "Which metrics, under which
definitions" is a question a caller asks without reference to any particular
result - when invalidating a cache after a metric's version changes, for instance -
so it is a first-class identifier rather than a component buried in another.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from aqrp.statistics.spec import metric_set_fingerprint
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Iterable

    from aqrp.statistics.benchmark import BenchmarkSeries
    from aqrp.statistics.config import StatisticsConfig
    from aqrp.statistics.observations import SourceRef
    from aqrp.statistics.spec import MetricSpec

__all__ = [
    "METRIC_SET_ID_PREFIX",
    "RESULT_ID_PREFIX",
    "STATISTICS_ENGINE_VERSION",
    "PerformanceIdentity",
    "derive_identity",
    "metric_set_id",
]

#: The statistics engine's own version. Bumped when a change to this package could
#: alter what a run reports for an unchanged source under an unchanged
#: configuration: a change to how a derived series is built, how an undefined value
#: is decided, or how the metric set is assembled. It is in every result identity
#: and in every cache key, so a result produced by a different engine is never
#: mistaken for one produced by this.
STATISTICS_ENGINE_VERSION: Final[str] = "1.0.0"

#: Prefix on every performance result identifier.
RESULT_ID_PREFIX: Final[str] = "ps-"

#: Prefix on every metric-set identifier.
METRIC_SET_ID_PREFIX: Final[str] = "ms-"


def metric_set_id(specs: Iterable[MetricSpec]) -> str:
    """Return the identifier of a set of metric definitions.

    Args:
        specs: The specifications of the metrics that ran, in any order.

    Returns:
        The fingerprint under the ``ms-`` prefix. Taken in identifier order, so two
        selections assembled differently share it; and over each specification in
        full, so a metric whose definition changed - and therefore whose version
        changed - changes it.

    Example:
        >>> metric_set_id(()) == metric_set_id(())
        True
        >>> metric_set_id(()).startswith("ms-")
        True
    """
    return f"{METRIC_SET_ID_PREFIX}{metric_set_fingerprint(specs)}"


@dataclass(frozen=True, slots=True, kw_only=True)
class PerformanceIdentity:
    """What a statistics run was, as identifiers a record can be keyed on.

    Attributes:
        result_id: The deterministic identifier of this measurement, prefixed
            ``ps-``. Two runs over one source under one configuration with one
            metric set share it.
        config_id: The configuration's own identifier.
        metric_set_id: The metric set's own identifier.
        source_id: Which result was measured.
        source_version: Which version of it.
        source_digest: A digest over the measured columns, so that two results
            claiming one identifier but holding different numbers cannot be
            confused.
        benchmark_fingerprint: The benchmark's digest, empty when none was
            supplied.
        engine_version: This package's version.

    Example:
        >>> identity = PerformanceIdentity(
        ...     result_id="ps-abc",
        ...     config_id="sc-def",
        ...     metric_set_id="ms-ghi",
        ...     source_id="run-1",
        ...     source_version="1.0.0",
        ...     source_digest="dddd",
        ... )
        >>> str(identity)
        'ps-abc over run-1 @ 1.0.0'
        >>> identity.is_same_measurement(identity)
        True
    """

    result_id: str
    config_id: str
    metric_set_id: str
    source_id: str
    source_version: str = ""
    source_digest: str = ""
    benchmark_fingerprint: str = ""
    engine_version: str = STATISTICS_ENGINE_VERSION

    def is_same_measurement(self, other: PerformanceIdentity) -> bool:
        """Return whether two identities describe one measurement.

        Args:
            other: The identity to compare against.

        Returns:
            ``True`` when the result identifiers match, which means the same source
            was measured under the same configuration by the same metric
            definitions.
        """
        return self.result_id == other.result_id

    def describe(self) -> dict[str, Any]:
        """Return the identity as a JSON-ready mapping.

        Returns:
            Every field.
        """
        return {
            "result_id": self.result_id,
            "config_id": self.config_id,
            "metric_set_id": self.metric_set_id,
            "source_id": self.source_id,
            "source_version": self.source_version,
            "source_digest": self.source_digest,
            "benchmark_fingerprint": self.benchmark_fingerprint,
            "engine_version": self.engine_version,
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        version = self.source_version or "unversioned"
        return f"{self.result_id} over {self.source_id} @ {version}"


def derive_identity(
    source: SourceRef,
    source_digest: str,
    config: StatisticsConfig,
    specs: Iterable[MetricSpec],
    *,
    benchmark: BenchmarkSeries | None = None,
    engine_version: str = STATISTICS_ENGINE_VERSION,
    scope: str = "",
) -> PerformanceIdentity:
    """Derive a performance result's identity from what the run was asked to do.

    Args:
        source: Which result was measured.
        source_digest: A digest over the measured columns.
        config: The conventions the run was asked for.
        specs: The specifications of the metrics that were selected.
        benchmark: The benchmark, when one was supplied. Part of the identity
            because a result compared against one index has not answered the
            question a result compared against another did.
        engine_version: This package's version, overridable so a caller can prove
            the version reaches the identity.
        scope: A description of the grouping or window, for a partial measurement.
            Empty for a whole-result run. Part of the identity because statistics
            over one instrument have not measured what statistics over the book
            measured, and two results claiming one identifier must mean one thing.

    Returns:
        The identity. No clock is read.

    Example:
        >>> from aqrp.statistics.config import StatisticsConfig
        >>> from aqrp.statistics.observations import SourceRef
        >>> reference = SourceRef(source_id="run-1", source_version="1", kind="backtest")
        >>> config = StatisticsConfig()
        >>> first = derive_identity(reference, "dig", config, ())
        >>> second = derive_identity(reference, "dig", config, ())
        >>> first.result_id == second.result_id
        True
        >>> derive_identity(reference, "other", config, ()).result_id == first.result_id
        False
    """
    ordered = tuple(specs)
    metrics = metric_set_id(ordered)
    stamp = benchmark.fingerprint() if benchmark is not None else ""
    digest = hash_value(
        {
            "engine": engine_version,
            "source_id": source.source_id,
            "source_version": source.source_version,
            "source_digest": source_digest,
            "config": config.fingerprint(),
            "metrics": metrics,
            "benchmark": stamp,
            "scope": scope,
        }
    )
    return PerformanceIdentity(
        result_id=f"{RESULT_ID_PREFIX}{digest}",
        config_id=config.config_id,
        metric_set_id=metrics,
        source_id=source.source_id,
        source_version=source.source_version,
        source_digest=source_digest,
        benchmark_fingerprint=stamp,
        engine_version=engine_version,
    )
