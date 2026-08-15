"""Concrete repositories, one per table.

Each subclass of :class:`~aqrp.database.repository.Repository` declares the
table it owns and the column carrying its domain identifier, then adds the few
queries that are specific to it. Everything generic - CRUD, bulk writes,
streaming, pagination, search, duplicate detection - is inherited.

The specific queries are the point of these classes. ``TradeRepository.for_run``
is not sugar over ``select(Query.by("run_id", ...))``: it is the place where the
platform records that trades are read in entry-time order, backed by the
composite index that makes that cheap. A caller writing the query by hand would
get the order right by luck and the index by accident.

Seventeen repositories, grouped by what they record:

Research process
    :class:`ResearchSessionRepository`, :class:`ExperimentRepository`,
    :class:`MemoryRepository`, :class:`KnowledgeRepository`,
    :class:`FailureHistoryRepository`
Definitions
    :class:`StrategyRepository`, :class:`IndicatorRepository`
Execution records
    :class:`TradeRepository`, :class:`OrderRepository`,
    :class:`SignalRepository`
Analysis
    :class:`OptimizationJobRepository`, :class:`ValidationResultRepository`,
    :class:`MonteCarloResultRepository`, :class:`WalkForwardResultRepository`,
    :class:`MetricRepository`
Output
    :class:`ReportRepository`, :class:`ChartRepository`
"""

from __future__ import annotations

from aqrp.database.repositories.analysis import (
    MetricRepository,
    MonteCarloResultRepository,
    OptimizationJobRepository,
    ValidationResultRepository,
    WalkForwardResultRepository,
)
from aqrp.database.repositories.definitions import (
    IndicatorRepository,
    StrategyRepository,
)
from aqrp.database.repositories.execution import (
    OrderRepository,
    SignalRepository,
    TradeRepository,
)
from aqrp.database.repositories.output import ChartRepository, ReportRepository
from aqrp.database.repositories.registry import ALL_REPOSITORIES, repository_for
from aqrp.database.repositories.research import (
    ExperimentRepository,
    FailureHistoryRepository,
    KnowledgeRepository,
    MemoryRepository,
    ResearchSessionRepository,
)

__all__ = [
    "ALL_REPOSITORIES",
    "ChartRepository",
    "ExperimentRepository",
    "FailureHistoryRepository",
    "IndicatorRepository",
    "KnowledgeRepository",
    "MemoryRepository",
    "MetricRepository",
    "MonteCarloResultRepository",
    "OptimizationJobRepository",
    "OrderRepository",
    "ReportRepository",
    "ResearchSessionRepository",
    "SignalRepository",
    "StrategyRepository",
    "TradeRepository",
    "ValidationResultRepository",
    "WalkForwardResultRepository",
    "repository_for",
]
