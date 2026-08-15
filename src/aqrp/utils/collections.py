"""Mapping and sequence helpers.

The configuration system merges layered mappings, the CLI applies dotted-path
overrides, and several subsystems need to walk or flatten nested trees. Those
operations are subtle enough - especially deep merging, where the choice of how
to treat lists changes behaviour materially - that they are defined once here
with documented semantics rather than reimplemented per caller.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from aqrp.core.errors import ValidationError

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence

__all__ = [
    "chunked",
    "deep_merge",
    "flatten_mapping",
    "get_path",
    "set_path",
    "unflatten_mapping",
    "unique",
]


def deep_merge(base: Mapping[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    """Recursively merge ``override`` onto ``base``.

    Semantics, chosen for configuration layering:

    * nested mappings merge recursively, so a profile can set
      ``logging.level`` without restating the rest of the logging block;
    * every other type - including lists - is **replaced**, not concatenated.
      Concatenation looks convenient until a profile needs to *remove* a
      handler and discovers it cannot; replacement makes the effective value of
      any key readable from the last layer that sets it.

    Args:
        base: The lower-priority mapping.
        override: The higher-priority mapping.

    Returns:
        A new dict. Neither input is modified, so a merged configuration can
        never alias the defaults it was built from.

    Example:
        >>> deep_merge({"a": {"x": 1, "y": 2}}, {"a": {"y": 9}})
        {'a': {'x': 1, 'y': 9}}
    """
    merged: dict[str, Any] = dict(base)
    for key, value in override.items():
        current = merged.get(key)
        if isinstance(current, dict) and isinstance(value, dict):
            merged[key] = deep_merge(current, value)
        else:
            merged[key] = value
    return merged


def flatten_mapping(
    mapping: Mapping[str, Any],
    *,
    separator: str = ".",
    prefix: str = "",
) -> dict[str, Any]:
    """Flatten a nested mapping into dotted paths.

    Args:
        mapping: The tree to flatten.
        separator: Path separator.
        prefix: Path prefix applied to every key, used by the recursion.

    Returns:
        A flat mapping from dotted path to leaf value. Empty sub-mappings are
        preserved as empty-dict leaves so that flatten/unflatten round-trips.

    Example:
        >>> flatten_mapping({"logging": {"level": "INFO", "json": True}})
        {'logging.level': 'INFO', 'logging.json': True}
    """
    flat: dict[str, Any] = {}
    for key, value in mapping.items():
        path = f"{prefix}{separator}{key}" if prefix else key
        if isinstance(value, dict) and value:
            flat |= flatten_mapping(value, separator=separator, prefix=path)
        else:
            flat[path] = value
    return flat


def unflatten_mapping(flat: Mapping[str, Any], *, separator: str = ".") -> dict[str, Any]:
    """Expand dotted paths back into a nested mapping.

    Args:
        flat: Mapping from dotted path to value.
        separator: Path separator.

    Returns:
        The nested mapping.

    Raises:
        ValidationError: If two paths conflict - one claiming a key is a leaf
            and another claiming it is a branch. Resolving that silently would
            make the winner depend on dict ordering.

    Example:
        >>> unflatten_mapping({"logging.level": "INFO"})
        {'logging': {'level': 'INFO'}}
    """
    nested: dict[str, Any] = {}
    for path, value in flat.items():
        parts = path.split(separator)
        cursor = nested
        for part in parts[:-1]:
            existing = cursor.get(part)
            if existing is None:
                existing = {}
                cursor[part] = existing
            elif not isinstance(existing, dict):
                message = "conflicting paths: key is both a leaf and a branch"
                raise ValidationError(message, context={"path": path, "conflict_at": part})
            cursor = existing
        leaf = parts[-1]
        if isinstance(cursor.get(leaf), dict) and cursor[leaf]:
            message = "conflicting paths: key is both a leaf and a branch"
            raise ValidationError(message, context={"path": path, "conflict_at": leaf})
        cursor[leaf] = value
    return nested


def get_path(
    mapping: Mapping[str, Any], path: str, default: Any = None, *, separator: str = "."
) -> Any:
    """Read a value from a nested mapping by dotted path.

    Args:
        mapping: The tree to read from.
        path: Dotted path, for example ``logging.handlers.console.level``.
        default: Returned when any segment is missing.
        separator: Path separator.

    Returns:
        The value at ``path``, or ``default``.
    """
    cursor: Any = mapping
    for part in path.split(separator):
        if not isinstance(cursor, dict) or part not in cursor:
            return default
        cursor = cursor[part]
    return cursor


def set_path(mapping: dict[str, Any], path: str, value: Any, *, separator: str = ".") -> None:
    """Write a value into a nested mapping by dotted path, creating branches.

    This backs ``--set key.subkey=value`` on the command line.

    Args:
        mapping: The tree to modify, in place.
        path: Dotted path to write.
        value: Value to store.
        separator: Path separator.

    Raises:
        ValidationError: If an intermediate segment exists and is not a mapping.
    """
    parts = path.split(separator)
    cursor = mapping
    for part in parts[:-1]:
        branch = cursor.setdefault(part, {})
        if not isinstance(branch, dict):
            message = "cannot descend through a non-mapping value"
            raise ValidationError(
                message,
                context={"path": path, "conflict_at": part, "found": type(branch).__name__},
            )
        cursor = branch
    cursor[parts[-1]] = value


def chunked[T](items: Sequence[T], size: int) -> Iterator[Sequence[T]]:
    """Split a sequence into consecutive chunks.

    Used to batch work for parallel execution and to page long report tables.

    Args:
        items: The sequence to split.
        size: Maximum chunk length; the final chunk may be shorter.

    Yields:
        Slices of ``items`` in order.

    Raises:
        ValidationError: If ``size`` is not positive.

    Example:
        >>> [list(c) for c in chunked([1, 2, 3, 4, 5], 2)]
        [[1, 2], [3, 4], [5]]
    """
    if size <= 0:
        message = "chunk size must be positive"
        raise ValidationError(message, context={"size": size})
    for start in range(0, len(items), size):
        yield items[start : start + size]


def unique[T](items: Iterable[T]) -> list[T]:
    """Remove duplicates while preserving first-seen order.

    Order preservation is what makes this usable for building deterministic
    reports and stable configuration lists; ``set()`` would not be reproducible
    across processes with hash randomisation enabled.

    Args:
        items: The values to deduplicate. Unhashable values are compared by
            equality, which is quadratic but correct - the inputs here are
            configuration-sized, never data-sized.

    Returns:
        A list of distinct values in first-seen order.

    Example:
        >>> unique([3, 1, 3, 2, 1])
        [3, 1, 2]
    """
    seen_hashable: set[Any] = set()
    seen_unhashable: list[T] = []
    result: list[T] = []
    for item in items:
        try:
            if item in seen_hashable:
                continue
            seen_hashable.add(item)
        except TypeError:
            if item in seen_unhashable:
                continue
            seen_unhashable.append(item)
        result.append(item)
    return result
