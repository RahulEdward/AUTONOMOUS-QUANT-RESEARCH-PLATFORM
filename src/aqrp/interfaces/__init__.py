"""Layer 10 - delivery interfaces.

How the platform is driven from outside: the command line today, an HTTP API
and a dashboard backend from Module 020.

Interfaces are thin by contract. They parse input, call the composition root,
and render output. They hold no business rules, because a rule that lives in a
CLI command cannot be reached from the API, and a rule that lives in an HTTP
handler cannot be tested without a server.

Subpackages:
    api: REST API and dashboard backend (Module 020).
    cli: The ``aqrp`` command-line interface.
"""

from __future__ import annotations

__all__: list[str] = []
