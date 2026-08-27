"""Reporting, charting, monitoring and benchmarking: what the platform says about itself.

Two services fronting four packages — Modules 028 and 029 — grouped because they
answer the same question from two directions: *what happened, and how do I look
at it?*

**A report presents and does not judge.** :class:`ReportingService` renders the
report it is given. It computes no metric at render time, interpolates nothing,
draws no gap it was not given, and writes no summary on an author's behalf.

**Measurement observes and does not steer.** :class:`MonitoringService` records
what a caller hands it and returns snapshots. It never polls, never infers a
health state from a metric, and never acts — an observer that intervenes has
stopped observing, and the intervention would be attributed to nobody.

Benchmarking is exposed through the same service because it is Module 029's
other half, and because an integrator asking "how is the platform behaving?" is
asking one question. The two packages are in different layers and cannot see
each other; this service holds a reference to each and mixes nothing.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, ClassVar

from aqrp.benchmarking import BenchmarkRunner
from aqrp.charting import JsonChartRenderer, SvgChartRenderer
from aqrp.monitoring import InMemoryMonitorCollector
from aqrp.reporting import JsonReportRenderer, MarkdownReportRenderer
from aqrp.sdk.capabilities import Capability
from aqrp.sdk.errors import SDKErrorCode, SDKRequestError
from aqrp.sdk.services.base import Service

if TYPE_CHECKING:
    from datetime import datetime

    from aqrp.benchmarking import BenchmarkContext, BenchmarkRun, BenchmarkSpec
    from aqrp.charting import ChartSpec, RenderedChart
    from aqrp.monitoring import (
        MonitorCollector,
        MonitorEvent,
        MonitorHealth,
        MonitoringSnapshot,
        MonitorMetric,
    )
    from aqrp.reporting import Report, ReportArtifact
    from aqrp.sdk.results import Response

__all__ = ["MonitoringService", "ReportingService"]

#: The report renderers this service exposes, by format name. A mapping rather
#: than a chain of conditionals, so adding a format is an edit to data - and so
#: an unknown format name is refused by lookup rather than falling through to a
#: default the caller did not choose.
_REPORT_RENDERERS: dict[str, Any] = {
    "markdown": MarkdownReportRenderer,
    "json": JsonReportRenderer,
}

#: The chart renderers this service exposes, by format name.
_CHART_RENDERERS: dict[str, Any] = {
    "svg": SvgChartRenderer,
    "json": JsonChartRenderer,
}


class ReportingService(Service):
    """Render reports and charts. Module 028's public face.

    Delegates to :mod:`aqrp.reporting` and :mod:`aqrp.charting`. Module 028
    *presents results and does not judge them*: no ranking, no winner, no
    profitability verdict, no metric computed at render time, no interpolation,
    no summary written on an author's behalf. A chart with a gap in it draws a
    gap.

    This service adds a format lookup and nothing else. **An unknown format is
    refused**, never silently rendered as the default — a caller who asked for
    HTML and received Markdown would not find out until somebody read it.

    Example:
        >>> from aqrp.sdk.capabilities import CapabilitySet
        >>> service = ReportingService(capabilities=CapabilitySet.discover())
        >>> service.report_formats()
        ('json', 'markdown')
        >>> service.chart_formats()
        ('json', 'svg')
    """

    NAME: ClassVar[str] = "reporting"
    CAPABILITY: ClassVar[Capability] = Capability.REPORTING
    DELEGATES_TO: ClassVar[tuple[str, ...]] = ("aqrp.reporting", "aqrp.charting")

    @staticmethod
    def report_formats() -> tuple[str, ...]:
        """Return the report formats this build can render.

        Returns:
            The format names, sorted. Asked rather than assumed, so a caller
            branches instead of discovering an unsupported format at render
            time.
        """
        return tuple(sorted(_REPORT_RENDERERS))

    @staticmethod
    def chart_formats() -> tuple[str, ...]:
        """Return the chart formats this build can render.

        Returns:
            The format names, sorted.
        """
        return tuple(sorted(_CHART_RENDERERS))

    def render_report(self, report: Report, *, fmt: str = "markdown") -> Response[ReportArtifact]:
        """Render a report in a declared format.

        Args:
            report: The report to render. Passed through unchanged: this service
                adds no section, no caveat and no summary.
            fmt: Which format. Must be one of :meth:`report_formats`.

        Returns:
            The artefact, carrying Module 028's own report identity — which
            includes the warnings and limitations, so a document with a caveat
            removed is a different document.

        Raises:
            SDKCapabilityError: If reporting is not available here.
            SDKRequestError: If the format is not one this build renders.
            SDKExecutionError: If rendering fails.
        """
        renderer = _lookup(_REPORT_RENDERERS, fmt, kind="report")
        return self._delegate(
            "render_report",
            lambda: renderer().render(report),
            arguments={"report": _label(report), "fmt": fmt},
            source_module="aqrp.reporting",
        )

    def render_chart(self, spec: ChartSpec, *, fmt: str = "svg") -> Response[RenderedChart]:
        """Render a chart in a declared format.

        Args:
            spec: The chart specification. Passed through unchanged: no axis is
                rescaled, no series smoothed, no gap filled.
            fmt: Which format. Must be one of :meth:`chart_formats`.

        Returns:
            The rendered chart.

        Raises:
            SDKCapabilityError: If reporting is not available here.
            SDKRequestError: If the format is not one this build renders.
            SDKExecutionError: If rendering fails.
        """
        renderer = _lookup(_CHART_RENDERERS, fmt, kind="chart")
        return self._delegate(
            "render_chart",
            lambda: renderer().render(spec),
            arguments={"spec": _label(spec), "fmt": fmt},
            source_module="aqrp.charting",
        )


class MonitoringService(Service):
    """Record observations and run declared benchmarks. Module 029's public face.

    Delegates to :mod:`aqrp.monitoring` and :mod:`aqrp.benchmarking`. The two
    are in different layers and cannot import each other; this service holds a
    reference to each and mixes nothing between them.

    **It observes and measures; it does not act, and it does not choose.** There
    is no method here that restarts, throttles, scales, drains, kills, alerts or
    pages. There is none that ranks a run, picks a fastest, generates a workload
    or tunes a tolerance. And nothing polls: values are handed in, because a
    poller runs inside the process it measures and perturbs exactly the timings
    somebody is reading.
    """

    NAME: ClassVar[str] = "monitoring"
    CAPABILITY: ClassVar[Capability] = Capability.MONITORING
    DELEGATES_TO: ClassVar[tuple[str, ...]] = ("aqrp.monitoring", "aqrp.benchmarking")

    def __init__(
        self,
        *,
        collector: MonitorCollector | None = None,
        runner: BenchmarkRunner | None = None,
        **kwargs: Any,
    ) -> None:
        """Construct the service over a collector and a benchmark runner.

        Args:
            collector: Where observations go. A fresh
                :class:`~aqrp.monitoring.InMemoryMonitorCollector` when omitted,
                held on this service instance and nowhere else — there is no
                module-level collector, so two clients never share one.
            runner: The benchmark runner. A default one when omitted.
            **kwargs: Passed to :class:`~aqrp.sdk.services.base.Service`.
        """
        super().__init__(**kwargs)
        self._collector = collector if collector is not None else InMemoryMonitorCollector()
        self._runner = runner if runner is not None else BenchmarkRunner()

    @property
    def collector(self) -> MonitorCollector:
        """Return the collector this service records into.

        Returns:
            The collector. Exposed so a host application can hand in its own and
            read it back — the SDK holds no global one.
        """
        return self._collector

    def record(self, metric: MonitorMetric) -> Response[None]:
        """Record one observation exactly as supplied.

        Args:
            metric: The observation. Module 029 refuses one whose reading and
                status disagree, and this service does not soften that: an
                unavailable probe cannot acquire a zero on the way through.

        Returns:
            An empty response carrying the provenance of the record.

        Raises:
            SDKCapabilityError: If monitoring is not available here.
            SDKValidationError: If the observation contradicts its own status.
        """
        return self._delegate(
            "record",
            lambda: self._collector.record(metric),
            arguments={"metric": _label(metric)},
            source_module="aqrp.monitoring",
        )

    def record_event(self, event: MonitorEvent) -> Response[None]:
        """Record one event exactly as supplied.

        Args:
            event: The occurrence.

        Returns:
            An empty response carrying the provenance of the record.

        Raises:
            SDKCapabilityError: If monitoring is not available here.
        """
        return self._delegate(
            "record_event",
            lambda: self._collector.record_event(event),
            arguments={"event": _label(event)},
            source_module="aqrp.monitoring",
        )

    def record_health(self, health: MonitorHealth) -> Response[None]:
        """Record one health report a component made about itself.

        Args:
            health: The report. **A component's own statement** — this service
                never infers a health state from a metric, because that needs a
                threshold and the threshold would be one this layer chose.

        Returns:
            An empty response carrying the provenance of the record.

        Raises:
            SDKCapabilityError: If monitoring is not available here.
        """
        return self._delegate(
            "record_health",
            lambda: self._collector.record_health(health),
            arguments={"health": _label(health)},
            source_module="aqrp.monitoring",
        )

    def snapshot(
        self, *, label: str, taken_at: datetime | None = None
    ) -> Response[MonitoringSnapshot]:
        """Take a snapshot of everything recorded so far.

        Args:
            label: The caller's name for this snapshot.
            taken_at: When it was taken. Metadata; reaches no digest, so two
                snapshots of identical state agree on their identifier.

        Returns:
            The snapshot, carrying Module 029's own ``qn-`` identity.

        Raises:
            SDKCapabilityError: If monitoring is not available here.
            SDKValidationError: If the snapshot cannot be assembled.
        """
        return self._delegate(
            "snapshot",
            lambda: self._collector.snapshot(label=label, taken_at=taken_at),
            arguments={"label": label},
            source_module="aqrp.monitoring",
        )

    def run_benchmark(
        self,
        spec: BenchmarkSpec,
        *,
        context: BenchmarkContext | None = None,
        strict: bool = False,
    ) -> Response[BenchmarkRun]:
        """Run one declared benchmark.

        Args:
            spec: What to measure. **The caller's declaration** — this service
                generates no workload, because a suite that chose what to
                measure would be searching a space nobody declared.
            context: The benchmark context.
            strict: Whether a failing workload should raise rather than be
                recorded as failed.

        Returns:
            The run, carrying Module 029's own identity. A measurement reports
            samples and their spread and no single number, because no timer
            supports one.

        Raises:
            SDKCapabilityError: If monitoring is not available here.
            SDKExecutionError: If the workload fails and ``strict`` is set.
        """
        return self._delegate(
            "run_benchmark",
            lambda: self._runner.run(spec, context=context, strict=strict),
            arguments={"spec": _label(spec), "strict": strict},
            source_module="aqrp.benchmarking",
        )


def _lookup(table: dict[str, Any], fmt: str, *, kind: str) -> Any:
    """Return a renderer by format name, refusing an unknown one.

    Args:
        table: The renderer table.
        fmt: The requested format.
        kind: ``"report"`` or ``"chart"``, for the error message.

    Returns:
        The renderer class.

    Raises:
        SDKRequestError: If the format is unknown. Refused rather than defaulted
            — a caller who asked for a format this build does not have should
            find out at the call, not when somebody opens the output.
    """
    renderer = table.get(fmt)
    if renderer is None:
        message = f"this build does not render {kind}s in the requested format"
        raise SDKRequestError(
            message,
            code=SDKErrorCode.REQUEST,
            context={"format": fmt, "available": sorted(table)},
        )
    return renderer


def _label(value: object) -> str:
    """Return a stable short label for an object, for a request identity.

    Args:
        value: The object.

    Returns:
        Its own identity where it publishes one, and its type name otherwise.
    """
    for attribute in ("identity", "report_id", "metric_id", "spec_id", "fingerprint", "digest"):
        found = getattr(value, attribute, None)
        if found:
            return str(found)
    return type(value).__name__
