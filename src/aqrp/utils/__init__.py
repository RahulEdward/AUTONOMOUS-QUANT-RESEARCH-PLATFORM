"""Layer 1 - pure utilities.

Helpers here are free of platform policy: they take arguments and return
values, they never read configuration, never log, and never reach for global
state. That is what makes them safe to call from any layer, including the
configuration and logging subsystems that everything else depends on.

The test for whether something belongs here is simple: could it be lifted into
a standalone library without dragging any platform concept with it? If not, it
belongs to the subsystem that owns the concept.

Submodules:
    collections: Mapping/sequence operations - deep merge, dotted paths.
    decorators: Cross-cutting decorators - retry, timing, deprecation.
    hashing: Content fingerprinting for reproducibility.
    imports: Dynamic import resolution and package enumeration.
    paths: Project-root discovery, containment checks, atomic writes.
    serialization: JSON/YAML with platform-wide type conventions.
    text: Naming-convention conversion and rendering.
    timeutils: UTC-only timestamp and duration handling.
"""

from __future__ import annotations

from aqrp.utils.collections import deep_merge, flatten_mapping, get_path, set_path
from aqrp.utils.decorators import deprecated, retry, timed
from aqrp.utils.hashing import hash_file, hash_text, hash_value
from aqrp.utils.imports import import_object, iter_submodules, module_exists
from aqrp.utils.paths import (
    atomic_write_text,
    ensure_directory,
    find_project_root,
    resolve_under,
)
from aqrp.utils.serialization import (
    dump_json,
    dump_yaml,
    read_json,
    read_yaml,
    write_json,
    write_yaml,
)
from aqrp.utils.text import slugify, to_kebab_case, to_pascal_case, to_snake_case
from aqrp.utils.timeutils import format_duration, parse_duration, parse_timestamp, utc_now

__all__ = [
    "atomic_write_text",
    "deep_merge",
    "deprecated",
    "dump_json",
    "dump_yaml",
    "ensure_directory",
    "find_project_root",
    "flatten_mapping",
    "format_duration",
    "get_path",
    "hash_file",
    "hash_text",
    "hash_value",
    "import_object",
    "iter_submodules",
    "module_exists",
    "parse_duration",
    "parse_timestamp",
    "read_json",
    "read_yaml",
    "resolve_under",
    "retry",
    "set_path",
    "slugify",
    "timed",
    "to_kebab_case",
    "to_pascal_case",
    "to_snake_case",
    "utc_now",
    "write_json",
    "write_yaml",
]
