"""Persistence boundaries.

The contracts an application service depends on so that it never imports the
database layer. A service that took a concrete
:class:`~aqrp.database.repository.Repository` would drag SQL, a connection pool
and a driver into every test of business logic; one that takes a
:class:`ReadRepository` can be tested against a dictionary.

These are :class:`~typing.Protocol` classes, so the database layer satisfies
them by having the right methods. It does not import this module and does not
inherit from anything here - which is what lets a plugin supply an alternative
implementation without the platform's type hierarchy reaching into it.

Deliberately narrower than the concrete repository. A port is a statement about
what *callers* need, not a mirror of what the implementation offers: bulk
upsert, duplicate detection and integrity verification are operational
concerns, and putting them here would oblige every in-memory double to
implement them.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol, TypeVar, runtime_checkable

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence

__all__ = [
    "ReadRepository",
    "TransactionScope",
    "UnitOfWorkFactory",
    "WriteRepository",
]

_R = TypeVar("_R")


@runtime_checkable
class ReadRepository(Protocol):
    """Read access to a collection of records."""

    def find(self, identifier: str) -> Mapping[str, Any] | None:
        """Return one record, or ``None`` when absent.

        Args:
            identifier: The record's domain identifier.

        Returns:
            The record, or ``None``.
        """
        ...

    def get(self, identifier: str) -> Mapping[str, Any]:
        """Return one record.

        Args:
            identifier: The record's domain identifier.

        Returns:
            The record.

        Raises:
            NotFoundError: If no such record exists.
        """
        ...

    def exists(self, identifier: str) -> bool:
        """Return whether a record exists.

        Args:
            identifier: The record's domain identifier.

        Returns:
            ``True`` when present.
        """
        ...

    def count(self, query: Any = None) -> int:
        """Return how many records match.

        Args:
            query: An implementation-specific specification, or ``None`` for
                every record.

        Returns:
            The count.
        """
        ...

    def select(self, query: Any = None) -> list[Mapping[str, Any]]:
        """Return every matching record.

        Args:
            query: An implementation-specific specification.

        Returns:
            The matching records.
        """
        ...

    def stream(self, query: Any = None) -> Iterator[Mapping[str, Any]]:
        """Yield matching records without materialising the result.

        Args:
            query: An implementation-specific specification.

        Yields:
            Records, one at a time. Part of the port rather than an
            implementation detail because a service reading a run's trades must
            be able to say "do not load ten million rows into memory", and it
            can only say that if the contract allows it.
        """
        ...


@runtime_checkable
class WriteRepository(Protocol):
    """Write access to a collection of records."""

    def add(self, record: Mapping[str, Any]) -> Mapping[str, Any]:
        """Insert one record.

        Args:
            record: The record.

        Returns:
            The record as stored.

        Raises:
            DataIntegrityError: If a constraint is violated.
        """
        ...

    def add_all(self, records: Iterable[Mapping[str, Any]]) -> int:
        """Insert many records.

        Args:
            records: The records.

        Returns:
            Rows inserted.
        """
        ...

    def update(self, identifier: str, changes: Mapping[str, Any]) -> Mapping[str, Any]:
        """Apply partial changes to one record.

        Args:
            identifier: Which record.
            changes: Columns to set.

        Returns:
            The record as it now stands.

        Raises:
            NotFoundError: If no such record exists.
        """
        ...

    def remove(self, identifier: str) -> bool:
        """Delete one record.

        Args:
            identifier: Which record.

        Returns:
            ``True`` when a record was deleted.
        """
        ...


@runtime_checkable
class TransactionScope(Protocol):
    """An atomic scope, with the repositories participating in it."""

    def repository(self, repository_type: type[_R]) -> _R:
        """Return a repository bound to this scope.

        Args:
            repository_type: The repository class.

        Returns:
            The instance, sharing this scope's transaction.
        """
        ...

    def commit(self) -> None:
        """Commit the scope.

        Raises:
            TransactionError: If the scope cannot be committed.
        """
        ...

    def rollback(self) -> None:
        """Roll the scope back. Idempotent."""
        ...

    def __enter__(self) -> TransactionScope:
        """Open the scope.

        Returns:
            This scope.
        """
        ...

    def __exit__(self, *exc: object) -> None:
        """Commit on a clean exit, roll back otherwise."""
        ...


@runtime_checkable
class UnitOfWorkFactory(Protocol):
    """Creates transaction scopes.

    Injected into an application service so the service decides *where* the
    atomic boundary falls without knowing what is behind it. This is the piece
    that makes "an experiment and its trades are written together or not at
    all" a statement the service can make.
    """

    def __call__(self, *, readonly: bool = False) -> TransactionScope:
        """Return a new transaction scope.

        Args:
            readonly: Whether the scope refuses to commit.

        Returns:
            The scope, not yet entered.
        """
        ...


@runtime_checkable
class HealthCheck(Protocol):
    """Something whose availability can be probed.

    Implemented by the database engine and, later, by market-data adapters and
    telemetry sinks - so that one diagnostic command can report on all of them
    without knowing what any of them are.
    """

    def health_check(self) -> Any:
        """Probe the resource.

        Returns:
            A report object exposing ``healthy`` and ``as_dict``. Must not
            raise: a health check that throws cannot be used by the thing whose
            job is to notice that the resource is down.
        """
        ...


def is_read_repository(candidate: object) -> bool:
    """Return whether an object satisfies :class:`ReadRepository`.

    Args:
        candidate: The object to check.

    Returns:
        ``True`` when it has the required methods.

    Structural rather than nominal, so a test double satisfies it without
    importing anything.
    """
    return isinstance(candidate, ReadRepository)


def required_methods(protocol: type) -> Sequence[str]:
    """Return the method names a protocol requires.

    Args:
        protocol: The protocol class.

    Returns:
        The names, sorted. Used by the architecture tests to assert that the
        concrete repository still satisfies each port - a port that has
        silently drifted from its implementation is worse than none.
    """
    return sorted(
        name for name in getattr(protocol, "__protocol_attrs__", ()) if not name.startswith("_")
    )
