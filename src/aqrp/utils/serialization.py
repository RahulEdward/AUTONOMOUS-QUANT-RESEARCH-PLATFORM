"""JSON and YAML serialisation with platform-wide conventions.

Every layer of the platform eventually writes something to disk: configuration
snapshots, experiment records, report data, cached feature frames. Letting each
one decide how to encode a ``datetime`` or a ``Decimal`` guarantees that two
subsystems will disagree, and that the disagreement will surface months later
as an unreadable archive.

Conventions fixed here:

* ``datetime`` and ``date`` serialise as ISO-8601 with an explicit offset;
* ``Decimal`` serialises as a string, never as a float, because a float round
  trip loses exactly the precision a Decimal was chosen to keep;
* ``Enum`` serialises as its value, ``Path`` as a POSIX string, ``set`` as a
  sorted list (sorted so output is reproducible), dataclasses as objects;
* YAML is always read with the safe loader, never ``yaml.load``.
"""

from __future__ import annotations

import dataclasses
import decimal
import enum
import json
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

from aqrp.core.errors import SerializationError
from aqrp.utils.paths import atomic_write_text

if TYPE_CHECKING:
    from aqrp.core.types import PathLike

__all__ = [
    "PlatformJSONEncoder",
    "dump_json",
    "dump_yaml",
    "load_json",
    "load_yaml",
    "read_json",
    "read_yaml",
    "write_json",
    "write_yaml",
]


class PlatformJSONEncoder(json.JSONEncoder):
    """JSON encoder implementing the platform's type conventions.

    Unknown types raise rather than falling back to ``repr``: a silent ``repr``
    produces output that looks fine and cannot be read back, which is the worst
    possible failure mode for an archive that will be read in a year.
    """

    def default(self, o: Any) -> Any:  # noqa: PLR0911 - a type dispatch table reads best flat
        """Encode a value the base encoder cannot handle.

        Args:
            o: The value to encode.

        Returns:
            A JSON-representable stand-in.

        Raises:
            SerializationError: If the type has no defined representation.
        """
        if isinstance(o, datetime | date):
            return o.isoformat()
        if isinstance(o, decimal.Decimal):
            return str(o)
        if isinstance(o, enum.Enum):
            return o.value
        if isinstance(o, Path):
            return o.as_posix()
        if isinstance(o, uuid.UUID):
            return str(o)
        if isinstance(o, set | frozenset):
            return sorted(o, key=repr)
        if isinstance(o, bytes):
            return o.decode("utf-8", errors="replace")
        if dataclasses.is_dataclass(o) and not isinstance(o, type):
            return dataclasses.asdict(o)
        message = "no JSON representation defined for type"
        raise SerializationError(message, context={"type": type(o).__name__})


def dump_json(value: Any, *, indent: int | None = 2, sort_keys: bool = True) -> str:
    """Serialise a value to JSON text.

    Args:
        value: The value to serialise.
        indent: Indentation width; ``None`` produces compact output for wire
            payloads and log records.
        sort_keys: Sort object keys. Default ``True`` so that committed
            snapshots and archived records diff cleanly.

    Returns:
        The JSON text.

    Raises:
        SerializationError: If the value contains an unsupported type.
    """
    try:
        return json.dumps(
            value,
            cls=PlatformJSONEncoder,
            indent=indent,
            sort_keys=sort_keys,
            ensure_ascii=False,
        )
    except (TypeError, ValueError) as exc:
        # SerializationError raised by PlatformJSONEncoder.default is a
        # PlatformError, not a TypeError, so it propagates untouched and keeps
        # the precise "no representation for type X" context.
        message = "value could not be serialised to JSON"
        raise SerializationError(message, context={"reason": str(exc)}, cause=exc) from exc


def load_json(text: str) -> Any:
    """Parse JSON text.

    Args:
        text: The JSON document.

    Returns:
        The parsed value.

    Raises:
        SerializationError: If the document is malformed, with the line and
            column of the failure in the error context.
    """
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        message = "malformed JSON document"
        raise SerializationError(
            message,
            context={"line": exc.lineno, "column": exc.colno, "reason": exc.msg},
            cause=exc,
        ) from exc


def dump_yaml(value: Any, *, sort_keys: bool = False) -> str:
    """Serialise a value to YAML text.

    Args:
        value: The value to serialise. It is first round-tripped through the
            JSON encoder so that YAML output obeys exactly the same type
            conventions as JSON output; without that step a ``Decimal`` would
            serialise as an opaque Python object tag.
        sort_keys: Sort mapping keys. Default ``False`` because YAML files are
            usually human-authored configuration whose ordering is meaningful.

    Returns:
        The YAML text.

    Raises:
        SerializationError: If the value cannot be represented.
    """
    normalised = load_json(dump_json(value, indent=None, sort_keys=sort_keys))
    try:
        return yaml.safe_dump(
            normalised,
            sort_keys=sort_keys,
            default_flow_style=False,
            allow_unicode=True,
            width=100,
        )
    except yaml.YAMLError as exc:
        message = "value could not be serialised to YAML"
        raise SerializationError(message, context={"reason": str(exc)}, cause=exc) from exc


def load_yaml(text: str) -> Any:
    """Parse YAML text with the safe loader.

    Args:
        text: The YAML document.

    Returns:
        The parsed value, or ``None`` for an empty document.

    Raises:
        SerializationError: If the document is malformed.
    """
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError as exc:
        context: dict[str, Any] = {"reason": str(exc)}
        mark = getattr(exc, "problem_mark", None)
        if mark is not None:
            context |= {"line": mark.line + 1, "column": mark.column + 1}
        message = "malformed YAML document"
        raise SerializationError(message, context=context, cause=exc) from exc


def read_json(path: PathLike) -> Any:
    """Read and parse a JSON file.

    Args:
        path: The file to read.

    Returns:
        The parsed value.

    Raises:
        SerializationError: If the file is missing, unreadable or malformed.
    """
    return load_json(_read_text(path))


def read_yaml(path: PathLike) -> Any:
    """Read and parse a YAML file.

    Args:
        path: The file to read.

    Returns:
        The parsed value, or ``None`` for an empty file.

    Raises:
        SerializationError: If the file is missing, unreadable or malformed.
    """
    return load_yaml(_read_text(path))


def write_json(path: PathLike, value: Any, *, indent: int | None = 2) -> Path:
    """Serialise a value and write it atomically as JSON.

    Args:
        path: Destination file.
        value: The value to serialise.
        indent: Indentation width.

    Returns:
        The written path.

    Raises:
        SerializationError: If the value cannot be serialised.
    """
    return atomic_write_text(path, dump_json(value, indent=indent) + "\n")


def write_yaml(path: PathLike, value: Any) -> Path:
    """Serialise a value and write it atomically as YAML.

    Args:
        path: Destination file.
        value: The value to serialise.

    Returns:
        The written path.

    Raises:
        SerializationError: If the value cannot be serialised.
    """
    return atomic_write_text(path, dump_yaml(value))


def _read_text(path: PathLike) -> str:
    """Read a UTF-8 text file, translating OS errors into the taxonomy.

    Args:
        path: The file to read.

    Returns:
        The file contents.

    Raises:
        SerializationError: If the file cannot be read.
    """
    target = Path(path)
    try:
        return target.read_text(encoding="utf-8")
    except OSError as exc:
        message = "cannot read file"
        raise SerializationError(
            message,
            context={"path": str(target), "reason": str(exc)},
            cause=exc,
        ) from exc
