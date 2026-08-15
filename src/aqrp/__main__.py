"""Module entry point so the platform can be driven with ``python -m aqrp``.

This mirrors the ``aqrp`` console script declared in ``pyproject.toml``. Having
both matters operationally: the console script is unavailable inside a bare
container layer or before an editable install has been performed, whereas
``python -m aqrp`` works from a source checkout with ``PYTHONPATH=src``.
"""

from __future__ import annotations

from aqrp.interfaces.cli.main import run

if __name__ == "__main__":
    run()
