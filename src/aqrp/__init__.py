"""Autonomous Quantitative Research Platform (AQRP).

AQRP is a layered research platform whose long-term purpose is the autonomous
discovery, validation and productionisation of quantitative trading strategies.
This top-level package exposes only the entry points that are stable across all
modules; every capability lives in a subpackage owned by a roadmap module.

Layering (see ``architecture.yaml`` and ``docs/ARCHITECTURE.md``)::

    10  interfaces      cli, api, sdk                delivery
     9  composition     bootstrap                    wiring
     8  extensibility   plugins, extensions          extension points
     7  infrastructure  data, database, monitoring   adapters
     6  application     research, strategies, ...    use cases
     5  ports           protocols                    inversion boundary
     4  observability   logging, metrics, timing     instrumentation
     3  configuration   config                       settings resolution
     2  domain          value objects                quantitative model
     1  utility         utils, architecture          pure helpers
     0  kernel          core                         dependency-free primitives

Dependencies point strictly downward. Configuration sits below observability
because the logging topology is built *from* validated configuration, so
configuration must be readable before any logger exists.

Importing this module is cheap: it pulls in metadata only. Building a running
platform is an explicit act performed through :func:`aqrp.bootstrap.create_application`.
"""

from __future__ import annotations

from aqrp.__about__ import __author__, __license__, __title__, __version__, __version_info__

__all__ = [
    "__author__",
    "__license__",
    "__title__",
    "__version__",
    "__version_info__",
]
