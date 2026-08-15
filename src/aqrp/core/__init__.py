"""Layer 0 - the kernel.

The kernel holds the primitives every other layer is allowed to depend on:
the error taxonomy, the ``Result`` type, identifiers, deterministic seeding,
the clock abstraction, component lifecycle, the registry and the
dependency-injection container.

Two rules keep this layer useful:

1. **It imports nothing from ``aqrp``.** Enforced by ``architecture.yaml``.
   The moment the kernel depends on configuration or logging, every module in
   the platform inherits that dependency and unit tests stop being unit tests.
2. **It contains no domain knowledge.** Nothing here knows what a price, a bar
   or a strategy is. Those live in :mod:`aqrp.domain`.

This ``__init__`` re-exports the kernel's public surface so that callers write
``from aqrp.core import Container`` rather than reaching into module paths that
may be reorganised.
"""

from __future__ import annotations

from aqrp.core.clock import Clock, FrozenClock, SimulationClock, SystemClock, ensure_utc
from aqrp.core.container import Container, Lifetime, ServiceKey
from aqrp.core.determinism import SeedScope, derive_seed, seed_all, seeded_random
from aqrp.core.errors import (
    ArchitectureError,
    ConfigurationError,
    ContainerError,
    DataIntegrityError,
    DependencyResolutionError,
    DuplicateRegistrationError,
    LifecycleError,
    NotFoundError,
    OperationTimeoutError,
    PlatformError,
    PluginError,
    ReproducibilityError,
    SerializationError,
    UnsupportedOperationError,
    ValidationError,
)
from aqrp.core.events import Event, EventBus, Subscription
from aqrp.core.identifiers import (
    ArtifactId,
    ExperimentId,
    RunId,
    content_id,
    new_artifact_id,
    new_experiment_id,
    new_run_id,
    validate_identifier,
)
from aqrp.core.lifecycle import (
    Component,
    ComponentState,
    HealthReport,
    HealthStatus,
    LifecycleManager,
)
from aqrp.core.registry import Registry
from aqrp.core.result import Err, Ok, Result, collect, partition
from aqrp.core.types import MISSING, Identified, JSONObject, JSONValue, Named, Sentinel

__all__ = [
    "MISSING",
    "ArchitectureError",
    "ArtifactId",
    "Clock",
    "Component",
    "ComponentState",
    "ConfigurationError",
    "Container",
    "ContainerError",
    "DataIntegrityError",
    "DependencyResolutionError",
    "DuplicateRegistrationError",
    "Err",
    "Event",
    "EventBus",
    "ExperimentId",
    "FrozenClock",
    "HealthReport",
    "HealthStatus",
    "Identified",
    "JSONObject",
    "JSONValue",
    "LifecycleError",
    "LifecycleManager",
    "Lifetime",
    "Named",
    "NotFoundError",
    "Ok",
    "OperationTimeoutError",
    "PlatformError",
    "PluginError",
    "Registry",
    "ReproducibilityError",
    "Result",
    "RunId",
    "SeedScope",
    "Sentinel",
    "SerializationError",
    "ServiceKey",
    "SimulationClock",
    "Subscription",
    "SystemClock",
    "UnsupportedOperationError",
    "ValidationError",
    "collect",
    "content_id",
    "derive_seed",
    "ensure_utc",
    "new_artifact_id",
    "new_experiment_id",
    "new_run_id",
    "partition",
    "seed_all",
    "seeded_random",
    "validate_identifier",
]
