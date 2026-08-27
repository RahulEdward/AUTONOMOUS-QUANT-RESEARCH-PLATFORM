"""The sixteen public services, and the one rule they all obey.

Every service in this package does the same four things: check a capability,
derive a request identity, **call into Modules 001-030**, and wrap the answer in
a :class:`~aqrp.sdk.results.Response` carrying provenance. The third step is the
product; the rest is the envelope.

They are grouped by what they front rather than one class per file:

* :mod:`~aqrp.sdk.services.data` — datasets and validation (Modules 017, 018)
* :mod:`~aqrp.sdk.services.evaluation` — backtest, costs, portfolio, strategies
  (Modules 013-016)
* :mod:`~aqrp.sdk.services.analysis` — statistics, robustness, optimisation
  (Modules 019-021)
* :mod:`~aqrp.sdk.services.research` — orchestration, knowledge, memory, agents
  (Modules 023, 025-027)
* :mod:`~aqrp.sdk.services.observability` — reporting, charting, monitoring,
  benchmarking (Modules 028, 029)
* :mod:`~aqrp.sdk.services.mt5` — broker connectivity (Module 030)

The grouping matches the platform's own layering, so an integrator reading one
file sees one layer of AQRP rather than one class.

Layer: **interfaces**.
"""

from __future__ import annotations

from aqrp.sdk.services.analysis import (
    OptimizationService,
    RobustnessService,
    StatisticsService,
)
from aqrp.sdk.services.base import Service
from aqrp.sdk.services.data import DatasetService, ValidationService
from aqrp.sdk.services.evaluation import (
    BacktestService,
    ExecutionService,
    PortfolioService,
    StrategyService,
)
from aqrp.sdk.services.mt5 import MT5Service
from aqrp.sdk.services.observability import MonitoringService, ReportingService
from aqrp.sdk.services.research import (
    AgentService,
    KnowledgeService,
    MemoryService,
    ResearchService,
)

__all__ = [
    "AgentService",
    "BacktestService",
    "DatasetService",
    "ExecutionService",
    "KnowledgeService",
    "MT5Service",
    "MemoryService",
    "MonitoringService",
    "OptimizationService",
    "PortfolioService",
    "ReportingService",
    "ResearchService",
    "RobustnessService",
    "Service",
    "StatisticsService",
    "StrategyService",
    "ValidationService",
]

#: Every public service, in the order this package documents them. Read by
#: :class:`~aqrp.sdk.client.AQRPClient` for service discovery and by
#: :mod:`aqrp.sdk.guard` when it verifies that each declares a real delegation
#: target - so adding a service without declaring what it fronts fails a check
#: rather than passing unnoticed.
SERVICES: tuple[type[Service], ...] = (
    DatasetService,
    ValidationService,
    BacktestService,
    ExecutionService,
    PortfolioService,
    StrategyService,
    StatisticsService,
    RobustnessService,
    OptimizationService,
    ResearchService,
    KnowledgeService,
    MemoryService,
    AgentService,
    ReportingService,
    MonitoringService,
    MT5Service,
)
