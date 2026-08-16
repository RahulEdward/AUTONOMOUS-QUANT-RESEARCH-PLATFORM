"""Layer 7 - infrastructure.

Adapters that implement the contracts declared in :mod:`aqrp.ports`. This is
where the platform is allowed to know about filesystems, databases, vendor SDKs
and terminals - and it is the *only* place.

The rule that makes the architecture work: **infrastructure may not import the
application layer**. Dependencies point inward. An adapter knows about the port
it implements and the domain types that cross it; it never knows which use case
is calling. Enforced by ``architecture.yaml``.

Module 001 ships the filesystem adapters, which are the platform's
zero-dependency baseline and the reference implementation of each port
contract. Later modules add adapters here without touching anything above:

* Module 002 - market-data vendors, columnar storage, database-backed stores.
* Module 029 - telemetry exporters.
* Module 031 - MetaTrader 5 terminal integration.

Subpackages:
    filesystem: Directory-backed document store, blob store and workspace.
"""

from __future__ import annotations

from aqrp.infrastructure.filesystem import FileBlobStore, JsonDocumentStore, Workspace

__all__ = ["FileBlobStore", "JsonDocumentStore", "Workspace"]
