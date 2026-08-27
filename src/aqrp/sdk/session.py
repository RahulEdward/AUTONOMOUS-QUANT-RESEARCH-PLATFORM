"""One platform instance, held for as long as a caller wants it.

A :class:`Session` is a wired :class:`~aqrp.bootstrap.Application` plus the
services that front it. It is opened, used and closed — and it is an object a
caller holds, never a module-level thing they reach for.

**Why there is no module-level session.** ``aqrp.sdk.session()`` returning a
process-wide instance would be convenient and would be the single worst decision
available here. A platform instance owns a configuration, a seed scope, a
database pool and a plugin set; two parts of an application sharing one without
saying so would find their runs sharing a seed and their artefacts sharing a run
identity. So there is no global, no cache, no ``get_session`` and no ``atexit``
hook. Rule "no global mutable client state".

**Closed is terminal.** A session that has been closed is not reopened in place:
reopening would let a run identity outlive the run it identified, and every
artefact written before the reopen would silently claim kinship with those
written after. Callers open a new session, which is cheap and says what happened.

**Services are built once, at open.** They hold no state of their own beyond the
collaborators the caller gave them, so building them eagerly costs nothing and
means :meth:`Session.services` is a property rather than a factory that could
hand two callers two different objects.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Self

from aqrp.bootstrap import create_application
from aqrp.sdk.capabilities import CapabilitySet
from aqrp.sdk.config import AQRPConfig, SessionConfig
from aqrp.sdk.errors import SDKConnectionError, SDKErrorCode, translate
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

if TYPE_CHECKING:
    from types import TracebackType

    from aqrp.bootstrap import Application
    from aqrp.sdk.context import RequestContext

__all__ = ["Session"]


class Session:
    """A wired platform instance and the services that front it.

    Args:
        platform: Which platform instance to build.
        capabilities: What this session may do.
        config: How the session behaves — whether it starts lifecycle
            components, and the default request context.

    Raises:
        SDKConfigurationError: If the platform cannot be configured.
        SDKConnectionError: If the session is used before it is opened, or after
            it is closed.

    Example:
        >>> from aqrp.sdk.capabilities import CapabilitySet
        >>> from aqrp.sdk.config import AQRPConfig, SessionConfig
        >>> session = Session(
        ...     platform=AQRPConfig(profile="testing", setup_logging=False),
        ...     capabilities=CapabilitySet.discover(),
        ...     config=SessionConfig(start_components=False),
        ... )
        >>> session.is_open
        False
        >>> with session as live:
        ...     live.statistics.name
        'statistics'
        >>> session.is_open
        False
    """

    def __init__(
        self,
        *,
        platform: AQRPConfig | None = None,
        capabilities: CapabilitySet | None = None,
        config: SessionConfig | None = None,
    ) -> None:
        """Construct a session, building nothing and starting nothing.

        Args:
            platform: Which platform instance to build.
            capabilities: What this session may do; discovered when omitted.
            config: How the session behaves.
        """
        self._platform_config = platform if platform is not None else AQRPConfig()
        self._capabilities = capabilities if capabilities is not None else CapabilitySet.discover()
        self._config = config if config is not None else SessionConfig()
        self._application: Application | None = None
        self._services: dict[str, Service] = {}
        self._closed = False

    @property
    def is_open(self) -> bool:
        """Return whether this session currently holds a platform instance."""
        return self._application is not None

    @property
    def capabilities(self) -> CapabilitySet:
        """Return what this session may do."""
        return self._capabilities

    @property
    def context(self) -> RequestContext:
        """Return the default request context applied to calls that supply none."""
        return self._config.default_context

    @property
    def application(self) -> Application:
        """Return the wired platform instance.

        Returns:
            The :class:`~aqrp.bootstrap.Application`. Exposed deliberately: an
            integrator who needs something the SDK does not curate should reach
            the platform directly rather than have the SDK grow a method for
            every internal — and reaching it through a named property makes that
            dependency visible in their code.

        Raises:
            SDKConnectionError: If the session is not open.
        """
        if self._application is None:
            message = "this session is not open"
            raise SDKConnectionError(
                message,
                code=SDKErrorCode.CONNECTION,
                context={
                    "closed": self._closed,
                    "remedy": "use the session as a context manager, or call open()",
                },
            )
        return self._application

    def open(self) -> Self:
        """Build the platform instance and the services over it.

        Returns:
            This session, so it reads as a context manager.

        Raises:
            SDKConnectionError: If the session is already open, or was closed.
            SDKConfigurationError: If configuration cannot be resolved.
        """
        if self._closed:
            message = "a closed session is not reopened; construct a new one"
            raise SDKConnectionError(message, code=SDKErrorCode.CONNECTION)
        if self._application is not None:
            message = "this session is already open"
            raise SDKConnectionError(message, code=SDKErrorCode.CONNECTION)
        try:
            application = create_application(
                profile=self._platform_config.profile,
                overrides=dict(self._platform_config.overrides),
                root=self._platform_config.root,
                setup_logging=self._platform_config.setup_logging,
            )
        except Exception as exc:
            raise translate(exc, operation="session.open") from exc
        if self._config.start_components:
            try:
                application.start()
            except Exception as exc:
                raise translate(exc, operation="session.start") from exc
        self._application = application
        self._services = self._build_services()
        return self

    def close(self) -> None:
        """Stop the platform instance and release the services.

        Idempotent for a session that never opened and for one already closed,
        so a caller unwinding from an error need not know which state they are
        in.

        Raises:
            SDKExecutionError: If a lifecycle component fails to stop. Every
                component is given its turn before the error is raised, and the
                session is marked closed either way — a session that failed to
                stop cleanly is still not one to keep using.
        """
        application = self._application
        self._application = None
        self._services = {}
        self._closed = True
        if application is None or not self._config.start_components:
            return
        try:
            application.stop()
        except Exception as exc:
            raise translate(exc, operation="session.close") from exc

    def services(self) -> dict[str, Service]:
        """Return every service this session offers, by public name.

        Returns:
            A **copy** of the mapping, so a caller cannot add or remove services
            on a live session — rule 11, and the reason this is a method rather
            than an attribute.

        Raises:
            SDKConnectionError: If the session is not open.
        """
        self._ensure_open("services")
        return dict(self._services)

    def service(self, name: str) -> Service:
        """Return one service by its public name.

        Args:
            name: The service's public name, such as ``"statistics"``.

        Returns:
            The service.

        Raises:
            SDKConnectionError: If the session is not open.
            SDKNotFoundError: If no such service exists. The error lists the
                names that do, because a typo and an unavailable service are
                different problems and the message should say which.
        """
        self._ensure_open("service")
        found = self._services.get(name)
        if found is None:
            from aqrp.sdk.errors import SDKNotFoundError  # noqa: PLC0415

            message = "this session offers no service under that name"
            raise SDKNotFoundError(
                message,
                code=SDKErrorCode.NOT_FOUND,
                context={"name": name, "available": sorted(self._services)},
            )
        return found

    # ---- typed accessors -------------------------------------------------
    # One property per service. Verbose on purpose: an integrator gets
    # completion and a type without having to remember a string key, and a
    # renamed service becomes a type error rather than a KeyError at runtime.

    @property
    def datasets(self) -> DatasetService:
        """Return the dataset service (Module 017)."""
        return self._typed("datasets", DatasetService)

    @property
    def validation(self) -> ValidationService:
        """Return the validation service (Module 018)."""
        return self._typed("validation", ValidationService)

    @property
    def backtest(self) -> BacktestService:
        """Return the backtest service (Module 013)."""
        return self._typed("backtest", BacktestService)

    @property
    def execution(self) -> ExecutionService:
        """Return the execution and cost service (Module 014)."""
        return self._typed("execution", ExecutionService)

    @property
    def portfolio(self) -> PortfolioService:
        """Return the portfolio and risk service (Module 015)."""
        return self._typed("portfolio", PortfolioService)

    @property
    def strategies(self) -> StrategyService:
        """Return the strategy service (Module 016)."""
        return self._typed("strategies", StrategyService)

    @property
    def statistics(self) -> StatisticsService:
        """Return the performance statistics service (Module 019)."""
        return self._typed("statistics", StatisticsService)

    @property
    def robustness(self) -> RobustnessService:
        """Return the robustness service (Module 020)."""
        return self._typed("robustness", RobustnessService)

    @property
    def optimization(self) -> OptimizationService:
        """Return the optimisation service (Module 021)."""
        return self._typed("optimization", OptimizationService)

    @property
    def research(self) -> ResearchService:
        """Return the research orchestration service (Module 023)."""
        return self._typed("research", ResearchService)

    @property
    def knowledge(self) -> KnowledgeService:
        """Return the knowledge service (Module 025)."""
        return self._typed("knowledge", KnowledgeService)

    @property
    def memory(self) -> MemoryService:
        """Return the memory service (Module 026)."""
        return self._typed("memory", MemoryService)

    @property
    def agents(self) -> AgentService:
        """Return the agent service (Module 027)."""
        return self._typed("agents", AgentService)

    @property
    def reporting(self) -> ReportingService:
        """Return the reporting and charting service (Module 028)."""
        return self._typed("reporting", ReportingService)

    @property
    def monitoring(self) -> MonitoringService:
        """Return the monitoring and benchmarking service (Module 029)."""
        return self._typed("monitoring", MonitoringService)

    @property
    def mt5(self) -> MT5Service:
        """Return the MetaTrader 5 service (Module 030)."""
        return self._typed("mt5", MT5Service)

    def __enter__(self) -> Self:
        """Open the session on entry to a ``with`` block.

        Returns:
            This session, opened.

        Raises:
            SDKConnectionError: If it cannot be opened.
        """
        return self.open() if self._application is None else self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Close the session on exit, whether or not the block raised.

        Args:
            exc_type: The exception type, if the body raised.
            exc: The exception, if the body raised.
            traceback: The traceback, if the body raised.
        """
        self.close()

    def __repr__(self) -> str:
        """Return a representation naming the profile and whether it is open."""
        return (
            f"Session(profile={self._platform_config.profile!r}, "
            f"open={self.is_open}, services={len(self._services)})"
        )

    def _build_services(self) -> dict[str, Service]:
        """Construct one instance of each public service.

        Returns:
            The services by public name. Built eagerly because none of them
            holds state beyond what a caller supplies, so there is nothing to
            defer and nothing to cache.
        """
        context = self._config.default_context
        return {
            service.NAME: service(capabilities=self._capabilities, context=context)
            for service in SERVICES
        }

    def _typed[S: Service](self, name: str, expected: type[S]) -> S:
        """Return one service, checked against its expected type.

        Args:
            name: The service's public name.
            expected: The class it must be.

        Returns:
            The service.

        Raises:
            SDKConnectionError: If the session is not open.
            SDKNotFoundError: If no such service exists.
        """
        found = self.service(name)
        if not isinstance(found, expected):  # pragma: no cover - a wiring mistake
            from aqrp.sdk.errors import SDKConfigurationError  # noqa: PLC0415

            message = "a service is registered under a name of a different type"
            raise SDKConfigurationError(
                message,
                code=SDKErrorCode.CONFIGURATION,
                context={"name": name, "expected": expected.__name__},
            )
        return found

    def _ensure_open(self, operation: str) -> None:
        """Refuse an operation on a session that is not open.

        Args:
            operation: What was attempted, for the error message.

        Raises:
            SDKConnectionError: If the session is not open.
        """
        if self._application is None:
            message = "this session is not open"
            raise SDKConnectionError(
                message,
                code=SDKErrorCode.CONNECTION,
                context={"operation": operation, "closed": self._closed},
            )
