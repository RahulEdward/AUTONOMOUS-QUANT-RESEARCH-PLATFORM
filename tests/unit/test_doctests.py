"""Execute every docstring example in the platform.

Examples in docstrings are documentation that claims to be executable. If they
are never run they drift, and a drifted example is worse than none: it is
confidently wrong. This module collects and runs all of them as ordinary tests,
which makes the claim enforceable.

Modules whose examples require a live project - a configuration directory, a
prepared workspace - are exercised by the integration suite instead; they are
listed in :data:`EXCLUDED` with the reason.
"""

from __future__ import annotations

import doctest
import importlib
import pkgutil
from typing import TYPE_CHECKING

import pytest

import aqrp

if TYPE_CHECKING:
    from types import ModuleType

pytestmark = pytest.mark.unit

#: Modules whose examples are not self-contained, with the reason.
EXCLUDED: dict[str, str] = {
    # Loading configuration needs the repository's own config/ directory, which
    # would make this a filesystem test; tests/integration covers it.
    "aqrp.config.loader": "requires the project configuration directory",
    # Building an application starts logging and creates directories.
    "aqrp.bootstrap.application": "starts a full platform instance",
}


def _importable_modules() -> list[str]:
    """Return every importable platform module.

    Returns:
        Fully qualified module names, sorted, minus the excluded ones.
    """
    found = [
        info.name for info in pkgutil.walk_packages(aqrp.__path__, prefix="aqrp.") if not info.ispkg
    ]
    return sorted(name for name in found if name not in EXCLUDED)


def _load(name: str) -> ModuleType:
    """Import a module by name.

    Args:
        name: Fully qualified module name.

    Returns:
        The imported module.
    """
    return importlib.import_module(name)


@pytest.mark.parametrize("module_name", _importable_modules())
def test_docstring_examples(module_name: str):
    module = _load(module_name)
    results = doctest.testmod(
        module,
        verbose=False,
        optionflags=doctest.ELLIPSIS | doctest.NORMALIZE_WHITESPACE,
    )
    assert results.failed == 0, f"{results.failed} failing example(s) in {module_name}"


def test_every_excluded_module_still_exists():
    # An exclusion that outlives its module silently stops covering anything.
    for name in EXCLUDED:
        assert importlib.util.find_spec(name) is not None, f"stale exclusion: {name}"
