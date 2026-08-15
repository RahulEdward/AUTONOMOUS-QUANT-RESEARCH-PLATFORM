"""Module 028 - Monitoring and telemetry.

**Status: planned.** This package is declared in ``architecture.yaml`` and
reserved by the roadmap; it is created by Module 028. The scope and the
boundary rules below are already binding: they are what the architecture
checker enforces, and what any implementation must satisfy.

Scope
    Exports what ``aqrp.observability`` collects: metric exporters, health
    endpoints, alert rules and run-progress telemetry for long studies. The
    collection side stays in the platform layer; only the export side, which
    depends on whatever the deployment runs, lives here.

Planned surface
    * ``MetricsExporter`` - Prometheus and OpenTelemetry back ends.
    * ``HealthEndpoint`` - readiness and liveness from the lifecycle manager.
    * ``AlertRule`` - thresholds over collected metrics.
    * ``ProgressReporter`` - completion estimates for long-running work.

Boundary
    Layer: **infrastructure**.
    Reads the metrics registry and the lifecycle manager; never writes to
    either.

See ``docs/ROADMAP.md`` for this module's dependencies, deliverables and
completion criteria.
"""

from __future__ import annotations

__all__: list[str] = []
