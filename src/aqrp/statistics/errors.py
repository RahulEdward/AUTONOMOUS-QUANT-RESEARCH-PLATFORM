"""Typed failures the performance statistics engine raises.

Four kinds, separated because the correct response to each differs and because
one exception type for all four would make a mistyped metric identifier
indistinguishable from a source result that cannot be measured.

**The configuration is wrong.** An annualisation basis with no period count, a
risk-free series that does not align with the returns, a confidence level outside
``(0, 1)``. :class:`StatisticsConfigError`, raised at construction, because a
configuration reaches the result's identity and one that cannot be resolved would
produce a report claiming to have measured something under a convention that does
not exist.

**The metric set is wrong.** Two metrics claiming one identifier, a metric with
no identifier, a selection naming a metric nothing registers.
:class:`MetricRegistrationError` for the first two and
:class:`MetricNotFoundError` for the third - a framework failure and a caller
failure are different things, and the caller can fix only one of them.

**A metric could not run.** :class:`MetricComputationError`, wrapping whatever the
metric raised, with the identifier in the context. Metrics are not trusted to be
total: an engine that abandoned a whole report because one estimator met a shape
it did not expect would report nothing exactly when the result is most unusual.
By default the engine converts this into an ``UNDEFINED`` value with the reason
attached, and a caller who would rather fail can ask for it to be raised.

**The source cannot be measured.** :class:`SourceUnusableError` - an observation
series whose columns disagree in length, timestamps that are not in
chronological order, a benchmark of a different length than the returns it is
compared against. Refused rather than repaired: a statistics engine that sorted
its input would produce numbers describing a series nobody has.

Every class derives from :class:`~aqrp.core.errors.PlatformError`, so each carries
a machine-readable ``code`` and JSON-serialisable ``context``.
"""

from __future__ import annotations

from aqrp.core.errors import PlatformError

__all__ = [
    "MetricComputationError",
    "MetricNotFoundError",
    "MetricRegistrationError",
    "PerformanceStatisticsError",
    "SourceUnusableError",
    "StatisticsConfigError",
]


class PerformanceStatisticsError(PlatformError):
    """Base class for every failure originating in the statistics engine."""


class StatisticsConfigError(PerformanceStatisticsError):
    """The statistics configuration cannot be turned into a run.

    An annualisation basis that names no period count, a risk-free series quoted
    annually with no convention to de-annualise it, a quantile outside ``[0, 1]``,
    a confidence level of zero. Raised at construction, because a configuration is
    part of a result's identity: one that cannot be resolved is a result that
    would claim to have measured something under a convention nobody stated.
    """


class MetricRegistrationError(PerformanceStatisticsError):
    """The metric set is not a set of distinct, identified metrics.

    Two metrics claiming one identifier, a metric that declares none, or an
    identifier whose namespace is not one of the declared families. Refused rather
    than resolved by registration order: a metric identifier is what a stored row,
    a report column and a caller's selection all name, and two meanings for one
    identifier makes every one of those unsound.
    """


class MetricNotFoundError(PerformanceStatisticsError):
    """A caller asked for a metric nothing registers.

    Distinct from :class:`MetricRegistrationError` because this is a caller's typo
    rather than a framework fault, and because the right response is to list what
    *is* available - which the exception's context does.
    """


class MetricComputationError(PerformanceStatisticsError):
    """A metric raised while computing.

    Carries the metric identifier and the original exception. The engine converts
    this into an ``UNDEFINED`` value rather than propagating it by default, so
    that one estimator meeting an unexpected shape does not suppress the other
    hundred - but the type exists so a caller who would rather fail than
    under-report can ask for it to be raised.
    """


class SourceUnusableError(PerformanceStatisticsError):
    """The source result cannot be measured as supplied.

    Columns of different lengths, timestamps out of chronological order, a
    benchmark that does not align one-to-one with the return series, a trade whose
    exit precedes its entry. Refused rather than repaired: sorting, truncating or
    re-aligning the input would produce a set of statistics describing a series
    that exists nowhere, and the numbers would look entirely reasonable.
    """
