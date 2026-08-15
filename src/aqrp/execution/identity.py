"""How a model says what it is, so two runs can be told apart.

One function, in a module of its own that imports nothing else from this
package. That placement is deliberate rather than tidy-minded: every model here
composes other models and every composite has to fingerprint its parts, so a
helper living beside any one of them would make the whole package a cycle. The
architecture checker reports import cycles as violations, and this is the shape
that has none - a leaf every model may depend on.

A fingerprint is not decoration. Two runs whose cost or execution fingerprints
differ are not comparable, and a report placing them in the same table is making
a claim it cannot support. The fallback matters for the same reason: a
third-party model that published no fingerprint would otherwise vanish from the
manifest, and two runs that differed only in that model would appear identical.
"""

from __future__ import annotations

from typing import Any

from aqrp.core.identifiers import content_id

__all__ = ["digest_of", "fingerprint_of"]


def fingerprint_of(model: Any, kind: str) -> dict[str, Any]:
    """Return a model's fingerprint, falling back to its class name.

    Args:
        model: The component - a spread, slippage, impact, commission, fee,
            liquidity or latency model.
        kind: What sort it is, used as the key when the model publishes no
            fingerprint of its own.

    Returns:
        The component's ``fingerprint()``, or a mapping naming its class. Never
        an empty mapping: a component that left no trace in the manifest would
        make two incomparable runs produce the same identity.

    Example:
        >>> from aqrp.engine.costs import NoSpread
        >>> fingerprint_of(NoSpread(), "spread")
        {'spread': 'none'}
        >>> fingerprint_of(object(), "spread")
        {'spread': 'object'}
    """
    fingerprint = getattr(model, "fingerprint", None)
    if callable(fingerprint):
        result = fingerprint()
        if isinstance(result, dict):
            return dict(result)
    return {kind: type(model).__name__}


def digest_of(fingerprint: Any, *, prefix: str) -> str:
    """Return one content-addressed identifier for a fingerprint.

    Args:
        fingerprint: Any JSON-serialisable value, normally a mapping produced by
            :func:`fingerprint_of` or a model's own ``fingerprint()``.
        prefix: Short marker prepended to the digest, so an identifier says what
            kind of thing it identifies.

    Returns:
        An identifier such as ``costs-3f8a...``.

    Example:
        >>> digest_of({"spread": "none"}, prefix="costs").startswith("costs-")
        True
        >>> digest_of({"b": 1, "a": 2}, prefix="x") == digest_of({"a": 2, "b": 1}, prefix="x")
        True
    """
    return content_id(fingerprint, prefix=prefix)
