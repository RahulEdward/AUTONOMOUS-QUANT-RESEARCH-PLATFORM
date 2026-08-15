"""Layer 9 - the composition root.

This is the only package permitted to know about every other layer at once, and
that privilege is the whole reason it exists. Somewhere in a program, concrete
implementations must be chosen and connected; concentrating that in one place
is what keeps it out of everywhere else.

What lives here:

* :func:`create_application` - the single start-up sequence, in a fixed order:
  configuration, workspace, logging, container, plugins, seal.
* :func:`~aqrp.bootstrap.wiring.build_container` - the dependency graph,
  written out explicitly rather than discovered by scanning.

What does not live here: any behaviour. The composition root chooses and
connects; it never computes. If logic starts accumulating in this package, it
belongs in the application layer with the composition root merely wiring it.
"""

from __future__ import annotations

from aqrp.bootstrap.application import Application, create_application
from aqrp.bootstrap.wiring import build_container

__all__ = ["Application", "build_container", "create_application"]
