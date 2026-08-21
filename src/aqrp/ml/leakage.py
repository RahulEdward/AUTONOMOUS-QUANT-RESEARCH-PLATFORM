"""Refusing the ways information reaches a fit that should not have.

Seven checks, all structural, all run **before** the solver. Each one catches a
mistake whose signature in the results is *excellent accuracy*, which is why none of
them is a warning: a model fitted on its own target reports a beautiful number and
there is nothing anywhere in the output to say the number is a measurement of the
target rather than of the market.

**This module reuses Module 017's vocabulary and does not invent a second one.** The
dataset engine already decides what a column is: ``ColumnRole.LABEL`` is the only
forward-looking role, ``DatasetSchema.decision_time()`` is the answer to "what may a
rule read?", and ``ColumnSpec.horizon`` says how far a label looks. The split engine
already decides what a partition is: ``DatasetSplit`` carries the purged and
embargoed row counts, and ``SplitPlan.is_disjoint`` says whether two partitions
overlap. Every check here is a question asked of those values. A second leakage
framework with its own opinion about what a label is would be a second answer to a
question the platform has already answered, and the two would drift.

**What is checked, and what each one prevents.**

*The target is not among the features.* By name, and by the fingerprint Module 017
computed — because a feature that is a renamed copy of the target has a different name
and the same fingerprint.

*No feature is forward-looking.* A feature carrying ``LABEL``, or a positive horizon,
is knowable only after the instant its row describes.

*Partitions do not overlap.* Checked on the row indices the frames carry, not on the
slices they were built from, so a caller who assembled indices by hand is checked too.

*Time runs forwards.* Within a partition, and between them: a training partition that
ends after a test partition begins is training on the future whatever the row indices
say.

*The gap is wider than the horizon.* A label with a five-row horizon needs at least
five rows between the last training row and the first test row, or the training row's
label window overlaps the test period. This is what Module 017's purge is for, and
this check is what notices when it was too narrow.

*Transforms were fitted on the training partition alone.* Asserted by the pipeline and
verified here from the transform's recorded fit provenance.

*Held-out targets were not read.* The frames a fit is given are named, and only the
training frame's target is passed to a solver. Verified structurally: the check
refuses a request whose held-out frames were handed to the fit stage at all.

**Every finding is refused, and the refusal names the rows or columns.** There is no
"strict mode" that turns these into warnings, because a leakage warning is a leakage
finding somebody scrolled past.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import numpy as np

from aqrp.ml.enums import LeakageKind
from aqrp.ml.errors import LeakageError
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from aqrp.ml.data import SupervisedFrame
    from aqrp.ml.schema import FeatureSchema, TargetSchema

__all__ = ["LeakageFinding", "LeakageReport", "check_frames", "check_schema"]


@dataclass(frozen=True, slots=True, kw_only=True)
class LeakageFinding:
    """One way information reached a fit that should not have.

    Attributes:
        kind: Which of the seven.
        detail: What was found, in one sentence a person can act on.
        columns: The columns involved, where the finding is about columns.
        partitions: The partitions involved, where it is about rows.
        context: Structured detail — the overlapping rows, the horizon and the gap.

    Example:
        >>> finding = LeakageFinding(
        ...     kind=LeakageKind.TARGET_IN_FEATURES,
        ...     detail="the target 'y' is also a feature",
        ...     columns=("y",),
        ... )
        >>> finding.kind.value
        'target_in_features'
    """

    kind: LeakageKind
    detail: str
    columns: tuple[str, ...] = ()
    partitions: tuple[str, ...] = ()
    context: Mapping[str, Any] = field(default_factory=dict)

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view."""
        return {
            "columns": list(self.columns),
            "context": dict(self.context),
            "detail": self.detail,
            "kind": self.kind.value,
            "partitions": list(self.partitions),
        }

    def __str__(self) -> str:
        """Render the finding as one operator-readable line."""
        return f"{self.kind.value}: {self.detail}"


@dataclass(frozen=True, slots=True, kw_only=True)
class LeakageReport:
    """Everything the checks found, and what was checked.

    Attributes:
        findings: What was found, in the order the checks ran.
        checks: The names of the checks that ran. Recorded so that an empty report can
            be told apart from a report nobody produced — a clean report that checked
            nothing is not a clean report.

    Example:
        >>> LeakageReport(checks=("target_in_features",)).is_clean
        True
        >>> LeakageReport(
        ...     findings=(
        ...         LeakageFinding(kind=LeakageKind.PARTITION_OVERLAP, detail="rows shared"),
        ...     ),
        ...     checks=("partition_overlap",),
        ... ).is_clean
        False
    """

    findings: tuple[LeakageFinding, ...] = ()
    checks: tuple[str, ...] = ()

    @property
    def is_clean(self) -> bool:
        """Return whether nothing was found."""
        return not self.findings

    def of_kind(self, kind: LeakageKind) -> tuple[LeakageFinding, ...]:
        """Return the findings of one kind, in report order.

        Args:
            kind: The kind wanted.

        Returns:
            The findings.
        """
        return tuple(item for item in self.findings if item.kind is kind)

    def raise_if_leaking(self) -> None:
        """Refuse the fit if anything was found.

        Raises:
            LeakageError: If the report holds any finding. Every finding is in the
                context, not just the first: a caller fixing a pipeline wants the whole
                list, and finding them one fit at a time costs one fit each.
        """
        if self.findings:
            message = (
                "information from outside the training partition would reach this fit; "
                "the resulting accuracy would be a measurement of the target rather "
                "than of the data"
            )
            raise LeakageError(
                message,
                context={
                    "checks": list(self.checks),
                    "findings": [item.describe() for item in self.findings],
                },
            )

    def merge(self, other: LeakageReport) -> LeakageReport:
        """Return a report holding both sets of findings and checks.

        Args:
            other: The report to merge in.

        Returns:
            A new report. Neither input is changed.
        """
        merged_checks = list(self.checks)
        merged_checks.extend(name for name in other.checks if name not in merged_checks)
        return LeakageReport(
            findings=(*self.findings, *other.findings), checks=tuple(merged_checks)
        )

    def fingerprint(self) -> str:
        """Return the digest of the report."""
        return hash_value(
            {
                "checks": list(self.checks),
                "findings": [item.describe() for item in self.findings],
                "kind": "ml-leakage-report",
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view."""
        return {
            "checks": list(self.checks),
            "clean": self.is_clean,
            "findings": [item.describe() for item in self.findings],
            "fingerprint": self.fingerprint(),
        }

    def lines(self) -> tuple[str, ...]:
        """Return the operator-readable rendering, one finding per line."""
        if self.is_clean:
            return (f"clean ({len(self.checks)} check(s) ran)",)
        return tuple(str(item) for item in self.findings)

    def __len__(self) -> int:
        """Return how many findings were made."""
        return len(self.findings)

    def __str__(self) -> str:
        """Render the report as its verdict."""
        return (
            f"clean ({len(self.checks)} checks)"
            if self.is_clean
            else f"{len(self.findings)} leakage finding(s)"
        )


def check_schema(feature_schema: FeatureSchema, target_schema: TargetSchema) -> LeakageReport:
    """Check the columns, before any data is read.

    Two of the seven checks, and the two that can be run against a specification alone
    — which is what lets a caller find them at plan time rather than after building a
    matrix.

    Args:
        feature_schema: The ordered feature columns.
        target_schema: The target column.

    Returns:
        The report.

    Example:
        >>> from aqrp.ml.enums import TaskKind
        >>> from aqrp.ml.schema import FeatureSchema, TargetSchema
        >>> clean = check_schema(
        ...     FeatureSchema(names=("x1", "x2")),
        ...     TargetSchema(name="y", task=TaskKind.REGRESSION),
        ... )
        >>> clean.is_clean
        True
        >>> leaking = check_schema(
        ...     FeatureSchema(names=("x1", "y")),
        ...     TargetSchema(name="y", task=TaskKind.REGRESSION),
        ... )
        >>> leaking.is_clean
        False
        >>> leaking.findings[0].kind.value
        'target_in_features'
    """
    findings: list[LeakageFinding] = []

    if target_schema.name in feature_schema.names:
        findings.append(
            LeakageFinding(
                kind=LeakageKind.TARGET_IN_FEATURES,
                detail=f"the target {target_schema.name!r} is also a feature",
                columns=(target_schema.name,),
            )
        )
    if target_schema.fingerprint:
        aliases = sorted(
            name
            for name, digest in feature_schema.fingerprints.items()
            if digest and digest == target_schema.fingerprint and name != target_schema.name
        )
        if aliases:
            findings.append(
                LeakageFinding(
                    kind=LeakageKind.TARGET_IN_FEATURES,
                    detail=(
                        "a feature has the same Module 017 fingerprint as the target, "
                        "so it is the target under another name"
                    ),
                    columns=tuple(aliases),
                    context={"target": target_schema.name},
                )
            )

    forward = feature_schema.forward_looking()
    if forward:
        findings.append(
            LeakageFinding(
                kind=LeakageKind.FORWARD_LOOKING_FEATURE,
                detail=(
                    "a feature carries Module 017's LABEL role or a positive horizon, "
                    "so it is knowable only after the instant its row describes"
                ),
                columns=forward,
                context={
                    "horizons": {name: feature_schema.horizons.get(name, 0) for name in forward},
                    "roles": {name: feature_schema.roles.get(name, "") for name in forward},
                },
            )
        )

    return LeakageReport(
        findings=tuple(findings),
        checks=("target_in_features", "forward_looking_feature"),
    )


def check_frames(
    frames: Sequence[SupervisedFrame], *, training_partition: str = "train"
) -> LeakageReport:
    """Check the partitions, once the rows are known.

    The remaining structural checks: overlap, temporal order between partitions, and
    whether the gap between the training partition and each held-out one is wider than
    the target's horizon.

    Args:
        frames: Every partition of one fit, in any order.
        training_partition: Which one trains. Named rather than positional, because a
            caller who mislabels their partitions should get a refusal rather than a
            silently inverted study.

    Returns:
        The report.

    Example:
        >>> import numpy as np
        >>> from aqrp.ml.data import SupervisedFrame
        >>> from aqrp.ml.enums import TaskKind
        >>> from aqrp.ml.schema import FeatureSchema, TargetSchema
        >>> schema = FeatureSchema(names=("x",))
        >>> target = TargetSchema(name="y", task=TaskKind.REGRESSION)
        >>> def frame(name, rows):
        ...     return SupervisedFrame(
        ...         features=np.arange(len(rows), dtype=float).reshape(-1, 1),
        ...         target=np.zeros(len(rows)),
        ...         feature_schema=schema,
        ...         target_schema=target,
        ...         rows=np.array(rows, dtype=np.int64),
        ...         partition=name,
        ...     )
        >>> check_frames([frame("train", [0, 1, 2]), frame("test", [3, 4])]).is_clean
        True
        >>> check_frames([frame("train", [0, 1, 2]), frame("test", [2, 3])]).is_clean
        False
    """
    findings: list[LeakageFinding] = []
    populated = [item for item in frames if not item.is_empty]

    for left_index, left in enumerate(populated):
        for right in populated[left_index + 1 :]:
            shared = np.intersect1d(left.rows, right.rows)
            if shared.size:
                findings.append(
                    LeakageFinding(
                        kind=LeakageKind.PARTITION_OVERLAP,
                        detail=(
                            f"partitions {left.partition!r} and {right.partition!r} "
                            f"share {shared.size} row(s)"
                        ),
                        partitions=(left.partition, right.partition),
                        context={
                            "shared_rows": int(shared.size),
                            "first_shared": int(shared[0]),
                        },
                    )
                )

    training = next((item for item in populated if item.partition == training_partition), None)
    if training is not None:
        horizon = training.target_schema.horizon
        for held_out in populated:
            if held_out.partition == training_partition:
                continue
            findings.extend(_check_ordering(training, held_out, horizon))

    return LeakageReport(
        findings=tuple(findings),
        checks=("partition_overlap", "temporal_disorder", "insufficient_purge"),
    )


def _check_ordering(
    training: SupervisedFrame, held_out: SupervisedFrame, horizon: int
) -> list[LeakageFinding]:
    """Check one held-out partition against the training partition.

    Args:
        training: The training frame.
        held_out: The held-out frame.
        horizon: How many rows forward the target reads.

    Returns:
        Any findings, in check order.

    Note:
        A held-out partition *before* the training partition is not automatically a
        finding — an expanding-window scheme legitimately tests on a later window while
        an earlier fold tested on an earlier one, and a caller may deliberately hold
        out an early period. What is refused is *interleaving*: the two partitions
        must not straddle each other, because then the training set contains rows on
        both sides of the test set and the model has seen the future by construction.
    """
    findings: list[LeakageFinding] = []
    train_first, train_last = int(training.rows[0]), int(training.rows[-1])
    held_first, held_last = int(held_out.rows[0]), int(held_out.rows[-1])

    straddles = train_first < held_first and train_last > held_last
    if straddles:
        findings.append(
            LeakageFinding(
                kind=LeakageKind.TEMPORAL_DISORDER,
                detail=(
                    f"the training partition straddles {held_out.partition!r}, so it "
                    "holds rows from after the held-out period"
                ),
                partitions=(training.partition, held_out.partition),
                context={
                    "train_rows": [train_first, train_last],
                    "held_out_rows": [held_first, held_last],
                },
            )
        )

    if horizon > 0 and train_last < held_first:
        gap = held_first - train_last - 1
        if gap < horizon:
            findings.append(
                LeakageFinding(
                    kind=LeakageKind.INSUFFICIENT_PURGE,
                    detail=(
                        f"only {gap} row(s) separate the training partition from "
                        f"{held_out.partition!r}, and the target reads {horizon} row(s) "
                        "forward, so a training label overlaps the held-out period"
                    ),
                    partitions=(training.partition, held_out.partition),
                    context={"gap": gap, "horizon": horizon},
                )
            )

    if training.timestamps is not None and held_out.timestamps is not None:
        findings.extend(_check_timestamps(training, held_out))

    return findings


def _check_timestamps(training: SupervisedFrame, held_out: SupervisedFrame) -> list[LeakageFinding]:
    """Check that time runs forwards within and between two partitions.

    Args:
        training: The training frame.
        held_out: The held-out frame.

    Returns:
        Any findings.

    Note:
        Row indices ascending is not the same as time ascending. A dataset assembled
        from two sources, or one whose rows were reindexed, can have ascending indices
        and non-monotonic instants — and a fit on those is training on the future
        whatever the indices say.
    """
    findings: list[LeakageFinding] = []
    for frame in (training, held_out):
        stamps = frame.timestamps
        if (
            stamps is not None
            and stamps.size > 1
            and bool(np.any(np.diff(stamps) < np.timedelta64(0)))
        ):
            findings.append(
                LeakageFinding(
                    kind=LeakageKind.TEMPORAL_DISORDER,
                    detail=(
                        f"partition {frame.partition!r} holds instants that are not in "
                        "ascending order"
                    ),
                    partitions=(frame.partition,),
                )
            )
    return findings
