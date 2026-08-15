"""Fixtures shared between test modules.

Data files live here alongside the Python helpers that build them. A helper
belongs here rather than in ``conftest.py`` when it is a *constructor* a test
calls explicitly - ``bars([100, 101, 102])`` reads better at the point of use
than a fixture whose shape the reader has to go and look up.
"""

from __future__ import annotations
