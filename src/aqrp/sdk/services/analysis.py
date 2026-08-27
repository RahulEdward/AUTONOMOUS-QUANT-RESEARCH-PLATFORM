"""Statistics, robustness and optimisation: measuring, testing and searching.

Three services fronting Modules 019, 020 and 021, and the interesting thing
about the group is that the third is genuinely different from the first two.

**Statistics measures and does not rank.** Module 019 computes a number and says
how it was computed. It has no "best", no score and no verdict, and neither does
:class:`StatisticsService`.

**Robustness validates and does not search.** Module 020 perturbs what it was
given and reports how the answer moved. It records a trial count and applies no
correction to it, because a correction whose trial count comes from the same code
that chose the trials is not a correction.

**Optimisation searches — and records every candidate.** Module 021 is the
platform's *only* sanctioned search, and it is sanctioned precisely because it
writes down everything it tried. :class:`OptimizationService` therefore exposes
it and adds nothing: no second search loop, no candidate filtering, no "run this
a few times and keep the good one". Rule 3 (*the SDK must not perform parameter
searches*) does not forbid calling Module 021; it forbids the SDK **being** a
search, which is what a convenience wrapper that looped over configurations would
make it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, ClassVar

from aqrp.optimization import OPTIMIZATION_ENGINE_VERSION, OptimizationEngine
from aqrp.robustness import ROBUSTNESS_ENGINE_VERSION, RobustnessAnalyzer
from aqrp.sdk.capabilities import Capability
from aqrp.sdk.services.base import Service
from aqrp.statistics import STATISTICS_ENGINE_VERSION, PerformanceAnalyzer

if TYPE_CHECKING:
    from aqrp.optimization import OptimizationRequest, OptimizationResult, SearcherSpec
    from aqrp.robustness import (
        RobustnessConfig,
        RobustnessContext,
        RobustnessExperiment,
        RobustnessRequest,
        RobustnessResult,
        RobustnessSpec,
    )
    from aqrp.sdk.results import Response
    from aqrp.statistics import MetricSpec, PerformanceResult, Source, StatisticsConfig

__all__ = ["OptimizationService", "RobustnessService", "StatisticsService"]


class StatisticsService(Service):
    """Compute performance statistics. Module 019's public face.

    Delegates to :class:`aqrp.statistics.PerformanceAnalyzer`. Module 019
    *measures and does not rank*: it computes a metric, states its status, and
    reports an undefined statistic as undefined rather than as zero. This service
    inherits that whole and offers no comparison, no ranking and no verdict.

    Example:
        >>> from aqrp.sdk.capabilities import CapabilitySet
        >>> sorted(StatisticsService(capabilities=CapabilitySet.discover()).operations())
        ['analyze', 'available_metrics']
    """

    NAME: ClassVar[str] = "statistics"
    CAPABILITY: ClassVar[Capability] = Capability.STATISTICS
    DELEGATES_TO: ClassVar[tuple[str, ...]] = ("aqrp.statistics",)

    def analyze(
        self, source: Source, *, config: StatisticsConfig | None = None
    ) -> Response[PerformanceResult]:
        """Compute the configured statistics over a result source.

        Args:
            source: What to measure — Module 019's own source object.
            config: The statistics configuration. ``None`` uses Module 019's own
                default; the SDK supplies none of its own, because an
                annualisation basis or a risk-free policy chosen here would
                silently change every number a caller reads.

        Returns:
            The result, carrying Module 019's performance identity. Undefined
            and unavailable metrics stay distinguishable on it — rule 16.

        Raises:
            SDKCapabilityError: If statistics are not available here.
            SDKValidationError: If the source cannot be used.
            SDKExecutionError: If computation fails.
        """
        analyzer = PerformanceAnalyzer(config)
        return self._delegate(
            "analyze",
            lambda: analyzer.analyze(source),
            arguments={"source": _label(source), "config": _label(config)},
            source_version=STATISTICS_ENGINE_VERSION,
        )

    def available_metrics(
        self, *, config: StatisticsConfig | None = None
    ) -> Response[tuple[MetricSpec, ...]]:
        """Return the metrics this build can compute.

        Args:
            config: The statistics configuration.

        Returns:
            The metric specifications in Module 019's own order — not ordered by
            importance, because importance is a judgement this layer does not
            make.

        Raises:
            SDKCapabilityError: If statistics are not available here.
        """
        analyzer = PerformanceAnalyzer(config)
        return self._delegate(
            "available_metrics",
            analyzer.available_metrics,
            arguments={"config": _label(config)},
            source_version=STATISTICS_ENGINE_VERSION,
        )


class RobustnessService(Service):
    """Perturb and report. Module 020's public face.

    Delegates to :class:`aqrp.robustness.RobustnessAnalyzer`. Module 020
    *validates and does not search*: it applies the perturbations it was asked
    for and reports how the answer moved, records a trial count, and applies no
    multiple-testing correction to it — that correction belongs where the trials
    were chosen, which is Module 021.

    This service adds nothing to that. In particular it has no method that
    perturbs "until something breaks", because a stopping rule of that shape is
    a search.
    """

    NAME: ClassVar[str] = "robustness"
    CAPABILITY: ClassVar[Capability] = Capability.ROBUSTNESS
    DELEGATES_TO: ClassVar[tuple[str, ...]] = ("aqrp.robustness",)

    def analyze(
        self,
        request: RobustnessRequest | RobustnessContext,
        experiments: tuple[RobustnessExperiment, ...] = (),
        *,
        config: RobustnessConfig | None = None,
    ) -> Response[RobustnessResult]:
        """Run the declared robustness checks.

        Args:
            request: What to check, as Module 020 describes it.
            experiments: The experiments to run. The caller's — this service
                does not enumerate, generate or extend them.
            config: The robustness configuration.

        Returns:
            The result, carrying Module 020's robustness identity and its
            recorded trial count.

        Raises:
            SDKCapabilityError: If robustness is not available here.
            SDKValidationError: If the request is rejected.
            SDKExecutionError: If a check fails.
        """
        analyzer = RobustnessAnalyzer(config)
        return self._delegate(
            "analyze",
            lambda: analyzer.analyze(request, experiments),
            arguments={
                "request": _label(request),
                "experiments": len(experiments),
                "config": _label(config),
            },
            source_version=ROBUSTNESS_ENGINE_VERSION,
        )

    def available_checks(
        self, *, config: RobustnessConfig | None = None
    ) -> Response[tuple[RobustnessSpec, ...]]:
        """Return the checks this build can run.

        Args:
            config: The robustness configuration.

        Returns:
            The check specifications in Module 020's own order.

        Raises:
            SDKCapabilityError: If robustness is not available here.
        """
        analyzer = RobustnessAnalyzer(config)
        return self._delegate(
            "available_checks",
            analyzer.available_checks,
            arguments={"config": _label(config)},
            source_version=ROBUSTNESS_ENGINE_VERSION,
        )


class OptimizationService(Service):
    """Run the platform's one sanctioned search. Module 021's public face.

    Delegates to :class:`aqrp.optimization.OptimizationEngine`. Module 021 is
    the only place in AQRP permitted to search a parameter space, and it is
    permitted because it *records every candidate it evaluated*, including the
    ones it discarded — which is what makes a trial count trustworthy and a
    multiple-testing correction meaningful.

    **This service adds no search of its own.** There is no method here that
    loops, samples, filters candidates, or calls :meth:`optimize` more than once.
    Rule 3 forbids the SDK performing a parameter search; calling the module
    whose job that is, once, with the caller's own specification, is delegation.
    A convenience that ran three searches and returned the best of them would be
    a search — an unrecorded one, sitting above the layer built to record.

    **There is no "best" accessor.** The result carries Module 021's own
    selection under its own policy. A ``best()`` on this service would be a
    second selection rule, applied after the fact, by a layer with no record of
    how many candidates it saw.
    """

    NAME: ClassVar[str] = "optimization"
    CAPABILITY: ClassVar[Capability] = Capability.OPTIMIZATION
    DELEGATES_TO: ClassVar[tuple[str, ...]] = ("aqrp.optimization",)

    def __init__(self, *, engine: OptimizationEngine | None = None, **kwargs: Any) -> None:
        """Construct the service over an optimisation engine.

        Args:
            engine: The engine to front. A default
                :class:`~aqrp.optimization.OptimizationEngine` when omitted; a
                caller with their own evaluator or cache passes theirs.
            **kwargs: Passed to :class:`~aqrp.sdk.services.base.Service`.
        """
        super().__init__(**kwargs)
        self._engine = engine if engine is not None else OptimizationEngine()

    def optimize(self, request: OptimizationRequest) -> Response[OptimizationResult]:
        """Run exactly the search the request describes. Once.

        Args:
            request: Module 021's own request — the search space, the objective,
                the budget, the gate policy. **Passed through unchanged.** The
                SDK does not widen a space, relax a gate, extend a budget or
                substitute a searcher.

        Returns:
            The result, carrying Module 021's optimisation identity, its full
            candidate ledger and its own selection.

        Raises:
            SDKCapabilityError: If optimisation is not available here.
            SDKValidationError: If the specification is rejected.
            SDKExecutionError: If the search fails.
        """
        return self._delegate(
            "optimize",
            lambda: self._engine.optimize(request),
            arguments={"request": _label(request)},
            source_version=OPTIMIZATION_ENGINE_VERSION,
        )

    def available_searchers(self) -> Response[tuple[SearcherSpec, ...]]:
        """Return the search strategies this build offers.

        Returns:
            The searcher specifications in Module 021's own order. Not ranked,
            and with no default recommended: choosing a searcher is a research
            decision and belongs to the caller.

        Raises:
            SDKCapabilityError: If optimisation is not available here.
        """
        return self._delegate(
            "available_searchers",
            self._engine.available_searchers,
            arguments={},
            source_version=OPTIMIZATION_ENGINE_VERSION,
        )

    def available_objectives(self) -> Response[tuple[Any, ...]]:
        """Return the objectives this build can evaluate.

        Returns:
            The objective specifications in Module 021's own order.

        Raises:
            SDKCapabilityError: If optimisation is not available here.
        """
        return self._delegate(
            "available_objectives",
            self._engine.available_objectives,
            arguments={},
            source_version=OPTIMIZATION_ENGINE_VERSION,
        )


def _label(value: object) -> str:
    """Return a stable short label for an object, for a request identity.

    Args:
        value: The object, or ``None``.

    Returns:
        Its own identity where it publishes one, its type name otherwise, and
        ``"default"`` for ``None`` — so a call that accepted the module's own
        default fingerprints differently from one that supplied a configuration.
    """
    if value is None:
        return "default"
    for attribute in ("identity", "fingerprint", "digest", "request_id"):
        found = getattr(value, attribute, None)
        if found:
            return str(found)
    return type(value).__name__
