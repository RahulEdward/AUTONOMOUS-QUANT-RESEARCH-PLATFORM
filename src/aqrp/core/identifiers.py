"""Identifier generation and validation.

The platform distinguishes two kinds of identifier, and mixing them up is a
reproducibility bug:

* **Occurrence identifiers** (:func:`new_run_id`) mark *when something
  happened*. They are unique per occurrence, lexicographically sortable by
  time, and safe to use as directory names.
* **Content identifiers** (:func:`content_id`) mark *what something is*. The
  same inputs always produce the same identifier, on any machine, in any
  process. They are how the platform detects that a dataset, a parameter set or
  a strategy specification has already been evaluated.

Identifiers are opaque strings at rest. :data:`RunId` and friends are
``NewType`` aliases so the type checker prevents an experiment id from being
passed where a run id is expected, without any runtime cost.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
from datetime import UTC, datetime
from typing import Any, Final, NewType

from aqrp.core.errors import ValidationError

__all__ = [
    "ArtifactId",
    "ExperimentId",
    "RunId",
    "content_id",
    "is_valid_identifier",
    "new_artifact_id",
    "new_experiment_id",
    "new_run_id",
    "short_token",
    "validate_identifier",
]

RunId = NewType("RunId", str)
"""Identifies a single execution of anything schedulable (a backtest, a sweep)."""

ExperimentId = NewType("ExperimentId", str)
"""Identifies a research question and all runs performed to answer it."""

ArtifactId = NewType("ArtifactId", str)
"""Identifies a stored output: a report, a chart, a serialised model."""

#: Identifiers must be filesystem-safe, URL-safe and shell-safe simultaneously,
#: because they end up as directory names, path segments and CLI arguments.
_IDENTIFIER_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9][a-z0-9._-]{2,127}$")

#: Compact, sortable timestamp form: 20260803t141530z. Lowercase because
#: identifiers become path segments, and a case-insensitive filesystem would
#: otherwise treat two textually distinct identifiers as one file.
_TIMESTAMP_FORMAT: Final[str] = "%Y%m%dt%H%M%Sz"

#: Bytes of randomness appended to occurrence identifiers. Eight hex characters
#: give a collision probability below 1e-9 for the ~10^4 runs a single second of
#: a large sweep can produce, while staying short enough to read in a log line.
_TOKEN_BYTES: Final[int] = 4

#: Hex characters retained from a content digest. 160 bits is far beyond what
#: is needed to avoid accidental collisions and keeps ids copy-pasteable.
_CONTENT_DIGEST_CHARS: Final[int] = 40


def short_token(n_bytes: int = _TOKEN_BYTES) -> str:
    """Return a random lowercase hex token.

    Args:
        n_bytes: Number of random bytes; the result is twice as many characters.

    Returns:
        A hex string drawn from the OS cryptographic random source. A CSPRNG is
        used rather than :mod:`random` so that identifier generation is never
        perturbed by - and never perturbs - a seeded research RNG.
    """
    return secrets.token_hex(n_bytes)


def _timestamped(prefix: str, moment: datetime | None = None) -> str:
    """Build a sortable ``prefix-timestamp-token`` identifier.

    Args:
        prefix: Short kind marker, for example ``run``.
        moment: Instant to stamp; defaults to the current UTC time.

    Returns:
        The composed identifier.
    """
    stamp = (moment or datetime.now(tz=UTC)).astimezone(UTC).strftime(_TIMESTAMP_FORMAT)
    return f"{prefix}-{stamp}-{short_token()}"


def new_run_id(moment: datetime | None = None) -> RunId:
    """Generate an identifier for a single execution.

    Args:
        moment: Instant to embed; defaults to now. Callers holding a
            :class:`~aqrp.core.clock.Clock` should pass ``clock.now()`` so that
            frozen-clock tests produce stable identifiers.

    Returns:
        A run identifier such as ``run-20260803t141530z-9f2c41ab``.
    """
    return RunId(_timestamped("run", moment))


def new_experiment_id(moment: datetime | None = None) -> ExperimentId:
    """Generate an identifier for a research experiment.

    Args:
        moment: Instant to embed; defaults to now.

    Returns:
        An experiment identifier such as ``exp-20260803t141530z-1d84cc07``.
    """
    return ExperimentId(_timestamped("exp", moment))


def new_artifact_id(moment: datetime | None = None) -> ArtifactId:
    """Generate an identifier for a stored artefact.

    Args:
        moment: Instant to embed; defaults to now.

    Returns:
        An artefact identifier such as ``art-20260803t141530z-77b0e5da``.
    """
    return ArtifactId(_timestamped("art", moment))


def content_id(payload: Any, *, prefix: str = "cid") -> str:
    """Derive a deterministic identifier from a value's content.

    The payload is canonicalised to JSON with sorted keys before hashing, so
    two structurally equal mappings yield the same identifier regardless of
    insertion order or of which process built them. BLAKE2b is used because it
    is faster than SHA-2 for the small payloads involved and is not subject to
    the length-extension weakness that would matter if identifiers were ever
    concatenated.

    Args:
        payload: Any JSON-serialisable value. Non-serialisable objects are
            rendered with :func:`repr` as a last resort, which keeps the
            function total but makes the identifier depend on the repr - avoid
            relying on that for values whose repr includes memory addresses.
        prefix: Short marker prepended to the digest.

    Returns:
        An identifier such as ``cid-3f8a...`` (40 hex characters of digest).

    Example:
        >>> content_id({"b": 1, "a": 2}) == content_id({"a": 2, "b": 1})
        True
    """
    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=repr,
    )
    digest = hashlib.blake2b(canonical.encode("utf-8"), digest_size=32).hexdigest()
    return f"{prefix}-{digest[:_CONTENT_DIGEST_CHARS]}"


def is_valid_identifier(value: str) -> bool:
    """Return whether ``value`` is a well-formed platform identifier.

    Args:
        value: The candidate identifier.

    Returns:
        ``True`` if the value is 3-128 characters of lowercase alphanumerics,
        dots, hyphens and underscores, starting with an alphanumeric.
    """
    return bool(_IDENTIFIER_PATTERN.match(value))


def validate_identifier(value: str, *, kind: str = "identifier") -> str:
    """Validate an identifier supplied from outside the platform.

    Identifiers arrive from CLI arguments, API payloads and configuration, and
    are then used as path segments. Validating them here is what prevents a
    crafted name from escaping the artefact directory.

    Args:
        value: The candidate identifier.
        kind: Noun used in the error message, for example ``experiment id``.

    Returns:
        The validated identifier, unchanged.

    Raises:
        ValidationError: If the identifier is malformed.
    """
    if not is_valid_identifier(value):
        message = f"malformed {kind}"
        raise ValidationError(
            message,
            context={"value": value, "pattern": _IDENTIFIER_PATTERN.pattern},
        )
    return value
