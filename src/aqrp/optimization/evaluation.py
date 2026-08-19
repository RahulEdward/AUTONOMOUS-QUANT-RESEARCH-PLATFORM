"""Which data a candidate is measured on, and which of it the search may look at.

This module is where the anti-overfitting controls live, and it holds them as
*structure* rather than as advice.

**A segment declares its role, and the role decides what may be done with it.** A
:class:`EvaluationSegment` names a chronological slice of a dataset and carries
Module 017's own :class:`~aqrp.datasets.enums.SplitRole` - ``TRAIN``,
``VALIDATION`` or ``TEST`` - together with the dataset identity and version it came
from and the purge and embargo widths that separated it from its neighbours. The
role is not decoration: ``SplitRole.is_selection_surface`` is ``False`` for
``TEST``, and this module reads it.

**A held-out segment cannot be selected against.** An objective, a constraint or an
early-stopping threshold naming a segment whose role is ``TEST`` is refused at
specification time, before a single candidate exists, unless the caller has written
down :attr:`~aqrp.optimization.enums.HeldOutAccess.ALLOWED`. Under
``REPORT_ONLY`` the segment is still measured, and every such measurement is marked
held out wherever it appears, so a reader can never mistake a reported test figure
for the number the search optimised.

**Walk-forward is a list of segments, not a mode.** A fold is an integer on the
segment; a walk-forward evaluation is a specification holding several folds, each
with its own train and validation segments and its own purge and embargo. Nothing
is generated: the caller declares the folds, the same way Module 020 requires every
perturbation to be written down, and for the same reason - a fold boundary chosen
after seeing which boundary produced the best result is indistinguishable, in every
artefact, from one somebody planned.

**A gate that was requested is never skipped.** The Module 018 validation policy
and the Module 020 robustness policy are each ``REQUIRED``, ``OPTIONAL`` or
``DISABLED``. Under ``REQUIRED`` the engine refuses to start when the inputs for
the gate are absent - it does not run the search and mention it afterwards.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aqrp.datasets.enums import SplitRole
from aqrp.optimization.enums import GatePolicy, HeldOutAccess
from aqrp.optimization.errors import HeldOutAccessError, OptimizationConfigError
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = ["EvaluationSegment", "EvaluationSpec"]


@dataclass(frozen=True, slots=True, kw_only=True)
class EvaluationSegment:
    """One chronological slice of one dataset that a candidate is measured on.

    Attributes:
        segment_id: A stable identifier for this segment within the run. It is what
            an objective, a constraint and every recorded measurement refer to.
        role: What the segment is for, in Module 017's vocabulary. ``TEST`` is a
            held-out role and this module enforces that.
        dataset_id: Which dataset the slice came from.
        dataset_version: Which build of it. Part of every cache key, so an
            evaluation is never reused across a rebuild.
        dataset_digest: A digest over the data itself, when the caller has one. Two
            datasets claiming one version and holding different bars cannot then be
            confused.
        fold: Which walk-forward fold the segment belongs to; zero for a single-shot
            evaluation.
        purge_bars: Rows removed from the end of the preceding segment to cover the
            label horizon, as Module 017 defines it. Recorded here because a
            purged split and an unpurged one produce the same table and different
            evidence.
        embargo_bars: Rows removed from the start of this segment after a purge.
        span: A human rendering of the period covered, for a report.
        description: One sentence saying what the segment is.

    Example:
        >>> train = EvaluationSegment(segment_id="train", role=SplitRole.TRAIN, dataset_id="ds-1")
        >>> train.is_held_out
        False
        >>> EvaluationSegment(segment_id="test", role=SplitRole.TEST, dataset_id="ds-1").is_held_out
        True
    """

    segment_id: str
    role: SplitRole
    dataset_id: str
    dataset_version: str = ""
    dataset_digest: str = ""
    fold: int = 0
    purge_bars: int = 0
    embargo_bars: int = 0
    span: str = ""
    description: str = ""

    def __post_init__(self) -> None:
        """Validate the declaration.

        Raises:
            OptimizationConfigError: If the identifier or the dataset is empty, the
                fold is negative, or a purge or embargo width is negative.
        """
        if not self.segment_id.strip():
            message = "an evaluation segment must carry a stable identifier"
            raise OptimizationConfigError(message, context={"role": str(self.role)})
        if not self.dataset_id.strip():
            message = "an evaluation segment must name the dataset it came from"
            raise OptimizationConfigError(message, context={"segment_id": self.segment_id})
        if self.fold < 0 or self.purge_bars < 0 or self.embargo_bars < 0:
            message = "a fold index, a purge width and an embargo width must not be negative"
            raise OptimizationConfigError(
                message,
                context={
                    "segment_id": self.segment_id,
                    "fold": self.fold,
                    "purge_bars": self.purge_bars,
                    "embargo_bars": self.embargo_bars,
                },
            )

    @property
    def is_held_out(self) -> bool:
        """Return whether choosing anything against this segment is illegitimate.

        Returns:
            ``True`` for a ``TEST`` segment. Derived from Module 017's own
            ``SplitRole.is_selection_surface`` rather than restated, so there is one
            definition of the rule in the platform.
        """
        return not self.role.is_selection_surface

    def fingerprint(self) -> str:
        """Return the digest identifying this segment.

        Returns:
            A hex digest over the identifier, the role, the dataset identity and
            version, the digest, the fold and the purge and embargo widths. The span
            and the description are excluded.
        """
        return hash_value(
            {
                "segment_id": self.segment_id,
                "role": str(self.role),
                "dataset_id": self.dataset_id,
                "dataset_version": self.dataset_version,
                "dataset_digest": self.dataset_digest,
                "fold": self.fold,
                "purge_bars": self.purge_bars,
                "embargo_bars": self.embargo_bars,
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the segment as a JSON-ready mapping."""
        return {
            "segment_id": self.segment_id,
            "role": str(self.role),
            "held_out": self.is_held_out,
            "dataset_id": self.dataset_id,
            "dataset_version": self.dataset_version,
            "dataset_digest": self.dataset_digest,
            "fold": self.fold,
            "purge_bars": self.purge_bars,
            "embargo_bars": self.embargo_bars,
            "span": self.span,
            "description": self.description,
            "fingerprint": self.fingerprint(),
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        held = " [held out]" if self.is_held_out else ""
        fold = f" fold {self.fold}" if self.fold else ""
        return f"{self.segment_id} ({self.role.value}{fold}) on {self.dataset_id}{held}"


@dataclass(frozen=True, slots=True, kw_only=True)
class EvaluationSpec:
    """How every candidate in one run is evaluated, and what the search may look at.

    Attributes:
        segments: The segments a candidate is measured on, in declaration order.
        selection_segment: The segment an objective or a constraint reads when it
            names none. Explicit, and refused when it is a held-out segment unless
            the test-access policy allows it.
        validation_policy: How the Module 018 data-validation gate is applied.
        robustness_policy: How the Module 020 robustness gate is applied.
        test_access: What the search may do with a held-out segment.
        measured_metrics: The Module 019 metric identifiers each segment is measured
            for, empty for every metric the analyser computes. Recorded because a
            constraint on a metric a run did not compute is not satisfied, and a
            reader needs to see which was which.
        description: One sentence saying what the protocol is.

    Example:
        >>> spec = EvaluationSpec(
        ...     segments=(
        ...         EvaluationSegment(segment_id="train", role=SplitRole.TRAIN, dataset_id="ds-1"),
        ...         EvaluationSegment(segment_id="test", role=SplitRole.TEST, dataset_id="ds-1"),
        ...     ),
        ...     selection_segment="train",
        ... )
        >>> spec.is_walk_forward
        False
        >>> [item.segment_id for item in spec.held_out_segments()]
        ['test']
    """

    segments: tuple[EvaluationSegment, ...]
    selection_segment: str = ""
    validation_policy: GatePolicy = GatePolicy.OPTIONAL
    robustness_policy: GatePolicy = GatePolicy.DISABLED
    test_access: HeldOutAccess = HeldOutAccess.FORBIDDEN
    measured_metrics: tuple[str, ...] = ()
    description: str = ""

    def __post_init__(self) -> None:
        """Validate the protocol.

        Raises:
            OptimizationConfigError: If no segment is declared, two segments share
                an identifier, or the selection segment is not one of them.
            HeldOutAccessError: If the declared selection segment is held out and
                the test-access policy does not permit selecting against it.
        """
        if not self.segments:
            message = "an evaluation protocol must declare at least one segment"
            raise OptimizationConfigError(message, context={})
        identifiers = [item.segment_id for item in self.segments]
        if len(set(identifiers)) != len(identifiers):
            message = "two evaluation segments share an identifier"
            raise OptimizationConfigError(message, context={"segments": identifiers})
        chosen = self.selection_segment or identifiers[0]
        object.__setattr__(self, "selection_segment", chosen)
        segment = self.segment(chosen)
        if segment is None:
            message = "the selection segment is not one of the declared segments"
            raise OptimizationConfigError(
                message, context={"selection_segment": chosen, "segments": identifiers}
            )
        self.require_selectable(chosen, purpose="selection segment")

    def __len__(self) -> int:
        """Return how many segments the protocol declares."""
        return len(self.segments)

    def segment(self, segment_id: str) -> EvaluationSegment | None:
        """Return one segment.

        Args:
            segment_id: The identifier.

        Returns:
            The segment, or ``None`` when the protocol does not declare it.
        """
        for item in self.segments:
            if item.segment_id == segment_id:
                return item
        return None

    def require(self, segment_id: str) -> EvaluationSegment:
        """Return one segment, refusing an unknown identifier.

        Args:
            segment_id: The identifier.

        Returns:
            The segment.

        Raises:
            OptimizationConfigError: If the protocol does not declare it, listing
                what it does declare.
        """
        found = self.segment(segment_id)
        if found is None:
            message = "this evaluation protocol does not declare that segment"
            raise OptimizationConfigError(
                message,
                context={
                    "segment_id": segment_id,
                    "declared": [item.segment_id for item in self.segments],
                },
            )
        return found

    def resolve(self, segment_id: str) -> EvaluationSegment:
        """Return the segment an objective or constraint refers to.

        Args:
            segment_id: The identifier, empty for the declared selection segment.

        Returns:
            The segment.

        Raises:
            OptimizationConfigError: If the identifier names no declared segment.
        """
        return self.require(segment_id or self.selection_segment)

    def require_selectable(self, segment_id: str, *, purpose: str) -> EvaluationSegment:
        """Return a segment, refusing one the search may not select against.

        Args:
            segment_id: The identifier, empty for the declared selection segment.
            purpose: What the segment was going to be used for, quoted in the
                refusal so that a reader can find the line that caused it.

        Returns:
            The segment, when reading it is permitted.

        Raises:
            HeldOutAccessError: If the segment is held out and the test-access
                policy is not ``ALLOWED``. Raised where the specification is built -
                before any candidate exists - because a refusal that arrived after
                the search had already read the test segment would come too late to
                restore what the segment was for.
        """
        segment = self.require(segment_id or self.selection_segment)
        if segment.is_held_out and self.test_access is not HeldOutAccess.ALLOWED:
            message = "the search may not select against a held-out segment"
            raise HeldOutAccessError(
                message,
                context={
                    "segment_id": segment.segment_id,
                    "role": str(segment.role),
                    "purpose": purpose,
                    "test_access": str(self.test_access),
                    "hint": (
                        "read a train or validation segment, or declare "
                        "test_access=HeldOutAccess.ALLOWED and accept that the "
                        "reported figure is in-sample"
                    ),
                },
            )
        return segment

    def measured_segments(self) -> tuple[EvaluationSegment, ...]:
        """Return the segments a candidate is measured on.

        Returns:
            Every declared segment except the held-out ones under a ``FORBIDDEN``
            test-access policy, which are not measured at all - the strongest form
            of the control, because a number that was never computed cannot leak
            into a decision.
        """
        if self.test_access is HeldOutAccess.FORBIDDEN:
            return tuple(item for item in self.segments if not item.is_held_out)
        return self.segments

    def selection_segments(self) -> tuple[EvaluationSegment, ...]:
        """Return the segments the search is permitted to choose against."""
        if self.test_access is HeldOutAccess.ALLOWED:
            return self.segments
        return tuple(item for item in self.segments if not item.is_held_out)

    def held_out_segments(self) -> tuple[EvaluationSegment, ...]:
        """Return the segments declared held out, whatever the access policy."""
        return tuple(item for item in self.segments if item.is_held_out)

    def folds(self) -> tuple[int, ...]:
        """Return the fold indices the protocol declares, sorted."""
        return tuple(sorted({item.fold for item in self.segments}))

    @property
    def is_walk_forward(self) -> bool:
        """Return whether the protocol declares more than one fold."""
        return len(self.folds()) > 1

    @property
    def is_purged(self) -> bool:
        """Return whether any segment declares a purge or an embargo."""
        return any(item.purge_bars or item.embargo_bars for item in self.segments)

    def datasets(self) -> tuple[tuple[str, str], ...]:
        """Return the distinct dataset identity and version pairs, sorted."""
        return tuple(sorted({(item.dataset_id, item.dataset_version) for item in self.segments}))

    def fingerprint(self) -> str:
        """Return the digest identifying this protocol.

        Returns:
            A hex digest over every segment, the selection segment, both gate
            policies, the test-access policy and the measured metric selection.
        """
        return hash_value(
            {
                "segments": [item.fingerprint() for item in self.segments],
                "selection_segment": self.selection_segment,
                "validation_policy": str(self.validation_policy),
                "robustness_policy": str(self.robustness_policy),
                "test_access": str(self.test_access),
                "measured_metrics": sorted(self.measured_metrics),
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the protocol as a JSON-ready mapping."""
        return {
            "segments": [item.describe() for item in self.segments],
            "selection_segment": self.selection_segment,
            "measured_segments": [item.segment_id for item in self.measured_segments()],
            "held_out_segments": [item.segment_id for item in self.held_out_segments()],
            "validation_policy": str(self.validation_policy),
            "robustness_policy": str(self.robustness_policy),
            "test_access": str(self.test_access),
            "measured_metrics": list(self.measured_metrics),
            "walk_forward": self.is_walk_forward,
            "folds": list(self.folds()),
            "purged": self.is_purged,
            "datasets": [
                {"dataset_id": item[0], "dataset_version": item[1]} for item in self.datasets()
            ],
            "description": self.description,
            "fingerprint": self.fingerprint(),
        }

    def lines(self) -> tuple[str, ...]:
        """Return one line per segment plus the policies, for a terminal."""
        rows = [str(item) for item in self.segments]
        rows.append(f"selection segment: {self.selection_segment}")
        rows.append(f"validation gate:   {self.validation_policy.value}")
        rows.append(f"robustness gate:   {self.robustness_policy.value}")
        rows.append(f"test access:       {self.test_access.value}")
        return tuple(rows)

    @classmethod
    def single(
        cls,
        *,
        dataset_id: str,
        dataset_version: str = "",
        segment_id: str = "train",
        role: SplitRole = SplitRole.TRAIN,
        **policies: Any,
    ) -> EvaluationSpec:
        """Declare the simplest protocol: one segment, measured and selected against.

        Args:
            dataset_id: The dataset the segment came from.
            dataset_version: Which build of it.
            segment_id: The segment's identifier.
            role: What the segment is for. ``TRAIN`` by default, and a caller who
                passes ``TEST`` here gets the held-out refusal they should.
            **policies: Any other field of the specification.

        Returns:
            The protocol. A convenience for a study that is genuinely sweeping one
            sample - and one that records, in the result, that it had no held-out
            segment at all.
        """
        segment = EvaluationSegment(
            segment_id=segment_id,
            role=role,
            dataset_id=dataset_id,
            dataset_version=dataset_version,
        )
        return cls(segments=(segment,), selection_segment=segment_id, **policies)

    @classmethod
    def train_validation_test(
        cls,
        *,
        dataset_id: str,
        dataset_version: str = "",
        purge_bars: int = 0,
        embargo_bars: int = 0,
        segment_ids: Sequence[str] = ("train", "validation", "test"),
        **policies: Any,
    ) -> EvaluationSpec:
        """Declare the three-way protocol, with selection on the validation segment.

        Args:
            dataset_id: The dataset the segments came from.
            dataset_version: Which build of it.
            purge_bars: Rows removed from the end of each earlier segment.
            embargo_bars: Rows removed from the start of each later segment.
            segment_ids: The identifiers, in role order.
            **policies: Any other field of the specification.

        Returns:
            The protocol: training, validation and test segments, with objectives and
            constraints reading the **validation** segment by default and the test
            segment held out under the default access policy.

        Raises:
            OptimizationConfigError: If three identifiers are not supplied.
        """
        if len(segment_ids) != len(SplitRole):
            message = "three segment identifiers are required, in role order"
            raise OptimizationConfigError(message, context={"segment_ids": list(segment_ids)})
        roles = (SplitRole.TRAIN, SplitRole.VALIDATION, SplitRole.TEST)
        segments = tuple(
            EvaluationSegment(
                segment_id=identifier,
                role=role,
                dataset_id=dataset_id,
                dataset_version=dataset_version,
                purge_bars=purge_bars if role is not SplitRole.TRAIN else 0,
                embargo_bars=embargo_bars if role is not SplitRole.TRAIN else 0,
            )
            for identifier, role in zip(segment_ids, roles, strict=True)
        )
        return cls(segments=segments, selection_segment=segment_ids[1], **policies)
