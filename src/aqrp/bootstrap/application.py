"""The application object and its construction.

:func:`create_application` is the platform's single start-up path. It runs the
same sequence every time, in the same order, and that order is not arbitrary:

1. **Resolve configuration.** Nothing else can be decided until this is known,
   and it must fail before anything has been created.
2. **Prepare the workspace.** Directories exist and are writable *before* a
   long run begins rather than at its first checkpoint.
3. **Configure logging.** From here on every failure is reported through the
   configured sinks instead of to a bare stderr.
4. **Wire the container.** The dependency graph is built from configuration.
5. **Load plugins.** Extension code registers into the container.
6. **Seal.** No further registration is possible; the graph is now a property
   of the deployment rather than of import order.

Every step after the first logs what it did, so the head of any run's log is a
complete statement of how that run was set up.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Self

from aqrp.__about__ import __version__, version_info
from aqrp.bootstrap.wiring import build_container
from aqrp.config.environment import detect_environment
from aqrp.config.loader import ConfigLoader, LoadedConfig
from aqrp.config.manager import ConfigManager
from aqrp.core.determinism import SeedScope
from aqrp.core.identifiers import RunId, new_run_id
from aqrp.core.lifecycle import HealthReport, LifecycleManager
from aqrp.database.engine import Database
from aqrp.infrastructure.filesystem import Workspace
from aqrp.observability.logging.adapters import get_audit_logger, get_logger
from aqrp.observability.logging.context import set_context
from aqrp.observability.logging.setup import LoggingRuntime, configure_logging, shutdown_logging
from aqrp.observability.metrics import MetricsRegistry
from aqrp.plugins.loader import PluginLoader
from aqrp.plugins.registry import PluginRegistry

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path
    from types import TracebackType

    from aqrp.config.models import PlatformConfig
    from aqrp.config.profiles import Profile
    from aqrp.config.validator import ValidationReport
    from aqrp.core.container import Container
    from aqrp.plugins.spec import PluginMetadata

__all__ = ["Application", "create_application"]

_LOGGER = get_logger("aqrp.bootstrap")


@dataclass(frozen=True, slots=True)
class Application:
    """A wired, ready-to-run platform instance.

    Obtained from :func:`create_application`; never constructed directly, since
    a partially wired application is worse than none.

    Attributes:
        run_id: Identifier for this process's activity, bound into every log
            record and recorded with every artefact.
        loaded: The configuration together with its provenance.
        container: The sealed dependency-injection container.
        workspace: The prepared runtime output tree.
        lifecycle: Manager owning ordered start-up and shutdown.
        plugins: Registry of the plugins that were loaded.
        logging_runtime: Handle on the configured logging topology, or ``None``
            when the caller configured logging itself.

    Example:
        >>> with create_application(profile="testing") as app:
        ...     app.config.profile.value
        'testing'
    """

    run_id: RunId
    loaded: LoadedConfig
    container: Container
    workspace: Workspace
    lifecycle: LifecycleManager
    plugins: PluginRegistry
    logging_runtime: LoggingRuntime | None
    config_manager: ConfigManager | None = None
    config_report: ValidationReport | None = None

    @property
    def config(self) -> PlatformConfig:
        """Return the validated configuration."""
        return self.loaded.config

    @property
    def profile(self) -> Profile:
        """Return the profile this instance is running as."""
        return self.loaded.profile

    @property
    def seeds(self) -> SeedScope:
        """Return the run's seed scope.

        Every stochastic component derives its generator from this, and the
        root seed is recorded in each experiment record.
        """
        return self.container.resolve(SeedScope)

    @property
    def metrics(self) -> MetricsRegistry:
        """Return the instance's metrics registry."""
        return self.container.resolve(MetricsRegistry)

    def start(self) -> None:
        """Start every registered lifecycle component.

        Raises:
            LifecycleError: If a component fails to start. Components already
                started are stopped first, so a failed start-up never leaves
                the process holding half its resources.
        """
        self.lifecycle.start()
        _LOGGER.info("platform started", extra={"components": len(self.lifecycle)})

    def stop(self) -> None:
        """Stop every started component and flush logging.

        Raises:
            LifecycleError: If one or more components fail to stop. Every
                component is given its turn before the error is raised.
        """
        try:
            self.lifecycle.stop()
        finally:
            _LOGGER.info("platform stopped", extra={"run_id": self.run_id})
            if self.logging_runtime is not None:
                shutdown_logging()

    def health(self) -> list[HealthReport]:
        """Probe every component.

        Returns:
            One report per registered component, in registration order.
        """
        return self.lifecycle.health()

    def manifest(self) -> dict[str, Any]:
        """Return the run manifest.

        This is the block written next to every artefact a run produces. It is
        what makes a result reproducible: version, configuration fingerprint,
        seed, plugin set and interpreter, all captured at start-up rather than
        reconstructed afterwards.

        Returns:
            A JSON-ready mapping describing the running instance.
        """
        return {
            "run_id": self.run_id,
            "platform": version_info(),
            "python": sys.version.split()[0],
            "profile": self.profile.value,
            "configuration": self.loaded.provenance(),
            "seed": self.config.research.seed,
            "plugins": self.plugins.manifest(),
            "workspace": self.workspace.describe(),
            # "which machine produced this?" is a question every performance
            # comparison eventually asks, so it is recorded rather than
            # reconstructed.
            "environment": (
                self.config_manager.environment.describe() if self.config_manager else {}
            ),
        }

    def __enter__(self) -> Self:
        """Start the platform on entry to a ``with`` block."""
        self.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Stop the platform on exit, whether or not the block raised."""
        self.stop()


def create_application(
    *,
    profile: str | Profile | None = None,
    overrides: Mapping[str, Any] | None = None,
    root: Path | str | None = None,
    setup_logging: bool = True,
    colour: bool = True,
) -> Application:
    """Build a fully wired platform instance.

    Args:
        profile: Profile to run as; defaults to ``AQRP_PROFILE``, then
            ``development``.
        overrides: Highest-precedence configuration values, keyed by dotted
            path - what ``--set`` on the command line produces.
        root: Project root; defaults to auto-detection.
        setup_logging: Configure the logging topology. Set to ``False`` when
            embedding the platform in a host application that owns logging.
        colour: Permit ANSI colour on the console sink.

    Returns:
        The wired application, not yet started.

    Raises:
        ConfigurationError: If configuration cannot be resolved or validated,
            or if the runtime directories are not writable.
        PluginError: If a plugin fails to load and ``plugins.fail_fast`` is on.
    """
    environment = detect_environment()
    config_manager = ConfigManager(
        ConfigLoader(root=root, profile=profile, overrides=overrides),
        environment=environment,
    )
    loaded = config_manager.current()
    config = loaded.config

    workspace = Workspace(config.paths)
    workspace.prepare()

    logging_runtime: LoggingRuntime | None = None
    if setup_logging:
        logging_runtime = configure_logging(config.logging, log_dir=workspace.logs, colour=colour)

    run_id = new_run_id()
    # Bound process-wide rather than per-call: every record this process emits
    # from here on identifies the run it belongs to.
    set_context(run_id=run_id, profile=loaded.profile.value, instance=config.app.instance)

    _LOGGER.info(
        "configuration resolved",
        extra={
            "profile": loaded.profile.value,
            "fingerprint": loaded.fingerprint,
            "layers": list(loaded.layers),
        },
    )

    # Semantic validation runs after logging is configured, so its findings are
    # recorded rather than printed to a bare stderr - and before anything is
    # wired, so a bad configuration cannot half-build a platform. Production is
    # strict: "probably not what was meant" is not good enough there.
    config_report = config_manager.validate(strict=loaded.profile.is_production)
    for issue in config_report.warnings:
        _LOGGER.warning(
            "configuration warning",
            extra={"setting": issue.setting, "detail": issue.message, "remedy": issue.remedy},
        )
    _LOGGER.info("configuration validated", extra={"summary": config_report.summary()})

    container = build_container(loaded, workspace, config_manager=config_manager)
    plugin_registry = container.resolve(PluginRegistry)
    loaded_plugins: tuple[PluginMetadata, ...] = PluginLoader(
        config.plugins, plugin_registry
    ).load_all(container, config)

    container.seal()

    lifecycle = LifecycleManager()
    # The database is the first component registered and therefore the first
    # started and the last stopped. Everything that persists anything depends
    # on its pool being open, and on it staying open until they have finished
    # writing.
    lifecycle.register(container.resolve(Database))

    get_audit_logger().info(
        "platform initialised",
        extra={
            "run_id": run_id,
            "version": __version__,
            "profile": loaded.profile.value,
            "config_fingerprint": loaded.fingerprint,
            "plugins": [item.name for item in loaded_plugins],
        },
    )

    return Application(
        run_id=run_id,
        loaded=loaded,
        container=container,
        workspace=workspace,
        lifecycle=lifecycle,
        plugins=plugin_registry,
        logging_runtime=logging_runtime,
        config_manager=config_manager,
        config_report=config_report,
    )
