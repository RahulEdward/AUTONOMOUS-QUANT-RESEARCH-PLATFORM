"""Module 020 - REST API and dashboard backend.

**Status: planned.** Declared here so that the delivery layer's shape is fixed
from the start and so that ``api.*`` configuration - which already exists and is
already validated - has an owner.

Scope
    HTTP access to the platform: launching and monitoring studies, browsing the
    experiment archive, retrieving reports and charts, and serving the
    dashboard's data. The API is a delivery mechanism, not a second
    implementation: every endpoint calls the same application services the CLI
    calls.

Planned surface
    * ``rest`` - resource endpoints over experiments, studies and artefacts.
    * ``dashboard`` - aggregation endpoints shaped for the operator UI.
    * ``schemas`` - request and response models, versioned independently of the
      internal configuration models.
    * ``security`` - authentication, authorisation and rate limiting.

Boundary
    Layer: **interfaces**.
    Handlers parse, call the composition root, and serialise. No business rule
    may live here: a rule reachable only through HTTP cannot be tested without a
    server, and cannot be reached from the CLI at all.

Security note
    ``api.host`` defaults to loopback in every profile, and
    ``api.cors_origins`` rejects wildcards, because this API exposes
    unpublished research. Making it reachable is a deliberate act performed
    together with a reverse proxy and authentication.

See ``docs/ROADMAP.md`` for this module's dependencies, deliverables and
completion criteria.
"""

from __future__ import annotations

__all__: list[str] = []
