"""Layer 5 - ports.

This layer is the inversion point of the architecture, and the reason the rest
of it holds together.

Everything above depends on the protocols declared here. Everything that talks
to the outside world - files, databases, vendor APIs, terminals - implements
them from :mod:`aqrp.infrastructure`. Dependencies therefore point *inward*:
the research code does not know that a filesystem exists, and the filesystem
adapter does not know that an optimiser exists.

Three consequences make this worth the indirection:

* **Testability.** A study is tested against an in-memory repository holding
  twelve bars. No fixtures, no database, no network, no flakiness.
* **Substitutability.** Moving from CSV files to a columnar store is a new
  adapter, not a change to any research code.
* **Explicit contracts.** Guarantees that would otherwise live in tribal
  knowledge - half-open ranges, no look-ahead, idempotent deletes - are written
  down in the protocol that every implementation must satisfy.

Ports are :class:`~typing.Protocol` classes, so implementations need not import
this package at all. Structural typing keeps the dependency arrow pointing the
way the diagram says it does.
"""

from __future__ import annotations

from aqrp.ports.experiments import ExperimentRecord, ExperimentStore, RunStatus
from aqrp.ports.market_data import BarRepository, InstrumentRepository
from aqrp.ports.storage import BlobStore, DocumentStore

__all__ = [
    "BarRepository",
    "BlobStore",
    "DocumentStore",
    "ExperimentRecord",
    "ExperimentStore",
    "InstrumentRepository",
    "RunStatus",
]
