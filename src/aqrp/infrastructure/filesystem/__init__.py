"""Filesystem adapters.

Concrete implementations of the storage ports, backed by a directory tree, plus
the workspace that owns the runtime output layout.

These adapters are the platform's zero-dependency baseline: they need no
service, they work in a fresh clone and in a container with a mounted volume,
and they make the stored archive inspectable with ordinary tools. Later modules
add database- and object-store-backed adapters implementing the same ports;
they do not replace these, because the filesystem implementations remain the
reference against which the port contract is tested.
"""

from __future__ import annotations

from aqrp.infrastructure.filesystem.document_store import FileBlobStore, JsonDocumentStore
from aqrp.infrastructure.filesystem.workspace import Workspace

__all__ = ["FileBlobStore", "JsonDocumentStore", "Workspace"]
