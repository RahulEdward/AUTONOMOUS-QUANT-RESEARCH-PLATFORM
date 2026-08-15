"""The repository registry.

Every repository, in one tuple, keyed by the table it owns. Two things need it:
the integrity sweep, which must visit each repository without knowing their
names, and diagnostics, which lists them.

Keeping the registry in its own module rather than in ``__init__`` avoids a
circular import - the package ``__init__`` imports the repositories, and the
repositories would import the package to reach the registry.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from aqrp.core.errors import ValidationError
from aqrp.database.repositories.analysis import (
    MetricRepository,
    MonteCarloResultRepository,
    OptimizationJobRepository,
    ValidationResultRepository,
    WalkForwardResultRepository,
)
from aqrp.database.repositories.definitions import IndicatorRepository, StrategyRepository
from aqrp.database.repositories.execution import (
    OrderRepository,
    SignalRepository,
    TradeRepository,
)
from aqrp.database.repositories.output import ChartRepository, ReportRepository
from aqrp.database.repositories.research import (
    ExperimentRepository,
    FailureHistoryRepository,
    KnowledgeRepository,
    MemoryRepository,
    ResearchSessionRepository,
)

if TYPE_CHECKING:
    from aqrp.database.repository import Repository

__all__ = ["ALL_REPOSITORIES", "repository_for", "repository_names"]

#: Every repository the platform ships, in the order they are reported.
ALL_REPOSITORIES: Final[tuple[type[Repository], ...]] = (
    ResearchSessionRepository,
    ExperimentRepository,
    StrategyRepository,
    IndicatorRepository,
    TradeRepository,
    OrderRepository,
    SignalRepository,
    OptimizationJobRepository,
    ValidationResultRepository,
    MonteCarloResultRepository,
    WalkForwardResultRepository,
    MetricRepository,
    ReportRepository,
    ChartRepository,
    KnowledgeRepository,
    MemoryRepository,
    FailureHistoryRepository,
)

_BY_TABLE: Final[dict[str, type[Repository]]] = {
    repository.table.name: repository for repository in ALL_REPOSITORIES
}


def repository_for(table: str) -> type[Repository]:
    """Return the repository owning a table.

    Args:
        table: The table name.

    Returns:
        The repository class.

    Raises:
        ValidationError: If no repository owns that table.

    Example:
        >>> repository_for("trades").__name__
        'TradeRepository'
    """
    found = _BY_TABLE.get(table)
    if found is None:
        message = "no repository owns this table"
        raise ValidationError(message, context={"table": table, "known": sorted(_BY_TABLE)})
    return found


def repository_names() -> list[str]:
    """Return every repository's class name.

    Returns:
        The names in registry order, for diagnostics output.
    """
    return [repository.__name__ for repository in ALL_REPOSITORIES]
