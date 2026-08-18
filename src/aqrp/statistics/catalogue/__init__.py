"""The metric catalogue: every measurement this package knows how to make.

Eight modules, one per family, each declaring its metrics as data with a
definition written in full. :func:`default_registry` assembles them into one
:class:`~aqrp.statistics.registry.MetricRegistry` and is what an analyser uses when
a caller does not hand it one of their own.

The families and their identifier namespaces:

=================  ==========================================================
``return``         What the equity curve did, and the compounding rule used.
``risk``           Dispersion, one-sided dispersion, the tail - and the
                   risk-adjusted ratios, which live under this namespace
                   because that is where a reader looks for a Sharpe ratio.
                   Their *category* is ``RISK_ADJUSTED``, which is the axis a
                   report groups by; namespace and category are separate for
                   the same reason Module 018 separates a finding's severity
                   from its category.
``drawdown``       The whole peak-to-trough path: depth, duration, recovery.
``trade``          Read from trade records and from nothing else.
``distribution``   The shape of the return sample and of the trade sample.
``exposure``       How much was held, for how long, how concentrated.
``cost``           Recorded economics, never a second cost model.
``benchmark``      Relative to a benchmark the caller named explicitly.
=================  ==========================================================

**The registry is built, not discovered.** No entry points, no plugin scan, no
import-time side effect. A caller who wants a different set constructs a registry
and passes it, exactly as Module 018's validator takes a rule registry - because a
metric set that depended on what a process happened to import would make a result's
contents depend on execution order.

**Nothing here selects, ranks or optimises.** A registry maps an identifier to a
measurement. It has no notion of a better metric, a better strategy or a better
anything, and the one piece of metadata that points that way -
:class:`~aqrp.statistics.spec.Direction` - is a string constant for a renderer
rather than an enumeration anything can branch on.
"""

from __future__ import annotations

from aqrp.statistics.catalogue import (
    charges,
    drawdowns,
    exposures,
    ratios,
    relative,
    returns,
    risk,
    shape,
    trading,
)
from aqrp.statistics.catalogue.support import FunctionMetric, define, ratio_or_policy
from aqrp.statistics.registry import Metric, MetricRegistry

__all__ = [
    "FunctionMetric",
    "all_metrics",
    "default_registry",
    "define",
    "ratio_or_policy",
]


def all_metrics() -> tuple[Metric, ...]:
    """Return every metric the catalogue declares.

    Returns:
        The metrics, family by family in a fixed order. The registry re-orders
        them by identifier, so this order affects nothing but the reading of the
        source.

    Example:
        >>> len(all_metrics()) > 100
        True
    """
    return (
        *returns.metrics(),
        *risk.metrics(),
        *drawdowns.metrics(),
        *ratios.metrics(),
        *trading.metrics(),
        *shape.metrics(),
        *exposures.metrics(),
        *charges.metrics(),
        *relative.metrics(),
    )


def default_registry() -> MetricRegistry:
    """Return a registry holding every metric the catalogue declares.

    Returns:
        The registry. A fresh one on each call: a registry handed to two analysers
        would let one caller's addition change what another measures.

    Example:
        >>> registry = default_registry()
        >>> "risk.sharpe" in registry
        True
        >>> registry.fingerprint() == default_registry().fingerprint()
        True
    """
    return MetricRegistry(all_metrics())
