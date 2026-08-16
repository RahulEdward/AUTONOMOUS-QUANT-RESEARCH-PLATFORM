"""Module 030 - Benchmarking suite.

**Status: planned.** This package is declared in ``architecture.yaml`` and
reserved by the roadmap; it is created by Module 030. The scope and the
boundary rules below are already binding: they are what the architecture
checker enforces, and what any implementation must satisfy.

Scope
    Measures the platform against itself over time: bars per second through the
    engine, indicator throughput, optimiser evaluations per hour, memory per
    concurrent study. Results are stored so that a regression is detected by
    comparison with the recorded baseline rather than by someone noticing that
    a run felt slow.

Planned surface
    * ``Benchmark`` - a named, repeatable workload.
    * ``BenchmarkSuite`` - the standard set run in CI.
    * ``BaselineStore`` - recorded results per commit and machine class.
    * ``RegressionDetector`` - statistically sound comparison.

Boundary
    Layer: **application**.
    Exercises the engine and the numeric layers; owned by no other package so
    that benchmarks can be added without touching production code.

See ``docs/ROADMAP.md`` for this module's dependencies, deliverables and
completion criteria.
"""

from __future__ import annotations

__all__: list[str] = []
