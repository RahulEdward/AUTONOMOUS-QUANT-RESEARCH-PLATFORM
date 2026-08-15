#!/usr/bin/env python3
"""Verify the source tree against ``architecture.yaml``.

Runs the same check as ``aqrp architecture check`` and as
``tests/architecture/``, but with no dependency on an installed console script
and no test runner - so it works in a pre-commit hook, in a bare CI container,
and in a checkout where the package has not been installed.

Usage::

    python scripts/check_architecture.py            # human-readable report
    python scripts/check_architecture.py --json     # machine-readable report

Exit codes: ``0`` clean, ``1`` violations found, ``2`` the contract itself is
missing or inconsistent.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Allow execution from a source checkout without an install step. Inserting at
# the front makes the checkout win over any installed copy, which is what a
# developer verifying their working tree expects.
_SRC = Path(__file__).resolve().parent.parent / "src"
if _SRC.is_dir():
    sys.path.insert(0, str(_SRC))

from aqrp.architecture.checker import check_architecture
from aqrp.core.errors import ArchitectureError

EXIT_OK = 0
EXIT_VIOLATIONS = 1
EXIT_CONTRACT_ERROR = 2


def main(argv: list[str] | None = None) -> int:
    """Run the architecture check.

    Args:
        argv: Command-line arguments; defaults to ``sys.argv[1:]``.

    Returns:
        The process exit code.
    """
    parser = argparse.ArgumentParser(description=__doc__.split("\n", maxsplit=1)[0])
    parser.add_argument("--json", action="store_true", help="emit a JSON report")
    parser.add_argument("--root", type=Path, default=None, help="project root")
    args = parser.parse_args(argv)

    try:
        report = check_architecture(root=args.root)
    except ArchitectureError as exc:
        if args.json:
            print(json.dumps({"ok": False, **exc.to_dict()}, indent=2))
        else:
            print(f"contract error: {exc}", file=sys.stderr)
        return EXIT_CONTRACT_ERROR

    if args.json:
        print(
            json.dumps(
                {
                    "ok": report.ok,
                    "modules_scanned": report.modules_scanned,
                    "internal_imports": len(report.edges),
                    "violations": [
                        {"kind": v.kind, "detail": v.detail, "location": v.location}
                        for v in report.violations
                    ],
                },
                indent=2,
            )
        )
    else:
        print(report.summary())
        for violation in report.violations:
            print(f"  - {violation}")

    return EXIT_OK if report.ok else EXIT_VIOLATIONS


if __name__ == "__main__":
    sys.exit(main())
