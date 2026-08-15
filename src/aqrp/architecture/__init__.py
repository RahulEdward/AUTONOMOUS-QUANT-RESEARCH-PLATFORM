"""Layer 1 - the executable architecture contract.

Architecture documents rot because nothing verifies them. Here the contract is
data (``architecture.yaml``) and a verifier that reads the source tree and
reports every breach: layer violations, breaches of a declared research
:class:`~aqrp.architecture.contract.Boundary`, import cycles, packages that
exist but are undeclared, and packages that are declared but do not exist.

It runs in three places, which is what keeps it honest:

* ``python scripts/check_architecture.py`` - locally, and as a pre-commit hook;
* ``aqrp architecture check`` - against an installed deployment;
* ``tests/architecture/`` - as part of the ordinary test suite, so a structural
  breach fails the build exactly like a broken assertion.

The package is pure analysis: it parses source with :mod:`ast` and executes
nothing, so it cannot be affected by the import side effects of the code it is
inspecting.
"""

from __future__ import annotations

from aqrp.architecture.checker import (
    CheckReport,
    ImportEdge,
    Violation,
    check_architecture,
    iter_imports,
)
from aqrp.architecture.contract import (
    ArchitectureContract,
    Boundary,
    Layer,
    ModuleSpec,
    load_contract,
)

__all__ = [
    "ArchitectureContract",
    "Boundary",
    "CheckReport",
    "ImportEdge",
    "Layer",
    "ModuleSpec",
    "Violation",
    "check_architecture",
    "iter_imports",
    "load_contract",
]
