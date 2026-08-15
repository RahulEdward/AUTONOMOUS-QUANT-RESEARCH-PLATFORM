"""The runtime output tree.

Every artefact a run produces - logs, reports, charts, experiment records,
caches, the embedded database - lives under one root, ``var/``. One root rather
than seven scattered directories, because it makes three operational questions
trivial that are otherwise perpetual irritations: what do I mount as a volume,
what do I back up, and what can I delete.

:class:`Workspace` owns that tree. It is the only component permitted to create
directories, and it verifies writability at start-up rather than discovering it
at the first checkpoint of a twelve-hour sweep.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from aqrp.core.errors import ConfigurationError
from aqrp.core.identifiers import validate_identifier
from aqrp.utils.paths import ensure_directory, resolve_under

if TYPE_CHECKING:
    from pathlib import Path

    from aqrp.config.models import PathsConfig

__all__ = ["Workspace"]


class Workspace:
    """Creates and hands out the platform's runtime directories.

    Example:
        >>> import tempfile
        >>> from pathlib import Path
        >>> from aqrp.config.models import PathsConfig
        >>> with tempfile.TemporaryDirectory() as tmp:
        ...     paths = PathsConfig(root=Path(tmp), var_dir=Path(tmp) / "var")
        ...     workspace = Workspace(paths)
        ...     _ = workspace.prepare()
        ...     workspace.logs.is_dir()
        True
    """

    def __init__(self, paths: PathsConfig) -> None:
        """Initialise the workspace.

        Args:
            paths: The validated paths section. Nothing is created until
                :meth:`prepare` is called, so constructing a workspace has no
                side effects and is safe in a diagnostic that only wants to
                report where things would go.
        """
        self._paths = paths

    @property
    def root(self) -> Path:
        """Return the project root."""
        return self._paths.root

    @property
    def var(self) -> Path:
        """Return the runtime output root."""
        return self._paths.var_dir

    @property
    def logs(self) -> Path:
        """Return the log directory."""
        return self._paths.logs_dir

    @property
    def reports(self) -> Path:
        """Return the generated-report directory."""
        return self._paths.reports_dir

    @property
    def charts(self) -> Path:
        """Return the rendered-chart directory."""
        return self._paths.charts_dir

    @property
    def experiments(self) -> Path:
        """Return the experiment-record directory."""
        return self._paths.experiments_dir

    @property
    def cache(self) -> Path:
        """Return the derived-data cache directory."""
        return self._paths.cache_dir

    @property
    def database(self) -> Path:
        """Return the embedded-database directory."""
        return self._paths.database_dir

    @property
    def datasets(self) -> Path:
        """Return the market-data root.

        Deliberately outside ``var/``: datasets are expensive to reacquire and
        must survive a clean of the output tree.
        """
        return self._paths.datasets_dir

    def prepare(self) -> tuple[Path, ...]:
        """Create every runtime directory and verify it is writable.

        Returns:
            The directories that now exist, in creation order.

        Raises:
            ConfigurationError: If a directory cannot be created or written to.
                Checked eagerly: a research run that fails on its first write
                has already wasted everything it computed before that point.
        """
        created = tuple(
            ensure_directory(directory) for directory in self._paths.runtime_directories
        )
        self._verify_writable(self.var)
        return created

    def run_directory(self, run_id: str) -> Path:
        """Return - and create - the directory owning one run's artefacts.

        Args:
            run_id: The run identifier, validated before use as a path segment.

        Returns:
            The run's directory under the experiment tree.

        Raises:
            ValidationError: If the identifier is malformed or would escape the
                experiment directory.
        """
        validate_identifier(run_id, kind="run id")
        return ensure_directory(resolve_under(self.experiments, run_id))

    def describe(self) -> dict[str, str]:
        """Describe the tree for ``aqrp doctor`` and start-up diagnostics.

        Returns:
            A mapping of directory role to absolute path.
        """
        return {
            "root": str(self.root),
            "var": str(self.var),
            "logs": str(self.logs),
            "reports": str(self.reports),
            "charts": str(self.charts),
            "experiments": str(self.experiments),
            "cache": str(self.cache),
            "database": str(self.database),
            "datasets": str(self.datasets),
        }

    @staticmethod
    def _verify_writable(directory: Path) -> None:
        """Confirm the process can write into a directory.

        Args:
            directory: The directory to test.

        Raises:
            ConfigurationError: If the probe write fails. A probe file is used
                rather than inspecting permission bits, because permission bits
                do not account for read-only mounts, full filesystems or
                container user mapping - the three ways this actually fails.
        """
        probe = directory / ".aqrp-write-probe"
        try:
            probe.write_bytes(b"")
            probe.unlink()
        except OSError as exc:
            message = "runtime directory is not writable"
            raise ConfigurationError(
                message,
                context={"path": str(directory), "reason": str(exc)},
                cause=exc,
            ) from exc
