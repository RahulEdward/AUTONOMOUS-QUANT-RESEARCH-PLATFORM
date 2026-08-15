"""Service registration.

This module is the platform's dependency graph, written out. Every binding a
running instance has is registered here, in one readable sequence, rather than
being discovered by scanning modules or inferred from type hints.

The cost is that adding a service means editing this file. That cost is the
point: it makes the graph reviewable, it makes an accidental dependency
visible in a diff, and it means the answer to "what does this deployment
contain?" is a file you can read rather than a program you have to run.

Registration order is dependency order, which is also lifecycle start-up order.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from aqrp.config.manager import ConfigManager
from aqrp.config.models import PlatformConfig
from aqrp.config.registry import ConfigSectionRegistry
from aqrp.core.clock import Clock, SystemClock
from aqrp.core.container import Container, Lifetime
from aqrp.core.determinism import SeedScope
from aqrp.core.events import EventBus
from aqrp.data.cache import ChunkCache
from aqrp.data.checkpoint import CheckpointStore
from aqrp.data.loader import DataLoader, LoadOptions
from aqrp.database.engine import Database
from aqrp.database.session import UnitOfWork
from aqrp.infrastructure.filesystem import FileBlobStore, JsonDocumentStore, Workspace
from aqrp.observability.logging.adapters import get_logger
from aqrp.observability.metrics import MetricsRegistry
from aqrp.plugins.registry import PluginRegistry
from aqrp.ports.repository import UnitOfWorkFactory
from aqrp.ports.storage import BlobStore, DocumentStore
from aqrp.quality.analysis import QualityAnalyzer
from aqrp.quality.rules.base import RuleSettings

if TYPE_CHECKING:
    from aqrp.config.loader import LoadedConfig

__all__ = ["build_container"]

_LOGGER = get_logger("aqrp.bootstrap")


def build_container(
    loaded: LoadedConfig,
    workspace: Workspace,
    *,
    config_manager: ConfigManager | None = None,
) -> Container:
    """Register every platform service and return the container.

    Args:
        loaded: The validated configuration with its provenance.
        workspace: The prepared runtime output tree.
        config_manager: The manager that owns configuration over time. One is
            created when omitted, so callers that only need a wired container
            need not build one.

    Returns:
        The container, not yet sealed - plugins register into it next, and the
        composition root seals it once they are done.
    """
    container = Container(name="platform")
    config = loaded.config

    # --- configuration -------------------------------------------------------
    # Registered as an instance: it is already built, immutable, and every
    # other binding depends on it.
    container.register_instance(PlatformConfig, config)

    # The manager is what a long-lived service resolves in order to reload, and
    # what a plugin resolves in order to register its own typed config section.
    manager = config_manager if config_manager is not None else ConfigManager.from_config(config)
    container.register_instance(ConfigManager, manager)
    container.register_instance(ConfigSectionRegistry, manager.registry)

    # --- kernel services -----------------------------------------------------
    # The clock is a binding rather than a call to datetime.now() precisely so
    # that a backtest can substitute simulated time for the whole object graph.
    container.register_factory(Clock, lambda _: SystemClock())
    container.register_factory(SeedScope, lambda _: SeedScope(config.research.seed))
    container.register_factory(
        MetricsRegistry,
        lambda _: MetricsRegistry(enabled=config.telemetry.metrics_enabled),
    )
    container.register_factory(
        EventBus,
        lambda _: EventBus(on_error=_report_handler_error),
    )

    # --- filesystem ----------------------------------------------------------
    container.register_instance(Workspace, workspace)

    # --- storage adapters ----------------------------------------------------
    # Bound to the port, not to the implementation: everything above resolves
    # DocumentStore and never learns that JSON files are involved.
    container.register_factory(
        DocumentStore,
        lambda _: JsonDocumentStore(workspace.experiments),
    )
    container.register_factory(
        BlobStore,
        lambda _: FileBlobStore(workspace.cache),
    )

    # --- database ------------------------------------------------------------
    # A singleton: the engine owns a connection pool, and two of them would mean
    # two pools contending for the same file. Registered as a lifecycle
    # component so the pool opens with the application and closes with it.
    #
    # Migrations are *not* run here. Bringing a schema forward is a deliberate
    # act with a report attached, and doing it silently inside container wiring
    # would mean a `--help` invocation could migrate a production database.
    # `aqrp db migrate` and `Application.start` own that decision.
    container.register_factory(
        Database,
        lambda _: Database(config.database, root=workspace.database),
        lifetime=Lifetime.SINGLETON,
    )
    container.register_factory(
        UnitOfWorkFactory,
        lambda resolver: _unit_of_work_factory(resolver.resolve(Database)),
        lifetime=Lifetime.SINGLETON,
    )

    # --- market data ---------------------------------------------------------
    # The cache is a singleton because its whole purpose is to be shared: two
    # caches would each hold half the working set and evict twice as often. It
    # is sized in bytes rather than entries, so `capacity_mib = 0` disables it
    # rather than silently holding one enormous entry.
    container.register_factory(
        ChunkCache,
        lambda _: ChunkCache(max(1, config.data.cache_capacity_mib) * 1024 * 1024),
        lifetime=Lifetime.SINGLETON,
    )
    container.register_factory(
        CheckpointStore,
        lambda _: CheckpointStore(
            workspace.cache / "checkpoints",
            interval_rows=max(1, config.data.checkpoint_every_rows or 1_000_000),
        ),
        lifetime=Lifetime.SINGLETON,
    )
    container.register_factory(
        LoadOptions,
        lambda _: _load_options(config),
        lifetime=Lifetime.SINGLETON,
    )
    # Transient: a loader is cheap, and a caller that wants its own progress
    # reporter or cancellation token must not have to mutate a shared one.
    container.register_factory(
        DataLoader,
        lambda resolver: DataLoader(
            resolver.resolve(LoadOptions),
            cache=resolver.resolve(ChunkCache) if config.data.cache_capacity_mib else None,
            checkpoints=resolver.resolve(CheckpointStore),
        ),
        lifetime=Lifetime.TRANSIENT,
    )

    # --- data quality --------------------------------------------------------
    container.register_factory(RuleSettings, lambda _: _rule_settings(config))
    container.register_factory(
        QualityAnalyzer,
        lambda resolver: QualityAnalyzer(resolver.resolve(RuleSettings)),
        lifetime=Lifetime.TRANSIENT,
    )

    # --- extensibility -------------------------------------------------------
    container.register_instance(PluginRegistry, PluginRegistry())

    # --- named bindings ------------------------------------------------------
    # String keys are used only where several instances of one type coexist.
    # The report store and the cache store are both DocumentStores; the type
    # binding above names the primary one, and this names the other.
    container.register_factory(
        "document_store.reports",
        lambda _: JsonDocumentStore(workspace.reports),
        lifetime=Lifetime.SINGLETON,
    )

    _LOGGER.debug(
        "container wired",
        extra={"bindings": len(container), "profile": loaded.profile.value},
    )
    return container


def _load_options(config: PlatformConfig) -> LoadOptions:
    """Build the deployment's default load options.

    Args:
        config: The validated configuration.

    Returns:
        The options every load starts from. Any of them can be overridden per
        load; these exist so a deployment states its house policy once rather
        than at four hundred call sites.
    """
    return LoadOptions(
        rows_per_chunk=config.data.rows_per_chunk,
        max_rejection_rate=config.data.max_rejection_rate,
        require_confident_spec=config.data.require_confident_spec,
        parallel_workers=config.data.parallel_workers,
        use_cache=config.data.cache_capacity_mib > 0,
        resume=config.data.checkpoint_every_rows > 0,
        checkpoint_every_rows=config.data.checkpoint_every_rows,
    )


def _rule_settings(config: PlatformConfig) -> RuleSettings:
    """Build the deployment's quality thresholds.

    Args:
        config: The validated configuration.

    Returns:
        The thresholds. Every one is a judgement rather than a fact, which is
        why they are configuration at all: a four-sigma return is extraordinary
        in an equity index and ordinary in a crypto pair.
    """
    quality = config.quality
    return RuleSettings(
        spike_sigma=quality.spike_sigma,
        range_sigma=quality.range_sigma,
        volume_sigma=quality.volume_sigma,
        spread_sigma=quality.spread_sigma,
        bad_tick_reversion=quality.bad_tick_reversion,
        constant_price_run=quality.constant_price_run,
        zero_volume_run=quality.zero_volume_run,
        min_bars_for_statistics=quality.min_bars_for_statistics,
    )


def _unit_of_work_factory(database: Database) -> UnitOfWorkFactory:
    """Return a factory producing units of work against one engine.

    Args:
        database: The engine.

    Returns:
        A callable satisfying :class:`~aqrp.ports.repository.UnitOfWorkFactory`.
        A factory rather than a :class:`UnitOfWork` instance, because a unit of
        work is single-use by design: registering one in the container would
        hand every caller the same already-committed transaction.
    """

    def factory(*, readonly: bool = False) -> UnitOfWork:
        return UnitOfWork(database, readonly=readonly)

    return factory  # type: ignore[return-value]


def _report_handler_error(event: object, error: Exception) -> None:
    """Report an exception raised by an event handler.

    The kernel's event bus cannot log - logging sits above it - so the
    composition root supplies this callback. A failing handler is reported and
    the remaining handlers still run: one broken subscriber must not stop an
    optimiser from finishing.

    Args:
        event: The event being delivered.
        error: The exception the handler raised.
    """
    _LOGGER.error(
        "event handler failed",
        extra={"event": type(event).__name__, "reason": str(error)},
        exc_info=error,
    )
