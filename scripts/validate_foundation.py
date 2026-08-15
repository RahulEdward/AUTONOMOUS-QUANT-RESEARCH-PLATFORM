#!/usr/bin/env python3
"""Run every module acceptance check and report the result.

This is the script that decides whether the completed modules are intact. It runs the
same gates CI runs, in the same order, and prints one line per gate:

===========================  ==================================================
``structure``                Every directory and file the module promises.
``documentation``            Every required document exists and is non-trivial.
``dependencies``             Requirement files present, layered and consistent.
``configuration``            All three profiles resolve and validate.
``architecture``             Layering, cycles and the package registry.
``format`` / ``lint``        ``ruff format --check`` and ``ruff check``.
``types``                    ``mypy`` in strict mode.
``tests``                    ``pytest`` with the coverage gate.
===========================  ==================================================

Usage::

    python scripts/validate_foundation.py            # everything
    python scripts/validate_foundation.py --fast     # skip mypy and pytest

Exit code is ``0`` only when every gate passes.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_SRC = ROOT / "src"
if _SRC.is_dir():
    sys.path.insert(0, str(_SRC))

from aqrp.architecture.checker import check_architecture
from aqrp.config.loader import ConfigLoader
from aqrp.config.profiles import Profile
from aqrp.core.errors import PlatformError

#: Directories the module promises to create, relative to the project root.
REQUIRED_DIRECTORIES = (
    "config",
    "docs",
    "docs/adr",
    "docs/diagrams",
    "examples",
    "requirements",
    "scripts",
    "src/aqrp",
    "tests/architecture",
    "tests/integration",
    "tests/performance",
    "tests/unit",
    "deploy/docker",
    ".github/workflows",
)

#: Documents that must exist and carry real content.
REQUIRED_DOCUMENTS = (
    "README.md",
    "CHANGELOG.md",
    "CONTRIBUTING.md",
    "LICENSE",
    "docs/ARCHITECTURE.md",
    "docs/ROADMAP.md",
    "docs/BUILD_LEDGER.md",
    "docs/PROJECT_STATUS.md",
    "docs/CODING_STANDARDS.md",
    "docs/DOMAIN_MODEL.md",
    "docs/TESTING_STANDARDS.md",
    "docs/DEVELOPMENT_WORKFLOW.md",
    "docs/CONFIGURATION.md",
    "docs/LOGGING.md",
    "docs/DATA.md",
    "docs/QUALITY.md",
    "docs/SESSIONS.md",
    "docs/RESAMPLING.md",
    "docs/INSTRUMENTS.md",
    "docs/FEATURES.md",
)

#: Dependency declarations, each with its compiled lock file.
REQUIRED_REQUIREMENTS = (
    ("requirements.in", "requirements.txt"),
    ("requirements/dev.in", "requirements/dev.txt"),
    ("requirements/test.in", "requirements/test.txt"),
    ("requirements/docs.in", "requirements/docs.txt"),
)

#: A document shorter than this is a stub, not documentation.
MIN_DOCUMENT_BYTES = 400


@dataclass(frozen=True, slots=True)
class GateResult:
    """The outcome of one acceptance gate."""

    name: str
    passed: bool
    detail: str


def _check_structure() -> GateResult:
    """Verify that every promised directory exists."""
    missing = [name for name in REQUIRED_DIRECTORIES if not (ROOT / name).is_dir()]
    if missing:
        return GateResult("structure", passed=False, detail=f"missing: {', '.join(missing)}")
    return GateResult("structure", passed=True, detail=f"{len(REQUIRED_DIRECTORIES)} directories")


def _check_documentation() -> GateResult:
    """Verify that every required document exists and is not a stub."""
    problems: list[str] = []
    for name in REQUIRED_DOCUMENTS:
        path = ROOT / name
        if not path.is_file():
            problems.append(f"{name} missing")
        elif path.stat().st_size < MIN_DOCUMENT_BYTES:
            problems.append(f"{name} too short ({path.stat().st_size} bytes)")
    if problems:
        return GateResult("documentation", passed=False, detail="; ".join(problems))
    return GateResult("documentation", passed=True, detail=f"{len(REQUIRED_DOCUMENTS)} documents")


def _check_dependencies() -> GateResult:
    """Verify that every declaration has a lock file, and that layering holds."""
    problems: list[str] = [
        f"{name} missing"
        for declaration, lock in REQUIRED_REQUIREMENTS
        for name in (declaration, lock)
        if not (ROOT / name).is_file()
    ]

    # The test layer must include the runtime layer, and dev must include test:
    # a test environment that is not a superset of production tests the wrong
    # thing.
    test_in = (ROOT / "requirements/test.in").read_text(encoding="utf-8")
    if "requirements.in" not in test_in:
        problems.append("requirements/test.in does not include the runtime layer")
    dev_in = (ROOT / "requirements/dev.in").read_text(encoding="utf-8")
    if "test.in" not in dev_in:
        problems.append("requirements/dev.in does not include the test layer")

    if problems:
        return GateResult("dependencies", passed=False, detail="; ".join(problems))
    return GateResult("dependencies", passed=True, detail=f"{len(REQUIRED_REQUIREMENTS)} layers")


def _check_configuration() -> GateResult:
    """Verify that every profile resolves and validates."""
    fingerprints: dict[str, str] = {}
    for profile in Profile:
        try:
            loaded = ConfigLoader(profile=profile, root=ROOT, environ={}).load()
        except PlatformError as exc:
            return GateResult("configuration", passed=False, detail=f"{profile.value}: {exc}")
        fingerprints[profile.value] = loaded.fingerprint

    # Distinct fingerprints prove the profiles actually differ; identical ones
    # would mean an overlay is not being applied.
    if len(set(fingerprints.values())) != len(fingerprints):
        return GateResult(
            "configuration",
            passed=False,
            detail=f"profiles are not distinct: {fingerprints}",
        )
    return GateResult("configuration", passed=True, detail=f"{len(fingerprints)} profiles distinct")


def _check_architecture() -> GateResult:
    """Verify the layering, cycle and package-registry contract."""
    try:
        report = check_architecture(root=ROOT)
    except PlatformError as exc:
        return GateResult("architecture", passed=False, detail=str(exc))
    return GateResult("architecture", passed=report.ok, detail=report.summary())


def _run(name: str, command: list[str]) -> GateResult:
    """Run an external tool and capture its verdict.

    Args:
        name: Gate name.
        command: Command and arguments.

    Returns:
        The gate result; on failure the detail holds the tool's last output
        lines, which is what an operator needs to act without re-running it.
    """
    completed = subprocess.run(  # noqa: S603 - fixed argument vector, no shell
        [sys.executable, "-m", *command],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode == 0:
        return GateResult(name, passed=True, detail="clean")
    output = (completed.stdout + completed.stderr).strip().splitlines()
    return GateResult(name, passed=False, detail=" | ".join(output[-3:]) or "failed")


def main(argv: list[str] | None = None) -> int:
    """Run the acceptance gates.

    Args:
        argv: Command-line arguments; defaults to ``sys.argv[1:]``.

    Returns:
        ``0`` when every gate passes, ``1`` otherwise.
    """
    parser = argparse.ArgumentParser(description="Validate the completed modules.")
    parser.add_argument("--fast", action="store_true", help="skip mypy and the test suite")
    args = parser.parse_args(argv)

    gates: list[GateResult] = [
        _check_structure(),
        _check_documentation(),
        _check_dependencies(),
        _check_configuration(),
        _check_architecture(),
        _run("format", ["ruff", "format", "--check", "."]),
        _run("lint", ["ruff", "check", "."]),
    ]
    if not args.fast:
        gates.append(_run("types", ["mypy"]))
        gates.append(
            _run("tests", ["pytest", "-q", "--cov", "--cov-report=term-missing:skip-covered"])
        )

    width = max(len(gate.name) for gate in gates)
    print("AQRP - module acceptance\n")
    for gate in gates:
        status = "PASS" if gate.passed else "FAIL"
        print(f"  [{status}] {gate.name.ljust(width)}  {gate.detail}")

    failed = [gate.name for gate in gates if not gate.passed]
    print()
    if failed:
        print(f"ACCEPTANCE FAILED - failing gates: {', '.join(failed)}")
        return 1
    print("ACCEPTANCE PASSED - all gates green")
    return 0


if __name__ == "__main__":
    sys.exit(main())
