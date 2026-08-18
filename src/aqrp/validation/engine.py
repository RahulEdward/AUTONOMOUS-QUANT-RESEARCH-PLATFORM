"""The validator: select rules, run them, and produce one reproducible verdict.

Everything difficult about this package is in the rules and in the report. The
engine is deliberately small, and what it does is exactly four things.

**Select.** The configuration and the profile decide which of the registered
rules run. Selection is by identifier order, so the set and the sequence are
properties of the registry's contents rather than of what a process happened to
import.

**Run, without trusting.** A rule that raises is converted into a finding naming
the rule and the exception rather than aborting the run - because one rule
meeting a shape it did not expect must not suppress the other fifty, and the
datasets where that happens are precisely the unusual ones. A caller that would
rather fail than under-report sets ``raise_on_rule_error``.

**Apply the policy in one place.** Profile promotions and caller overrides are
applied to the findings after collection, so no rule contains a copy of the
severity policy and no rule has to know what profile it is running under.

**Produce an identity that does not depend on when it ran.** Two validations of
one dataset build under one configuration produce the same identifier, the same
findings in the same order, and the same fingerprint. The creation time and the
elapsed milliseconds are recorded as execution metadata and reach neither.

There is no rule here that searches, ranks or optimises anything. This package
decides whether data can be trusted; it never decides whether a strategy is any
good, and it never chooses a dataset. That boundary is declared in
``architecture.yaml`` and enforced by the architecture checker.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from aqrp.__about__ import __version__
from aqrp.validation.checks import default_registry
from aqrp.validation.config import ValidationConfig, resolve_config
from aqrp.validation.enums import ProfileName, Severity
from aqrp.validation.errors import RuleExecutionError
from aqrp.validation.findings import ValidationFinding
from aqrp.validation.identity import VALIDATION_ENGINE_VERSION, derive_identity
from aqrp.validation.report import ExecutionMetadata, ValidationReport
from aqrp.validation.rules import RuleContext, RuleRegistry

if TYPE_CHECKING:
    from datetime import datetime

    from aqrp.datasets.dataset import Dataset
    from aqrp.validation.cache import ValidationCache
    from aqrp.validation.enums import FindingCategory
    from aqrp.validation.rules import ValidationRule

__all__ = [
    "DatasetValidator",
    "validate_dataset",
    "validate_schema",
]


class DatasetValidator:
    """Runs a rule set over a dataset and produces one report.

    Example:
        >>> validator = DatasetValidator("standard")
        >>> validator.config.profile.name
        'standard'
        >>> len(validator.registry) > 0
        True
    """

    def __init__(
        self,
        config: ValidationConfig | str | ProfileName | None = None,
        *,
        registry: RuleRegistry | None = None,
        cache: ValidationCache | None = None,
    ) -> None:
        """Build a validator.

        Args:
            config: A configuration, a profile name, or ``None`` for the standard
                profile.
            registry: The rules to draw on; every rule the package ships when
                omitted. Passed in rather than discovered, so that a caller's own
                rule cannot change what another caller in the same process
                checks.
            cache: An optional report cache. Not global and not created by
                default: a cache a caller did not ask for is a cache whose
                contents depend on execution order.

        Raises:
            ValidationConfigError: If the profile name is unknown.
        """
        self.config: ValidationConfig = resolve_config(config)
        self.registry: RuleRegistry = registry if registry is not None else default_registry()
        self.cache = cache

    def selected_rules(self) -> tuple[ValidationRule, ...]:
        """Return the rules this validator's configuration runs.

        Returns:
            The enabled rules, in identifier order.
        """
        return self.registry.selected(self.config)

    def validate(self, dataset: Dataset) -> ValidationReport:
        """Validate a whole dataset.

        Args:
            dataset: The dataset to check.

        Returns:
            The report. Served from the cache when one was supplied and the
            dataset, the configuration and the rule set are all unchanged.

        Raises:
            RuleExecutionError: If a rule raises and ``raise_on_rule_error`` is
                set on the configuration.
        """
        return self._run(dataset, row_start=0, row_stop=len(dataset), scope="")

    def validate_range(
        self,
        dataset: Dataset,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> ValidationReport:
        """Validate part of a dataset.

        Args:
            dataset: The dataset to check.
            start: Inclusive lower bound; the dataset's own start when omitted.
            end: Exclusive upper bound; the dataset's own end when omitted.

        Returns:
            A report over the rows inside the range. Rules that can only be
            answered over a whole dataset - the split rules, the warm-up account,
            the manifest agreement - stand down and are recorded as skipped, so a
            partial report is never mistaken for a complete one. The range is
            part of the report's identity for the same reason.

        Raises:
            RuleExecutionError: If a rule raises and ``raise_on_rule_error`` is
                set on the configuration.
        """
        row_start, row_stop = _rows_for(dataset, start, end)
        scope = "" if (row_start, row_stop) == (0, len(dataset)) else f"{row_start}:{row_stop}"
        return self._run(dataset, row_start=row_start, row_stop=row_stop, scope=scope)

    def _run(
        self,
        dataset: Dataset,
        *,
        row_start: int,
        row_stop: int,
        scope: str,
    ) -> ValidationReport:
        """Select, execute and assemble.

        Args:
            dataset: The dataset to check.
            row_start: First row of the window, inclusive.
            row_stop: Last row of the window, exclusive.
            scope: The window's description for the identity, empty for a whole
                dataset.

        Returns:
            The report.

        Raises:
            RuleExecutionError: If a rule raises and ``raise_on_rule_error`` is
                set on the configuration.
        """
        from aqrp.validation.cache import cache_key  # noqa: PLC0415 - optional dependency

        ruleset = self.registry.fingerprint()
        key = cache_key(dataset.identity, self.config, ruleset, scope=scope)
        if self.cache is not None:
            cached = self.cache.get(key)
            if cached is not None:
                return cached

        began = time.perf_counter()
        context = RuleContext(
            dataset=dataset,
            config=self.config,
            row_start=row_start,
            row_stop=row_stop,
        )
        rules = self.selected_rules()
        findings: list[ValidationFinding] = []
        executed: list[str] = []
        skipped: dict[str, str] = {}

        for rule in rules:
            if not self._applies(rule, context, skipped):
                continue
            executed.append(rule.rule_id)
            findings.extend(self._execute(rule, context))

        report = ValidationReport(
            identity=derive_identity(dataset.identity, self.config, ruleset, scope=scope),
            config=self.config.describe(),
            findings=tuple(
                self._graded(finding).located(
                    dataset_id=dataset.identity.dataset_id,
                    dataset_version=dataset.identity.dataset_version,
                )
                for finding in findings
            ),
            executed_rules=tuple(sorted(executed)),
            skipped_rules=skipped,
            rule_specs=tuple(rule.spec() for rule in rules),
            blocking_severity=self.config.profile.blocking_severity,
            execution=ExecutionMetadata(
                duration_ms=(time.perf_counter() - began) * 1000.0,
                rows=len(dataset),
                row_start=row_start,
                row_stop=row_stop,
                engine_version=VALIDATION_ENGINE_VERSION,
                platform_version=__version__,
            ),
        )
        if self.cache is not None:
            self.cache.put(key, report)
        return report

    def _applies(
        self,
        rule: ValidationRule,
        context: RuleContext,
        skipped: dict[str, str],
    ) -> bool:
        """Return whether a rule can run, recording why when it cannot.

        Args:
            rule: The rule.
            context: The dataset and the configuration.
            skipped: The mapping to record a stand-down in.

        Returns:
            ``True`` when the rule should run. A rule whose ``applies`` raises is
            recorded as skipped rather than run: a rule that cannot decide
            whether it can run certainly cannot run.
        """
        try:
            if rule.applies(context):
                return True
            skipped[rule.rule_id] = "the rule reported that it could not judge this dataset"
        except Exception as error:  # noqa: BLE001 - a rule is not trusted to be total
            skipped[rule.rule_id] = f"the rule failed while deciding whether to run: {error}"
        return False

    def _execute(self, rule: ValidationRule, context: RuleContext) -> list[ValidationFinding]:
        """Run one rule, converting a failure into a finding.

        Args:
            rule: The rule to run.
            context: The dataset and the configuration.

        Returns:
            The rule's findings, capped at the configured occurrence limit, or a
            single finding describing the failure when the rule raised.

        Raises:
            RuleExecutionError: If the rule raises and ``raise_on_rule_error`` is
                set on the configuration.
        """
        try:
            produced = list(rule.check(context))
        except Exception as error:
            if self.config.raise_on_rule_error:
                message = "a validation rule failed while checking a dataset"
                raise RuleExecutionError(
                    message,
                    context={"rule_id": rule.rule_id, "error": str(error)},
                    cause=error,
                ) from error
            return [
                ValidationFinding(
                    rule_id=rule.rule_id,
                    severity=Severity.ERROR,
                    category=rule.category,
                    message="a validation rule failed while checking this dataset",
                    expected="the rule completes",
                    observed=f"{type(error).__name__}: {error}",
                    metadata={"rule_id": rule.rule_id, "error_type": type(error).__name__},
                )
            ]
        limit = self.config.max_occurrences
        return [
            finding if len(finding.rows) <= limit else _truncated(finding, limit)
            for finding in produced
        ]

    def _graded(self, finding: ValidationFinding) -> ValidationFinding:
        """Return a finding at the severity the configuration gives it.

        Args:
            finding: The finding as the rule produced it.

        Returns:
            The finding, promoted by the profile and then overridden by the
            caller where one names its rule. Applied here rather than inside each
            rule so the severity policy exists once.
        """
        category: FindingCategory = finding.category
        return finding.with_severity(
            self.config.severity_for(finding.rule_id, category, finding.severity)
        )


def _truncated(finding: ValidationFinding, limit: int) -> ValidationFinding:
    """Return a finding retaining no more than the configured positions.

    Args:
        finding: The finding.
        limit: How many row positions to keep.

    Returns:
        The finding with its row list cut. The occurrence *count* is untouched,
        because it is what a reader acts on and truncating it would understate
        the problem.
    """
    return ValidationFinding(
        rule_id=finding.rule_id,
        severity=finding.severity,
        category=finding.category,
        message=finding.message,
        dataset_id=finding.dataset_id,
        dataset_version=finding.dataset_version,
        instrument=finding.instrument,
        column=finding.column,
        expected=finding.expected,
        observed=finding.observed,
        occurrences=finding.occurrences,
        rows=finding.rows[:limit],
        start=finding.start,
        end=finding.end,
        missing_kind=finding.missing_kind,
        confidence=finding.confidence,
        metadata=dict(finding.metadata),
    )


def _rows_for(
    dataset: Dataset,
    start: datetime | None,
    end: datetime | None,
) -> tuple[int, int]:
    """Return the row window a pair of instants selects.

    Args:
        dataset: The dataset.
        start: Inclusive lower bound, or ``None`` for the dataset's own start.
        end: Exclusive upper bound, or ``None`` for the dataset's own end.

    Returns:
        The first and last row, the second exclusive. Resolved by binary search
        over the dataset's own instants, which is why the timestamps must be
        sorted - and why a dataset whose ordering rule fails should be corrected
        before a range is validated.
    """
    import numpy as np  # noqa: PLC0415 - only this function needs it

    stamps = dataset.timestamps
    rows = int(stamps.shape[0])
    first = (
        0
        if start is None
        else int(
            np.searchsorted(stamps, np.datetime64(start.replace(tzinfo=None), "ns"), side="left")
        )
    )
    last = (
        rows
        if end is None
        else int(
            np.searchsorted(stamps, np.datetime64(end.replace(tzinfo=None), "ns"), side="left")
        )
    )
    first = max(0, min(first, rows))
    last = max(first, min(last, rows))
    return (first, last)


def validate_dataset(
    dataset: Dataset,
    profile: ValidationConfig | str | ProfileName | None = None,
    *,
    registry: RuleRegistry | None = None,
    cache: ValidationCache | None = None,
) -> ValidationReport:
    """Validate a dataset under one profile.

    Args:
        dataset: The dataset to check.
        profile: A configuration, a profile name, or ``None`` for the standard
            profile.
        registry: The rules to draw on; every rule the package ships when
            omitted.
        cache: An optional report cache.

    Returns:
        The report. Call
        :meth:`~aqrp.validation.report.ValidationReport.require_valid` on it to
        turn the verdict into a gate.

    Raises:
        ValidationConfigError: If the profile name is unknown.
        RuleExecutionError: If a rule raises and ``raise_on_rule_error`` is set.
    """
    return DatasetValidator(profile, registry=registry, cache=cache).validate(dataset)


def validate_schema(
    dataset: Dataset,
    profile: ValidationConfig | str | ProfileName | None = None,
) -> ValidationReport:
    """Validate only what can be checked without reading a value.

    Args:
        dataset: The dataset to check.
        profile: A configuration, a profile name, or ``None`` for the standard
            profile.

    Returns:
        A report covering the schema and metadata scopes only. Every rule that
        would read an array is disabled by name and recorded in the
        configuration, so the report says which checks were not run rather than
        implying they passed.

    Raises:
        ValidationConfigError: If the profile name is unknown.
    """
    registry = default_registry()
    resolved = resolve_config(profile)
    value_rules = tuple(
        rule.rule_id
        for rule in registry.ordered()
        if rule.scope.value in {"values", "timeline", "instrument", "split"}
    )
    narrowed = resolved.with_overrides(
        disabled_rules=tuple(sorted(set(resolved.disabled_rules) | set(value_rules)))
    )
    return DatasetValidator(narrowed, registry=registry).validate(dataset)
