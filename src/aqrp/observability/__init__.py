"""Layer 4 - observability.

A research platform that cannot explain what it did is a platform whose results
cannot be trusted. Observability is therefore treated as a first-class
subsystem rather than as ``print`` statements that survived review.

Three faculties, one purpose:

* **logging** - what happened, in what order, with what context.
* **metrics** - how much, how often, how long, aggregated.
* **timing** - where the time went, at block and function granularity.

They share one design rule: *instrumentation is injected, never imported*.
A component receives a logger and a metrics registry; it does not reach for a
global. That is what allows a test to assert on what a component reported, and
what stops instrumentation from becoming a hidden dependency on process state.

This layer sits directly above :mod:`aqrp.config` and directly below everything
else. It reads validated configuration to build its topology; configuration in
turn never logs, because a configuration layer that logged would need logging
configured before configuration could be read. It does not import
:mod:`aqrp.domain` either, so a failure while importing the domain can still be
reported through configured sinks.
"""

from __future__ import annotations

from aqrp.observability.logging import (
    BoundLogger,
    LoggingRuntime,
    bind_context,
    clear_context,
    configure_logging,
    current_context,
    get_audit_logger,
    get_experiment_logger,
    get_logger,
    get_performance_logger,
    get_research_logger,
    set_context,
    shutdown_logging,
)
from aqrp.observability.metrics import Counter, Gauge, Histogram, MetricsRegistry
from aqrp.observability.timing import Stopwatch, instrument, measure

__all__ = [
    "BoundLogger",
    "Counter",
    "Gauge",
    "Histogram",
    "LoggingRuntime",
    "MetricsRegistry",
    "Stopwatch",
    "bind_context",
    "clear_context",
    "configure_logging",
    "current_context",
    "get_audit_logger",
    "get_experiment_logger",
    "get_logger",
    "get_performance_logger",
    "get_research_logger",
    "instrument",
    "measure",
    "set_context",
    "shutdown_logging",
]
