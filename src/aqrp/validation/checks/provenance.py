"""Provenance and reproducibility rules: would this rebuild identically?

A dataset's numbers are only half of what a study records. The other half is the
account of what produced them - the specification, the schema, the source and its
revision, the engine version, the version of every indicator convention read. A
result whose dataset cannot be rebuilt is a result nobody can check, including
the person who produced it.

These rules are cheap, read no array, and are the ones most worth running on a
dataset that is about to be published.

**Identity must be complete and must describe this dataset.** A manifest whose
identity disagrees with the dataset's own is a record of a different build, and
it will be the record a reviewer reads.

**The schema digest must still match the schema.** The digest is what stops a
cached dataset built under one feature set from being served to a study that
asked for another. A digest that no longer matches means something changed the
columns after the identity was derived.

**An unpinned source is a warning, not an error.** A source with no revision
produces a key that is stable across restatements, which is a property of that
source rather than a fault - but it is the property that decides whether "the
same dataset" means anything, so it is stated rather than assumed.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from aqrp.datasets.identity import DATASET_ENGINE_VERSION
from aqrp.validation.enums import FindingCategory, RuleScope, Severity
from aqrp.validation.rules import ValidationRule

if TYPE_CHECKING:
    from aqrp.validation.findings import ValidationFinding
    from aqrp.validation.rules import RuleContext

__all__ = [
    "ContentDigestRule",
    "EngineVersionRule",
    "IdentityCompleteRule",
    "ManifestAgreementRule",
    "SchemaDigestRule",
    "SourcePinnedRule",
    "provenance_rules",
]


class IdentityCompleteRule(ValidationRule):
    """A dataset must carry a complete identity."""

    rule_id = "PROVENANCE.IDENTITY_INCOMPLETE"
    name = "dataset identity incomplete"
    description = (
        "Every field of the dataset's identity must be populated: the identifier, the "
        "version, and the four digests. An empty digest is a dataset that cannot be "
        "compared with any other, and the comparison is the whole point of having one."
    )
    category = FindingCategory.PROVENANCE
    severity = Severity.ERROR
    scope = RuleScope.METADATA

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report identity fields that are empty.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding naming every empty field, or nothing when all are set.
        """
        described = context.dataset.identity.describe()
        empty = sorted(key for key, value in described.items() if not str(value or "").strip())
        if not empty:
            return []
        return [
            self.finding(
                context,
                message="the dataset's identity holds empty fields",
                expected="every identity field is populated",
                observed=empty,
                occurrences=len(empty),
                metadata={"empty_fields": empty},
            )
        ]


class ManifestAgreementRule(ValidationRule):
    """The manifest must describe the dataset it travels with."""

    rule_id = "PROVENANCE.MANIFEST_MISMATCH"
    name = "manifest describes a different build"
    description = (
        "The manifest's identity and row count must match the dataset's own. A manifest "
        "recording a different build is the artefact a reviewer will read, and it will "
        "describe a dataset that is not the one the result was computed on."
    )
    category = FindingCategory.PROVENANCE
    severity = Severity.ERROR
    scope = RuleScope.METADATA

    def applies(self, context: RuleContext) -> bool:
        """Return whether the whole dataset is under validation.

        Args:
            context: The dataset and the configuration.

        Returns:
            ``True`` for a full-range run. The manifest's row count describes the
            whole dataset, so comparing it with a window's would always disagree.
        """
        return context.is_full_range

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report a manifest whose identity or row count disagrees.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding per disagreement.
        """
        dataset = context.dataset
        manifest = dataset.manifest
        findings: list[ValidationFinding] = []
        differences = manifest.identity.differences(dataset.identity)
        if differences:
            findings.append(
                self.finding(
                    context,
                    message="the manifest's identity disagrees with the dataset's",
                    expected="the manifest records this build's identity",
                    observed=list(differences),
                    metadata={"differing_fields": list(differences)},
                )
            )
        if manifest.rows != len(dataset):
            findings.append(
                self.finding(
                    context,
                    message="the manifest's row count disagrees with the dataset's",
                    expected=f"rows == {len(dataset)}",
                    observed=manifest.rows,
                    metadata={"manifest_rows": manifest.rows, "dataset_rows": len(dataset)},
                )
            )
        return findings


class SchemaDigestRule(ValidationRule):
    """The recorded schema digest must still describe the schema."""

    rule_id = "REPRODUCIBILITY.SCHEMA_DIGEST"
    name = "schema digest no longer matches"
    description = (
        "The schema's content digest must equal the one recorded in the identity. A "
        "mismatch means a column was renamed, reordered, added or re-parameterised after "
        "the identity was derived - and the digest is what stops a cache serving one "
        "feature set to a study that asked for another."
    )
    category = FindingCategory.REPRODUCIBILITY
    severity = Severity.ERROR
    scope = RuleScope.METADATA

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report a schema whose digest no longer matches the recorded one.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding when the two digests differ.
        """
        recorded = context.dataset.identity.schema_fingerprint
        current = context.dataset.schema.fingerprint()
        if not recorded or recorded == current:
            return []
        return [
            self.finding(
                context,
                message="the schema's digest no longer matches the one recorded in the identity",
                expected=f"schema fingerprint == {recorded}",
                observed=current,
                metadata={"recorded": recorded, "current": current},
            )
        ]


class ContentDigestRule(ValidationRule):
    """The recorded content digest must still describe the aligned panel."""

    rule_id = "REPRODUCIBILITY.CONTENT_DIGEST"
    name = "content digest no longer matches"
    description = (
        "Where the dataset retained its aligned panel, the panel's digest must equal the "
        "content fingerprint in the identity. A mismatch means the numbers changed after "
        "the build recorded what they were."
    )
    category = FindingCategory.REPRODUCIBILITY
    severity = Severity.ERROR
    scope = RuleScope.METADATA

    def applies(self, context: RuleContext) -> bool:
        """Return whether the panel was retained and the whole dataset is checked.

        Args:
            context: The dataset and the configuration.

        Returns:
            ``True`` when a panel is present. A dataset built without retaining
            one is skipped rather than passed: the digest is uncheckable, not
            confirmed.
        """
        return context.is_full_range and context.dataset.panel is not None

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report an aligned panel whose digest no longer matches.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding when the two digests differ.
        """
        panel = context.dataset.panel
        recorded = context.dataset.identity.content_fingerprint
        if panel is None or not recorded:
            return []
        current = panel.fingerprint()
        if recorded == current:
            return []
        return [
            self.finding(
                context,
                message="the aligned panel's digest no longer matches the recorded content",
                expected=f"content fingerprint == {recorded}",
                observed=current,
                metadata={"recorded": recorded, "current": current},
            )
        ]


class SourcePinnedRule(ValidationRule):
    """A source with no revision cannot detect a restatement."""

    rule_id = "REPRODUCIBILITY.SOURCE_UNPINNED"
    name = "source is not pinned"
    description = (
        "The source's identity should carry a revision. Without one, a vendor restating "
        "six months of history produces the same source fingerprint, the same cache key "
        "and a different dataset - and nothing anywhere records that anything changed."
    )
    category = FindingCategory.REPRODUCIBILITY
    severity = Severity.WARNING
    scope = RuleScope.METADATA

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report a source identity with no revision.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding when the source is not pinned.
        """
        source = context.dataset.spec.source
        if getattr(source, "is_pinned", False):
            return []
        return [
            self.finding(
                context,
                message="the dataset's source records no revision",
                expected="a source identity carrying a revision",
                observed=source.describe(),
                confidence=0.9,
                metadata={"source": source.describe()},
            )
        ]


class EngineVersionRule(ValidationRule):
    """A dataset built by a different engine is not byte-comparable with this one."""

    rule_id = "REPRODUCIBILITY.ENGINE_VERSION"
    name = "built by a different dataset engine"
    description = (
        "The dataset engine version recorded in the manifest should match the engine "
        "installed now. A change to the alignment rules, the warm-up accounting or the "
        "missing-data application changes what a build produces, and the version is what "
        "says so before anybody compares two numbers."
    )
    category = FindingCategory.REPRODUCIBILITY
    severity = Severity.WARNING
    scope = RuleScope.METADATA

    def check(self, context: RuleContext) -> list[ValidationFinding]:
        """Report a manifest recording a different engine version.

        Args:
            context: The dataset and the configuration.

        Returns:
            One finding when the versions differ.
        """
        recorded = context.dataset.manifest.engine_version
        if not recorded or recorded == DATASET_ENGINE_VERSION:
            return []
        return [
            self.finding(
                context,
                message="the dataset was built by a different version of the dataset engine",
                expected=f"engine version {DATASET_ENGINE_VERSION}",
                observed=recorded,
                confidence=0.9,
                metadata={"recorded": recorded, "installed": DATASET_ENGINE_VERSION},
            )
        ]


def provenance_rules() -> tuple[ValidationRule, ...]:
    """Return one instance of every provenance and reproducibility rule.

    Returns:
        The rules, in declaration order.
    """
    return (
        IdentityCompleteRule(),
        ManifestAgreementRule(),
        SchemaDigestRule(),
        ContentDigestRule(),
        SourcePinnedRule(),
        EngineVersionRule(),
    )
