"""Typed failures the validation engine raises.

Four kinds, separated because the correct response to each is different and
because one exception type for all four would make a mistyped profile name
indistinguishable from a dataset that must not be used.

**The configuration is wrong.** An unknown profile, a threshold that is not a
number a threshold can be, a rule identifier nothing registers.
:class:`ValidationConfigError`, raised at construction so that a run configured
to check nothing fails before it reports a clean dataset.

**The rule set is wrong.** Two rules claiming one identifier, a rule with no
identifier at all. :class:`RuleRegistrationError`. A framework failure rather
than a user one: two rules under one identifier means a report whose findings
cannot be traced to what produced them.

**A rule could not run.** :class:`RuleExecutionError`, wrapping whatever the
rule raised, with the rule identifier in the context. Rules are not trusted to
be total: a validator that aborts the whole report because one rule met a shape
it did not expect is a validator that reports nothing exactly when the data is
most unusual.

**The dataset must not be consumed.** :class:`DatasetRejectedError`, raised by
:meth:`~aqrp.validation.report.ValidationReport.require_valid` and by nothing
else. It carries the findings that caused the refusal, so a caller that catches
it can report *why* rather than that something was wrong.

Every class derives from :class:`~aqrp.core.errors.PlatformError`, so each
carries a machine-readable ``code`` and JSON-serialisable ``context``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from aqrp.core.errors import PlatformError

if TYPE_CHECKING:
    from collections.abc import Sequence

    from aqrp.validation.findings import ValidationFinding

__all__ = [
    "DataValidationError",
    "DatasetRejectedError",
    "RuleExecutionError",
    "RuleRegistrationError",
    "ValidationConfigError",
]


class DataValidationError(PlatformError):
    """Base class for every failure originating in the validation engine."""


class ValidationConfigError(DataValidationError):
    """The validation configuration cannot be turned into a run.

    An unknown profile name, a non-positive threshold, a severity override
    naming a rule nothing registers, or an expected frequency that is not a
    timeframe. Raised at construction: a configuration is part of a report's
    identity, and one that cannot be resolved is a report that would claim to
    have checked something it did not.
    """


class RuleRegistrationError(DataValidationError):
    """The rule set is not a set of distinct, identified rules.

    Two rules claiming one identifier, or a rule that declares none. Raised
    rather than resolved by registration order, because a finding's identifier
    is how a downstream consumer decides what to do about it and two meanings
    for one identifier makes that decision unsound.
    """


class RuleExecutionError(DataValidationError):
    """A validation rule raised while checking a dataset.

    Carries the rule identifier and the original exception. The engine converts
    this into a finding rather than propagating it by default, so that one rule
    meeting an unexpected shape does not suppress the other fifty - but the
    exception type exists so a caller running under a strict profile can ask for
    the failure to be raised instead.
    """


class DatasetRejectedError(DataValidationError):
    """The dataset did not pass the gate and must not be consumed.

    Raised only by :meth:`~aqrp.validation.report.ValidationReport.require_valid`.
    The findings that caused the refusal are on the exception as well as in its
    context, because the caller that catches this is usually the one that has to
    explain the refusal to a person.

    Attributes:
        findings: The blocking findings, in report order.
    """

    def __init__(
        self,
        message: str,
        *,
        findings: Sequence[ValidationFinding] = (),
        context: dict[str, Any] | None = None,
    ) -> None:
        """Initialise the refusal.

        Args:
            message: Human-readable summary of why the dataset was refused.
            findings: The findings that blocked it, in report order.
            context: Structured detail; the blocking findings are added to it.
        """
        detail = dict(context or {})
        detail.setdefault("blocking_findings", [finding.describe() for finding in findings])
        super().__init__(message, context=detail)
        self.findings: tuple[ValidationFinding, ...] = tuple(findings)
