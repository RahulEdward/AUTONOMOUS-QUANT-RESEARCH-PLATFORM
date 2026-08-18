"""The verdict, and everything it was reached from.

A validation report is the artefact that travels with a dataset into an
experiment record. Four properties matter more than what it contains.

**Warnings are never hidden.** There is no "summary" mode that drops them and no
threshold below which they are omitted. A dataset that is usable *and* carried
six thousand absent bars is a different fact from a dataset that is simply
usable, and a report that collapses the two into ``VALID`` is a report that has
misled a reader in the most expensive direction.

**Leakage and anomalies have their own buckets.** A leakage finding among four
thousand weekend gaps has not been reported; an anomaly counted as an error has
been over-reported. Both are broken out on the report itself, so a consumer never
has to reconstruct the distinction from a category string.

**The gate is explicit and it fails closed.** Nothing continues past a fatal
finding by default. :meth:`ValidationReport.require_valid` raises
:class:`~aqrp.validation.errors.DatasetRejectedError` carrying the findings that
blocked, and the profile decides whether errors block as well - which is the
whole reason profiles exist.

**It is reproducible.** The identity, the ordering and the contents of two
reports over one dataset build under one configuration are identical. The
creation timestamp and the elapsed time are recorded as execution metadata, are
excluded from every fingerprint, and are the only fields that differ between two
such runs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from aqrp.utils.hashing import hash_value
from aqrp.validation.enums import FindingCategory, Severity, ValidationStatus
from aqrp.validation.errors import DatasetRejectedError
from aqrp.validation.findings import sort_findings

if TYPE_CHECKING:
    from collections.abc import Iterable

    from aqrp.validation.findings import ValidationFinding
    from aqrp.validation.identity import ValidationIdentity
    from aqrp.validation.rules import RuleSpec

__all__ = ["ExecutionMetadata", "ValidationReport"]


@dataclass(frozen=True, slots=True, kw_only=True)
class ExecutionMetadata:
    """When and how the run happened, and nothing the verdict depends on.

    Held separately from the report's substance and excluded from every
    fingerprint. A reader wants to know that a report is four months old; a cache
    and a comparison must not.

    Attributes:
        created_at: When the run finished, UTC.
        duration_ms: How long it took, in milliseconds.
        rows: How many rows were checked.
        row_start: First row of the window checked.
        row_stop: Last row of the window checked, exclusive.
        engine_version: The validation engine's version.
        platform_version: The platform's version.

    Example:
        >>> metadata = ExecutionMetadata(rows=100)
        >>> metadata.is_partial
        False
    """

    created_at: datetime = field(default_factory=lambda: datetime.now(tz=UTC))
    duration_ms: float = 0.0
    rows: int = 0
    row_start: int = 0
    row_stop: int = 0
    engine_version: str = ""
    platform_version: str = ""

    @property
    def is_partial(self) -> bool:
        """Return whether only part of the dataset was checked.

        Returns:
            ``True`` when the window checked was narrower than the dataset. A
            partial report is not a weaker whole-dataset report: rules that can
            only be answered over a whole dataset stood down, and the report
            records them as skipped.
        """
        return self.row_start != 0 or (bool(self.row_stop) and self.row_stop != self.rows)

    def describe(self) -> dict[str, Any]:
        """Return the metadata as a JSON-ready mapping.

        Returns:
            Every field, with the instant as an ISO string.
        """
        return {
            "created_at": self.created_at.isoformat(),
            "duration_ms": round(self.duration_ms, 3),
            "rows": self.rows,
            "row_start": self.row_start,
            "row_stop": self.row_stop,
            "partial": self.is_partial,
            "engine_version": self.engine_version,
            "platform_version": self.platform_version,
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class ValidationReport:
    """Everything one validation run found, and the verdict it implies.

    Attributes:
        identity: Which validation this was.
        config: The configuration, as a mapping.
        findings: Every finding, in the canonical order.
        executed_rules: The identifiers of the rules that ran, sorted.
        skipped_rules: Rule identifier to the reason it stood down. A skipped
            rule has confirmed nothing, and the distinction between "checked and
            sound" and "nobody could check" is preserved here rather than
            flattened into a pass.
        rule_specs: The specification of every rule that ran.
        blocking_severity: The severity at or above which
            :meth:`require_valid` refuses.
        execution: When and how the run happened. Excluded from every
            fingerprint.

    Example:
        >>> from aqrp.validation.identity import ValidationIdentity
        >>> report = ValidationReport(
        ...     identity=ValidationIdentity(
        ...         report_id="vr-1",
        ...         config_id="vc-1",
        ...         dataset_id="ds-1",
        ...         dataset_version="1.0.0+a",
        ...         profile="standard",
        ...         ruleset_fingerprint="r",
        ...     ),
        ... )
        >>> report.status
        <ValidationStatus.VALID: 'valid'>
        >>> report.is_valid
        True
    """

    identity: ValidationIdentity
    config: dict[str, Any] = field(default_factory=dict)
    findings: tuple[ValidationFinding, ...] = ()
    executed_rules: tuple[str, ...] = ()
    skipped_rules: dict[str, str] = field(default_factory=dict)
    rule_specs: tuple[RuleSpec, ...] = ()
    blocking_severity: Severity = Severity.FATAL
    execution: ExecutionMetadata = field(default_factory=ExecutionMetadata)

    def __post_init__(self) -> None:
        """Put the findings into the canonical order.

        Sorted here rather than by the caller, so that a report constructed by
        hand and a report produced by the engine order their findings the same
        way and therefore fingerprint the same way.
        """
        object.__setattr__(self, "findings", sort_findings(self.findings))

    @property
    def report_id(self) -> str:
        """Return the deterministic report identifier."""
        return self.identity.report_id

    @property
    def dataset_id(self) -> str:
        """Return the identifier of the dataset checked."""
        return self.identity.dataset_id

    @property
    def profile(self) -> str:
        """Return the name of the profile the run was held to."""
        return self.identity.profile

    def of_severity(self, severity: Severity) -> tuple[ValidationFinding, ...]:
        """Return every finding at one severity.

        Args:
            severity: The severity wanted.

        Returns:
            The matching findings, in report order.
        """
        return tuple(finding for finding in self.findings if finding.severity is severity)

    def at_least(self, severity: Severity) -> tuple[ValidationFinding, ...]:
        """Return every finding at or above one severity.

        Args:
            severity: The floor.

        Returns:
            The matching findings, in report order.
        """
        return tuple(finding for finding in self.findings if finding.severity >= severity)

    def of_category(self, category: FindingCategory) -> tuple[ValidationFinding, ...]:
        """Return every finding in one category.

        Args:
            category: The category wanted.

        Returns:
            The matching findings, in report order.
        """
        return tuple(finding for finding in self.findings if finding.category is category)

    def of_rule(self, rule_id: str) -> tuple[ValidationFinding, ...]:
        """Return every finding one rule produced.

        Args:
            rule_id: The rule's stable identifier.

        Returns:
            The matching findings, in report order.
        """
        return tuple(finding for finding in self.findings if finding.rule_id == rule_id)

    @property
    def warnings(self) -> tuple[ValidationFinding, ...]:
        """Return every warning."""
        return self.of_severity(Severity.WARNING)

    @property
    def errors(self) -> tuple[ValidationFinding, ...]:
        """Return every error."""
        return self.of_severity(Severity.ERROR)

    @property
    def fatals(self) -> tuple[ValidationFinding, ...]:
        """Return every fatal finding."""
        return self.of_severity(Severity.FATAL)

    @property
    def leakage(self) -> tuple[ValidationFinding, ...]:
        """Return every leakage finding, whatever its severity.

        Returns:
            The findings in the ``DATA_LEAKAGE`` category. Broken out because a
            leakage finding buried among thousands of gap findings has not been
            reported, and because it is the one class of defect no downstream
            measurement can detect.
        """
        return self.of_category(FindingCategory.DATA_LEAKAGE)

    @property
    def anomalies(self) -> tuple[ValidationFinding, ...]:
        """Return every anomaly finding.

        Returns:
            The findings in the ``ANOMALY`` category. Broken out for the
            opposite reason to leakage: an anomaly is evidence and not a verdict,
            and counting one among the errors would refuse the sessions a study
            most wants.
        """
        return self.of_category(FindingCategory.ANOMALY)

    @property
    def counts(self) -> dict[str, int]:
        """Return how many findings there are at each severity.

        Returns:
            Severity value to count, including zeroes, so that a consumer reading
            the mapping never has to distinguish "none" from "absent".
        """
        return {
            severity.value: len(self.of_severity(severity))
            for severity in Severity
            if severity is not Severity.PASS
        } | {Severity.PASS.value: len(self.of_severity(Severity.PASS))}

    @property
    def passed_rules(self) -> tuple[str, ...]:
        """Return the rules that ran and produced no finding above a pass.

        Returns:
            The identifiers, sorted. A rule that produced only a ``PASS`` finding
            - the missing-data rule accounting for explained holes, for instance
            - counts as passed: it ran and the condition held.
        """
        failed = {finding.rule_id for finding in self.findings if finding.severity.is_failure}
        warned = {
            finding.rule_id for finding in self.findings if finding.severity is Severity.WARNING
        }
        return tuple(rule for rule in self.executed_rules if rule not in failed | warned)

    @property
    def status(self) -> ValidationStatus:
        """Return the overall verdict.

        Returns:
            ``INVALID`` when any error or fatal finding is present,
            ``VALID_WITH_WARNINGS`` when there is at least one warning, and
            ``VALID`` otherwise.
        """
        if any(finding.severity.is_failure for finding in self.findings):
            return ValidationStatus.INVALID
        if any(finding.severity is Severity.WARNING for finding in self.findings):
            return ValidationStatus.VALID_WITH_WARNINGS
        return ValidationStatus.VALID

    @property
    def is_valid(self) -> bool:
        """Return whether the dataset may be consumed under this profile.

        Returns:
            ``True`` when no finding reaches the profile's blocking severity.
            Distinct from :attr:`status`: a report can be ``INVALID`` under a
            permissive profile whose gate blocks only on fatals, and the two
            questions - "is anything wrong?" and "may I proceed?" - deserve
            separate answers.
        """
        return not self.blocking()

    def blocking(self) -> tuple[ValidationFinding, ...]:
        """Return the findings that stop the dataset being consumed.

        Returns:
            Every finding at or above the profile's blocking severity, in report
            order.
        """
        return self.at_least(self.blocking_severity)

    def require_valid(self) -> ValidationReport:
        """Refuse to continue when the dataset did not pass the gate.

        Returns:
            The report itself, so that a caller can write
            ``validate(dataset).require_valid()`` and carry on with the record in
            hand.

        Raises:
            DatasetRejectedError: If any finding reaches the profile's blocking
                severity. The blocking findings are on the exception, because the
                caller that catches this is usually the one that has to explain
                the refusal to a person.
        """
        blocking = self.blocking()
        if not blocking:
            return self
        message = "the dataset did not pass validation and must not be consumed"
        raise DatasetRejectedError(
            message,
            findings=blocking,
            context={
                "report_id": self.report_id,
                "dataset_id": self.identity.dataset_id,
                "dataset_version": self.identity.dataset_version,
                "profile": self.profile,
                "status": self.status.value,
                "blocking_severity": self.blocking_severity.value,
                "blocking": len(blocking),
            },
        )

    def merged(self, other: ValidationReport) -> ValidationReport:
        """Return a report holding both reports' findings.

        Args:
            other: The report to fold in. Must describe the same dataset build
                under the same configuration.

        Returns:
            A new report carrying the union of the findings and of the executed
            rules, keeping this report's identity. The seam a future incremental
            validation is built on: a run over rows 0-999 and a run over rows
            1000-1999 combine into one answer about both.

        Raises:
            DatasetRejectedError: Never. Merging does not evaluate the gate; a caller
                wanting the verdict calls :meth:`require_valid` on the result.
        """
        return ValidationReport(
            identity=self.identity,
            config=dict(self.config),
            findings=(*self.findings, *other.findings),
            executed_rules=tuple(sorted(set(self.executed_rules) | set(other.executed_rules))),
            skipped_rules={**other.skipped_rules, **self.skipped_rules},
            rule_specs=self.rule_specs or other.rule_specs,
            blocking_severity=self.blocking_severity,
            execution=self.execution,
        )

    def fingerprint(self) -> str:
        """Return a content digest of the report's substance.

        Returns:
            A hex digest over the identity, the configuration, every finding and
            the rules that ran and stood down. The execution metadata is excluded,
            so two runs over one dataset build under one configuration fingerprint
            identically however far apart they were made.
        """
        return hash_value(
            {
                "identity": self.identity.describe(),
                "config": self.config,
                "findings": [finding.describe() for finding in self.findings],
                "executed_rules": list(self.executed_rules),
                "skipped_rules": dict(sorted(self.skipped_rules.items())),
                "blocking_severity": self.blocking_severity.value,
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the report as a JSON-ready mapping.

        Returns:
            The identity, the verdict, the counts, the buckets, the rules and
            every finding. The form the CLI emits under ``--json`` and the form a
            record stores.
        """
        return {
            "identity": self.identity.describe(),
            "status": self.status.value,
            "is_valid": self.is_valid,
            "profile": self.profile,
            "blocking_severity": self.blocking_severity.value,
            "counts": self.counts,
            "totals": {
                "rules_executed": len(self.executed_rules),
                "rules_passed": len(self.passed_rules),
                "rules_skipped": len(self.skipped_rules),
                "findings": len(self.findings),
                "leakage": len(self.leakage),
                "anomalies": len(self.anomalies),
                "blocking": len(self.blocking()),
            },
            "executed_rules": list(self.executed_rules),
            "passed_rules": list(self.passed_rules),
            "skipped_rules": dict(sorted(self.skipped_rules.items())),
            "findings": [finding.describe() for finding in self.findings],
            "config": self.config,
            "rules": [spec.describe() for spec in self.rule_specs],
            "execution": self.execution.describe(),
            "fingerprint": self.fingerprint(),
        }

    def lines(self, *, limit: int = 40) -> list[str]:
        """Return the report as human-readable lines.

        Args:
            limit: How many findings to render. The counts above them are always
                complete, so a truncated rendering never understates the problem.

        Returns:
            A header, the counts, and one line per finding.
        """
        head = [
            f"{self.identity}",
            (
                f"  {self.status.value.upper()} - "
                f"{len(self.executed_rules)} rule(s) run, "
                f"{len(self.passed_rules)} passed, "
                f"{len(self.skipped_rules)} skipped"
            ),
            (
                f"  {len(self.fatals)} fatal, {len(self.errors)} error, "
                f"{len(self.warnings)} warning, {len(self.leakage)} leakage, "
                f"{len(self.anomalies)} anomaly"
            ),
        ]
        shown = [f"  {finding}" for finding in self.findings[:limit]]
        if len(self.findings) > limit:
            shown.append(f"  ... and {len(self.findings) - limit} more finding(s)")
        return head + (shown or ["  no findings"])

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return (
            f"{self.report_id}: {self.status.value} "
            f"({len(self.findings)} finding(s), profile {self.profile})"
        )


def combine(reports: Iterable[ValidationReport]) -> ValidationReport | None:
    """Return one report holding every supplied report's findings.

    Args:
        reports: The reports to fold together, in any order.

    Returns:
        The combined report, or ``None`` when nothing was supplied. The identity
        and the execution metadata are the first report's; the findings and the
        rule sets are the union. Intended for a caller that validated a dataset in
        ranges and wants one answer about the whole of it.
    """
    combined: ValidationReport | None = None
    for report in reports:
        combined = report if combined is None else combined.merged(report)
    return combined
