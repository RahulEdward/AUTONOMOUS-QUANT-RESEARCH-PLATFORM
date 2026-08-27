"""Module 031 - the public SDK and platform interface.

**Module 031 exposes the platform; it does not become one.**

That sentence is the package. Everything below it is a consequence.

Scope
    A stable, typed, documented surface an external application programs
    against: a client, sessions, sixteen services fronting Modules 001-030, one
    error hierarchy, deterministic serialisation, capability discovery and an
    API version to pin. What the SDK exposes is a promise; what lives under
    ``aqrp.*`` is an implementation detail.

What it does
    Delegates. Every service method checks a capability, derives an ``sk-``
    request identity, calls into exactly one module from Modules 001-030, and
    wraps the answer in a :class:`~aqrp.sdk.results.Response` carrying
    provenance. The third step is the product; the rest is the envelope. Which
    module each service fronts is **declared** in ``DELEGATES_TO``, published
    through :meth:`~aqrp.sdk.client.AQRPClient.describe_services`, and checked by
    :mod:`aqrp.sdk.guard` - so the delegation architecture is inspectable at
    runtime rather than asserted in a docstring.

    Preserves what the platform said. A response reads the identity the
    producing module already derived; it never mints a second one. Warnings,
    limitations and status travel with the answer, and ``ok``, ``partial``,
    ``unavailable``, ``skipped`` and ``failed`` stay five different things.

    Translates failures without losing them. Forty-odd platform exception types
    map onto ten stable SDK codes, and every :class:`~aqrp.sdk.errors.SDKError`
    carries the original on ``cause`` and chains it. A caller who wants
    stability catches :class:`~aqrp.sdk.errors.SDKError`; one who wants the
    detail reads ``origin``.

What it does not do
    It computes nothing. No statistic, no ranking, no selection, no sizing, no
    stop, no profitability verdict, no ML, no embedding, no semantic search. It
    runs no search of its own and offers no method that loops over candidates,
    reruns a plan, or drives an agent to completion. It holds no global client,
    no global session, no cache, no retry, no background worker and no hidden
    connection. It never rewrites a caller's request: an argument that arrives
    is the argument that is sent.

    Those refusals are enforced by :mod:`aqrp.sdk.guard`, which checks that
    every service declares a real delegation target inside Modules 001-030, that
    this package imports no numeric or concurrency library, that it contains no
    unbounded loop, wait, retry or cache, and that it holds nothing mutable at
    module scope.

Where a decision belongs
    With the module that owns it. What to trade is Module 016's, how much is
    Module 015's, what to search is Module 021's - which records every candidate
    it evaluated, and is the only sanctioned search in the platform. An SDK
    convenience that looped over configurations would be a second search, an
    unrecorded one, sitting above the layer built to record.

Optional dependencies
    The SDK is usable with no MetaTrader terminal installed. Importing this
    package imports :mod:`aqrp.mt5`, which imports nothing from the vendor;
    :data:`~aqrp.sdk.capabilities.Capability.MT5_TERMINAL` reports whether a
    terminal can actually be reached, and only
    :meth:`~aqrp.sdk.services.mt5.MT5Service.connect` requires it.

Boundary
    Layer: **interfaces**.
    It may import every completed module, which is the point - it is their
    public face. It may **not** import :mod:`aqrp.interfaces`: the CLI is a
    consumer of the same services, not a dependency of the SDK, and the layer
    table would otherwise permit the inversion. Nor may it import any package
    owned by a module numbered after 031. See the
    ``the-sdk-exposes-and-does-not-implement`` boundary in ``architecture.yaml``
    and ``docs/adr/0043-the-sdk-exposes-and-does-not-implement.md``.

See ``docs/SDK.md`` for the full account, including the known limitations, and
``docs/ROADMAP.md`` for this module's dependencies, deliverables and completion
criteria.
"""

from __future__ import annotations

from aqrp.sdk.capabilities import Capability, CapabilitySet
from aqrp.sdk.client import AQRPClient, HealthStatus
from aqrp.sdk.config import AQRPConfig, ClientConfig, ConnectionConfig, SessionConfig
from aqrp.sdk.context import RequestContext
from aqrp.sdk.errors import (
    SDKCapabilityError,
    SDKConfigurationError,
    SDKConnectionError,
    SDKError,
    SDKErrorCode,
    SDKExecutionError,
    SDKNotFoundError,
    SDKRequestError,
    SDKSerializationError,
    SDKTimeoutError,
    SDKValidationError,
    SDKVersionError,
    translate,
)
from aqrp.sdk.guard import (
    ALLOWED_DELEGATION_TARGETS,
    FORBIDDEN_IMPORTS,
    FORBIDDEN_PATTERNS,
    verify_delegation,
    verify_no_computation_surface,
    verify_no_global_state,
    verify_sdk_boundary,
)
from aqrp.sdk.identity import Provenance, SDKIdentity
from aqrp.sdk.results import Err, Ok, Page, Pagination, Response, Result
from aqrp.sdk.services import (
    SERVICES,
    AgentService,
    BacktestService,
    DatasetService,
    ExecutionService,
    KnowledgeService,
    MemoryService,
    MonitoringService,
    MT5Service,
    OptimizationService,
    PortfolioService,
    ReportingService,
    ResearchService,
    RobustnessService,
    Service,
    StatisticsService,
    StrategyService,
    ValidationService,
)
from aqrp.sdk.session import Session
from aqrp.sdk.version import (
    API_VERSION,
    PLATFORM_VERSION,
    SDK_VERSION,
    SUPPORTED_API_VERSIONS,
    Deprecation,
    VersionInfo,
    check_compatibility,
    deprecated,
    deprecations,
)

__all__ = [
    "ALLOWED_DELEGATION_TARGETS",
    "API_VERSION",
    "FORBIDDEN_IMPORTS",
    "FORBIDDEN_PATTERNS",
    "PLATFORM_VERSION",
    "SDK_VERSION",
    "SERVICES",
    "SUPPORTED_API_VERSIONS",
    "AQRPClient",
    "AQRPConfig",
    "AgentService",
    "BacktestService",
    "Capability",
    "CapabilitySet",
    "ClientConfig",
    "ConnectionConfig",
    "DatasetService",
    "Deprecation",
    "Err",
    "ExecutionService",
    "HealthStatus",
    "KnowledgeService",
    "MT5Service",
    "MemoryService",
    "MonitoringService",
    "Ok",
    "OptimizationService",
    "Page",
    "Pagination",
    "PortfolioService",
    "Provenance",
    "ReportingService",
    "RequestContext",
    "ResearchService",
    "Response",
    "Result",
    "RobustnessService",
    "SDKCapabilityError",
    "SDKConfigurationError",
    "SDKConnectionError",
    "SDKError",
    "SDKErrorCode",
    "SDKExecutionError",
    "SDKIdentity",
    "SDKNotFoundError",
    "SDKRequestError",
    "SDKSerializationError",
    "SDKTimeoutError",
    "SDKValidationError",
    "SDKVersionError",
    "Service",
    "Session",
    "SessionConfig",
    "StatisticsService",
    "StrategyService",
    "ValidationService",
    "VersionInfo",
    "check_compatibility",
    "deprecated",
    "deprecations",
    "translate",
    "verify_delegation",
    "verify_no_computation_surface",
    "verify_no_global_state",
    "verify_sdk_boundary",
]
