"""Module 020 - Machine-learning layer.

**Status: planned.** This package is declared in ``architecture.yaml`` and
reserved by the roadmap; it is created by Module 020. The scope and the
boundary rules below are already binding: they are what the architecture
checker enforces, and what any implementation must satisfy.

Scope
    Supervised and unsupervised modelling under the platform's reproducibility
    rules: every fit records its seed, its feature fingerprint and its data
    window, and every split is purged and embargoed by construction because
    financial time series are neither independent nor identically distributed.

Planned surface
    * ``Model`` - the protocol, with fit/predict and recorded provenance.
    * ``ModelRegistry`` - versioned, fingerprinted stored models.
    * ``TrainingPipeline`` - split, fit, evaluate, record.
    * ``FeatureImportance`` - attribution that survives collinearity.

Boundary
    Layer: **application**.
    Consumes ``aqrp.features``; persists through ``aqrp.ports.storage``. Never
    selects its own validation scheme - that is ``aqrp.validation``.

See ``docs/ROADMAP.md`` for this module's dependencies, deliverables and
completion criteria.
"""

from __future__ import annotations

__all__: list[str] = []
