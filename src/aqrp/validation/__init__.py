"""Module 018 - Data validation and quality engine.

The quality-control layer between a built dataset and everything that would
compute on it. It answers one question, and refuses the rest::

    from aqrp.validation import DatasetValidator, ProfileName

    report = DatasetValidator(ProfileName.RESEARCH).validate(dataset)

    report.status  # VALID / VALID_WITH_WARNINGS / INVALID
    report.leakage  # the findings nothing downstream could detect
    report.anomalies  # evidence, never a verdict
    report.require_valid()  # or refuse to continue

**Can this dataset be trusted for the intended research purpose?** That is the
whole scope. This package does not decide whether a strategy is profitable, does
not search for a strategy or a dataset, does not optimise anything and does not
repair anything. A validator that could see a backtest result could be tuned
against one, and a validator tuned against a P&L is a validator that certifies
whatever made money.

Six properties hold everywhere in the package.

**A finding is a typed record, not a sentence.** Every finding carries a stable
rule identifier, a severity, a category, the dataset's identity, the instrument
and column it concerns, the rows and instants it was found at, the condition that
was required and the value that failed it. A report is therefore something a
scheduler can branch on, not only something a person can read.

**Severity and category are separate axes.** "Show me every leakage finding
whatever its severity" and "show me every fatal whatever its kind" are both
questions a report must answer, and one field cannot answer both. ``DATA_LEAKAGE``
and ``ANOMALY`` are broken out on the report itself, for opposite reasons: a
leakage finding buried among four thousand weekend gaps has not been reported,
and an anomaly counted among the errors has been over-reported.

**An anomaly is not proof of bad data.** A twelve-sigma return is what an index
does when a war starts. Every distribution-based rule reports under ``ANOMALY``,
at a warning, with a confidence below 1.0 and with its threshold in the finding -
so a reader can disagree with the rule as well as with the data.

**A hole is classified before it is counted.** Expected, suspicious or invalid,
decided against the calendar the dataset declared. With no declared market
nothing is expected, because inventing a calendar to make the report quieter
would invent the very fact the report exists to state.

**Nothing is corrected.** Not sorted, not de-duplicated, not repaired, not cast,
not filled. A correction is an explicit transformation with an audit trail -
Module 007's cleaning pipeline - and a validator that silently sorted a series
would produce a dataset that passed and a manifest that no longer described the
file it was built from.

**A run is reproducible and the gate fails closed.** The same dataset build and
the same configuration produce the same report identifier, the same findings in
the same order and the same fingerprint; the creation time is metadata and
reaches neither. Nothing continues past a fatal finding by default, and
:meth:`~aqrp.validation.report.ValidationReport.require_valid` is the explicit
gate that says so.

Boundary
    Layer: **application**. Depends on the kernel, utilities, the domain,
    configuration, observability, and - inside its own layer - on
    :mod:`aqrp.datasets`, :mod:`aqrp.sessions`, :mod:`aqrp.instruments`,
    :mod:`aqrp.features`, :mod:`aqrp.indicators` and :mod:`aqrp.quality`. It may
    not import the evaluation layers below it - the engine, the cost models, the
    portfolio and the strategy framework - nor any research module above it.
    Declared in ``architecture.yaml`` under ``boundaries:`` and recorded in
    `ADR-0026 <../../../docs/adr/0026-data-validation-is-module-018.md>`_.

Submodules:
    cache: Reports, keyed so one dataset's verdict never serves another.
    checks: The rule families - one module per thing a rule reads.
    config: What a run was asked to check, as one recordable value.
    engine: Select, run, grade, assemble.
    enums: The closed vocabularies a finding is described with.
    errors: The typed failures.
    findings: What a rule discovered, and the canonical ordering.
    identity: Which validation this was, derived from its inputs alone.
    profiles: The named policies - minimal, standard, research, backtest, strict.
    report: The verdict, the buckets, and the gate.
    rules: The rule contract and the registry.
    settings: The thresholds and the missing-data expectation.
"""

from __future__ import annotations

from aqrp.validation.cache import (
    DEFAULT_CACHE_ENTRIES,
    CacheStatistics,
    ValidationCache,
    cache_key,
)
from aqrp.validation.checks import all_rules, default_registry
from aqrp.validation.config import ValidationConfig, resolve_config
from aqrp.validation.engine import (
    DatasetValidator,
    validate_dataset,
    validate_schema,
)
from aqrp.validation.enums import (
    FindingCategory,
    MissingKind,
    ProfileName,
    RuleScope,
    Severity,
    ValidationStatus,
)
from aqrp.validation.errors import (
    DatasetRejectedError,
    DataValidationError,
    RuleExecutionError,
    RuleRegistrationError,
    ValidationConfigError,
)
from aqrp.validation.findings import (
    MAX_OCCURRENCES,
    ValidationFinding,
    finding_sort_key,
    sort_findings,
)
from aqrp.validation.identity import (
    VALIDATION_ENGINE_VERSION,
    ValidationIdentity,
    derive_identity,
)
from aqrp.validation.profiles import PROFILES, ValidationProfile, get_profile, profile_names
from aqrp.validation.report import ExecutionMetadata, ValidationReport, combine
from aqrp.validation.rules import (
    RULESET_VERSION,
    RuleContext,
    RuleRegistry,
    RuleSpec,
    ValidationRule,
)
from aqrp.validation.settings import MissingDataExpectation, Thresholds

__all__ = [
    "DEFAULT_CACHE_ENTRIES",
    "MAX_OCCURRENCES",
    "PROFILES",
    "RULESET_VERSION",
    "VALIDATION_ENGINE_VERSION",
    "CacheStatistics",
    "DataValidationError",
    "DatasetRejectedError",
    "DatasetValidator",
    "ExecutionMetadata",
    "FindingCategory",
    "MissingDataExpectation",
    "MissingKind",
    "ProfileName",
    "RuleContext",
    "RuleExecutionError",
    "RuleRegistrationError",
    "RuleRegistry",
    "RuleScope",
    "RuleSpec",
    "Severity",
    "Thresholds",
    "ValidationCache",
    "ValidationConfig",
    "ValidationConfigError",
    "ValidationFinding",
    "ValidationIdentity",
    "ValidationProfile",
    "ValidationReport",
    "ValidationRule",
    "ValidationStatus",
    "all_rules",
    "cache_key",
    "combine",
    "default_registry",
    "derive_identity",
    "finding_sort_key",
    "get_profile",
    "profile_names",
    "resolve_config",
    "sort_findings",
    "validate_dataset",
    "validate_schema",
]
