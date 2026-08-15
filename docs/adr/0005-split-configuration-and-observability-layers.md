# ADR-0005 — Split the platform layer into configuration and observability

* **Status:** Accepted
* **Date:** 2026-08-03
* **Module:** 001
* **Amends:** [ADR-0001](0001-layered-architecture-with-an-executable-contract.md)

## Context

The architecture originally had a single layer at index 3 named `platform`,
containing both `config` and `observability`. Both are cross-cutting services
consumed by everything above; grouping them looked natural.

The layer was declared `allow_intra_layer: false`, on the reasoning that two
unrelated cross-cutting services should not become entangled.

The architecture checker then rejected a real import:

```
layer: aqrp.observability.logging.setup (observability/platform) imports
       aqrp.config.models (config/platform), which its layer does not permit
       (src/aqrp/observability/logging/setup.py:48)
```

The import is legitimate and unavoidable: `configure_logging` builds the logging
topology from a validated `LoggingConfig`. The contract was wrong, not the code.

## Decision

Split the layer in two, ordered by the direction the dependency actually runs:

| Index | Layer | Packages | May import |
|---|---|---|---|
| 3 | `configuration` | `config` | kernel, utility |
| 4 | `observability` | `observability` | kernel, utility, **configuration** |

Every higher layer that named `platform` now names both.

The ordering is not arbitrary. The dependency between the two is real and
strictly one-directional:

* **Observability depends on configuration** — the logging topology, the sink
  set, the levels and the rotation policy all come from validated settings.
* **Configuration must never log** — logging is configured *from* configuration,
  so a configuration layer that logged would need logging configured before
  configuration could be read. That circularity is exactly what the layer
  ordering now forbids structurally.

## Alternatives considered

**Set `allow_intra_layer: true` on `platform`.** Rejected. It would have made
the checker pass while permitting the reverse import too — configuration logging
through observability — which is the circular dependency the split now prevents.
It fixes the symptom and licenses the disease.

**Move `LoggingConfig` into the kernel.** Rejected. The kernel is
dependency-free and holds no platform policy; a pydantic model of logging
settings is squarely platform policy. It would also fragment the configuration
tree across two layers.

**Have `configure_logging` take primitives instead of the model.** Considered
seriously. It would remove the import by translating the model into arguments in
the composition root, and it is a defensible design. Rejected because the
translation layer has to be maintained in lockstep with the model, adds no
capability, and hides the dependency rather than eliminating it — the logging
subsystem would still be shaped by the configuration model, just implicitly.

**Introduce directed intra-layer rules in the contract.** Rejected as
over-engineering. A rule saying "A may import B but not the reverse" *is* a
layer boundary; expressing it as a layer boundary keeps one concept instead of
two.

## Consequences

**Positive.** The one-directional dependency is now structural, and the
circularity that would deadlock start-up is impossible to introduce. Layer
indices above 3 shifted by one, which is a documentation change only.

**Negative.** Eleven layers rather than ten. Every `may_import` list that
mentioned `platform` now names two layers.

**Neutral.** This ADR is itself the evidence for ADR-0001: an executable
contract found a design flaw during initial construction that no reviewer had
noticed, and the resolution was to fix the design rather than to relax the rule.
