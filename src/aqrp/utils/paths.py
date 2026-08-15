"""Filesystem location and safe writing.

Two concerns that recur everywhere in the platform are centralised here.

**Where is the project?** Configuration files, datasets and the runtime output
tree are all located relative to a project root. That root is found by walking
upward for marker files, with an environment-variable override for deployments
(a wheel inside a container has no repository markers).

**How do we write without corrupting?** Research runs are long; a process
killed mid-write must not leave a half-written report that a later run happily
reads. Every write here is atomic: content goes to a temporary file in the same
directory and is then renamed over the target, which is atomic on POSIX and on
Windows via :func:`os.replace`.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from aqrp.core.constants import ENV_ROOT_DIR, MARKER_FILES
from aqrp.core.errors import ConfigurationError, ValidationError

if TYPE_CHECKING:
    from aqrp.core.types import PathLike

__all__ = [
    "atomic_write_bytes",
    "atomic_write_text",
    "ensure_directory",
    "find_project_root",
    "is_within",
    "relative_to_root",
    "resolve_under",
]


def find_project_root(start: PathLike | None = None) -> Path:
    """Locate the project root.

    Resolution order, most explicit first:

    1. the ``AQRP_ROOT_DIR`` environment variable;
    2. the nearest ancestor of ``start`` containing a marker file
       (``pyproject.toml``, ``architecture.yaml``, ``.git``);
    3. failure.

    Args:
        start: Directory to search upward from. Defaults to the directory
            containing this module, so the result is independent of the process
            working directory - which matters because notebooks, test runners
            and schedulers all set it differently.

    Returns:
        The resolved project root.

    Raises:
        ConfigurationError: If the override points at a non-directory, or if no
            marker file is found. Silently falling back to the working
            directory would scatter output across the filesystem, so the
            platform refuses and asks to be told.
    """
    override = os.environ.get(ENV_ROOT_DIR)
    if override:
        root = Path(override).expanduser().resolve()
        if not root.is_dir():
            message = f"{ENV_ROOT_DIR} does not point at a directory"
            raise ConfigurationError(message, context={"value": override})
        return root

    origin = Path(start).resolve() if start is not None else Path(__file__).resolve()
    for candidate in (origin, *origin.parents):
        if any((candidate / marker).exists() for marker in MARKER_FILES):
            return candidate

    message = "project root not found"
    raise ConfigurationError(
        message,
        context={
            "searched_from": str(origin),
            "markers": list(MARKER_FILES),
            "hint": f"set {ENV_ROOT_DIR}",
        },
    )


def ensure_directory(path: PathLike) -> Path:
    """Create a directory and its parents if they do not exist.

    Args:
        path: The directory to create.

    Returns:
        The resolved directory path.

    Raises:
        ConfigurationError: If the path exists and is not a directory.
    """
    target = Path(path).expanduser()
    if target.exists() and not target.is_dir():
        message = "path exists and is not a directory"
        raise ConfigurationError(message, context={"path": str(target)})
    target.mkdir(parents=True, exist_ok=True)
    return target.resolve()


def is_within(path: PathLike, root: PathLike) -> bool:
    """Return whether ``path`` resolves inside ``root``.

    Args:
        path: The path to test.
        root: The directory that must contain it.

    Returns:
        ``True`` when ``path`` is ``root`` or a descendant of it, after
        resolving symlinks and ``..`` segments.
    """
    resolved = Path(path).expanduser().resolve()
    base = Path(root).expanduser().resolve()
    return resolved == base or base in resolved.parents


def resolve_under(root: PathLike, *parts: str) -> Path:
    """Join path components under a root and verify containment.

    Identifiers reach the platform from CLI arguments, API payloads and
    configuration, and are used as path segments. This function is the single
    choke point that stops a crafted value such as ``../../etc`` from escaping
    the artefact tree.

    Args:
        root: The directory the result must stay inside.
        *parts: Path components to join.

    Returns:
        The resolved path.

    Raises:
        ValidationError: If the joined path escapes ``root``.
    """
    base = Path(root).expanduser().resolve()
    candidate = base.joinpath(*parts).resolve()
    if not is_within(candidate, base):
        message = "path escapes its root directory"
        raise ValidationError(message, context={"root": str(base), "path": str(candidate)})
    return candidate


def relative_to_root(path: PathLike, root: PathLike | None = None) -> str:
    """Render a path relative to the project root for display.

    Absolute paths in logs and reports are noisy and leak the layout of the
    machine that produced them, which also makes report diffs between machines
    useless.

    Args:
        path: The path to render.
        root: The base directory; defaults to the detected project root.

    Returns:
        A POSIX-style relative path, or the absolute path when it lies outside
        the root.
    """
    target = Path(path).expanduser().resolve()
    base = Path(root).expanduser().resolve() if root is not None else find_project_root()
    if is_within(target, base):
        return target.relative_to(base).as_posix()
    return target.as_posix()


def atomic_write_bytes(path: PathLike, data: bytes) -> Path:
    """Write bytes to ``path`` atomically.

    Args:
        path: Destination file. Parent directories are created if missing.
        data: Payload to write.

    Returns:
        The resolved destination path.

    Raises:
        ConfigurationError: If the destination directory cannot be created.
    """
    target = Path(path).expanduser()
    ensure_directory(target.parent)
    # The temporary file is created in the destination directory so that the
    # final rename stays on one filesystem and is therefore atomic.
    handle, temp_name = tempfile.mkstemp(
        dir=target.parent, prefix=f".{target.name}.", suffix=".tmp"
    )
    temp_path = Path(temp_name)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        temp_path.replace(target)
    except BaseException:
        temp_path.unlink(missing_ok=True)
        raise
    return target.resolve()


def atomic_write_text(path: PathLike, text: str, *, encoding: str = "utf-8") -> Path:
    r"""Write text to ``path`` atomically.

    Args:
        path: Destination file.
        text: Payload to write. Newlines are written verbatim (``\n``), so
            files produced on Windows and Linux are byte-identical - a
            prerequisite for content-hashing artefacts.
        encoding: Text encoding.

    Returns:
        The resolved destination path.
    """
    return atomic_write_bytes(path, text.encode(encoding))
