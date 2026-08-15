"""Distribution metadata for the Autonomous Quantitative Research Platform.

This module is deliberately dependency-free and importable without side
effects: packaging tooling reads ``__version__`` from here (see
``[tool.setuptools.dynamic]`` in ``pyproject.toml``) and the runtime reads it to
stamp experiment records, so it must never import the rest of the package.

Versioning follows Semantic Versioning 2.0.0 with a platform-specific reading
of the major/minor axes - see ``docs/CODING_STANDARDS.md`` (Versioning).
"""

from __future__ import annotations

from typing import Final

__all__ = [
    "__author__",
    "__distribution__",
    "__license__",
    "__title__",
    "__version__",
    "__version_info__",
    "version_info",
]

__title__: Final[str] = "Autonomous Quantitative Research Platform"
__distribution__: Final[str] = "aqrp"
__version__: Final[str] = "0.8.0"
__author__: Final[str] = "AQRP Platform Engineering"
__license__: Final[str] = "Proprietary"

#: Parsed version, convenient for comparisons (``__version_info__ >= (0, 2)``).
__version_info__: Final[tuple[int, ...]] = tuple(
    int(part) for part in __version__.split("+", maxsplit=1)[0].split(".")
)


def version_info() -> dict[str, str]:
    """Return the metadata block embedded in reports and experiment records.

    Returns:
        A mapping of human-readable metadata keys to values. The mapping is
        intentionally flat and string-valued so that it can be serialised into
        JSON, YAML, log records and report headers without further conversion.
    """
    return {
        "title": __title__,
        "distribution": __distribution__,
        "version": __version__,
        "author": __author__,
        "license": __license__,
    }
