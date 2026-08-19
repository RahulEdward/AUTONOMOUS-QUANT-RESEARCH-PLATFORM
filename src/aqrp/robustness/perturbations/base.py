"""The perturbation contract, and the registry a run draws its checks from.

A perturbation is an *applier*: a function from a specification and a context to a
derived view. That is the whole contract, and it is a function rather than a class
for the reason Module 019's metrics are declared as data - twelve class bodies in
which the interesting part is one expression would be twelve pages a reader has to
compare by eye.

**An applier may not decide anything.** It reads the parameters its specification
carries and applies them. It does not consult the baseline's performance, does not
choose a window, a count, a multiplier or a set, and has no way to reach a
measurement: the context exposes :meth:`~aqrp.robustness.context.RobustnessContext.measure`
for the analyser's use, and no applier in this package calls it. An applier that
could see a number could choose the perturbation that produced the best one, and a
perturbation chosen from an outcome is indistinguishable in every artefact from
one somebody wrote down in advance.

**An applier declares what it needs, and is skipped rather than guessed at.** A
cost scenario over a source with no recorded spread is
:attr:`~aqrp.robustness.enums.ScenarioStatus.SKIPPED` carrying "the source never
recorded it", not a scenario that scaled a zero and reported no change. This is
the same rule Module 019 follows for ``NOT_APPLICABLE``, and it exists because the
convenient alternative makes an unmeasured thing look measured and stable.

**The registry is passed in, never discovered.** A :class:`PerturbationRegistry`
is constructed and handed to an analyser, so a caller's own check cannot change
what another caller in the same process evaluates. There is no import-time
side effect anywhere in this sub-package.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

from aqrp.robustness.enums import ScenarioStatus
from aqrp.robustness.errors import CheckNotFoundError, PerturbationSpecError

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

    from aqrp.robustness.context import RobustnessContext
    from aqrp.robustness.enums import CheckFamily, PerturbationKind
    from aqrp.robustness.spec import PerturbationSpec, RobustnessSpec
    from aqrp.robustness.views import DerivedView

__all__ = [
    "Applier",
    "PerturbationRegistry",
    "PerturbationResult",
    "Skip",
]


class Applier(Protocol):
    """What every perturbation implements.

    One method, taking the specification and the context and returning the derived
    view. Raising :class:`Skip` says the baseline does not hold an input the
    perturbation declares; raising anything else is a fault the analyser records as
    a failed scenario.
    """

    def __call__(
        self, spec: PerturbationSpec, context: RobustnessContext
    ) -> DerivedView:  # pragma: no cover - a structural type
        """Derive the view this perturbation produces.

        Args:
            spec: The perturbation, fully specified.
            context: The baseline's data and the caller's registered inputs.

        Returns:
            The derived view.

        Raises:
            Skip: If the baseline does not hold an input the perturbation needs.
        """
        ...


class Skip(Exception):  # noqa: N818 - a control signal, not an error condition
    """The baseline does not hold an input this perturbation declares.

    Not a failure and not a pass. The analyser turns it into a
    :attr:`~aqrp.robustness.enums.ScenarioStatus.SKIPPED` scenario carrying the
    reason, because "nobody could test this" and "this survived the test" are
    different facts and a report that rendered them alike would be reassuring in
    exactly the cases where it should not be.
    """

    def __init__(self, reason: str, **detail: Any) -> None:
        """Record why the perturbation stood down.

        Args:
            reason: One sentence a person can act on.
            **detail: Structured facts - which component, which key, what was
                available instead.
        """
        super().__init__(reason)
        self.reason = reason
        self.detail = detail


@dataclass(frozen=True, slots=True, kw_only=True)
class PerturbationResult:
    """What applying one perturbation produced.

    Attributes:
        spec: The perturbation that was applied.
        status: Whether it applied, stood down, or failed.
        view: The derived view, or ``None`` when there is not one.
        reason: Why there is not one, when there is not.
        detail: Structured facts about what the derivation did.

    Example:
        >>> from aqrp.robustness.spec import PerturbationSpec
        >>> spec = PerturbationSpec.identity()
        >>> outcome = PerturbationResult.skipped(spec, "no trades were recorded")
        >>> outcome.status.value
        'skipped'
        >>> outcome.view is None
        True
    """

    spec: PerturbationSpec
    status: ScenarioStatus
    view: DerivedView | None = None
    reason: str = ""
    detail: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def evaluated(cls, spec: PerturbationSpec, view: DerivedView) -> PerturbationResult:
        """Build the outcome of a perturbation that applied.

        Args:
            spec: The perturbation.
            view: The derived view.

        Returns:
            The result. ``UNDEFINED`` rather than ``EVALUATED`` when the derivation
            left nothing to measure - an empty window, a selection that retained no
            trade - because a scenario with no observations has not confirmed
            anything and must not read as one that did.
        """
        status = ScenarioStatus.UNDEFINED if view.is_empty else ScenarioStatus.EVALUATED
        reason = "the derivation left no observation to measure" if view.is_empty else ""
        return cls(spec=spec, status=status, view=view, reason=reason, detail=view.detail)

    @classmethod
    def skipped(cls, spec: PerturbationSpec, reason: str, **detail: Any) -> PerturbationResult:
        """Build the outcome of a perturbation that stood down.

        Args:
            spec: The perturbation.
            reason: Why it stood down.
            **detail: Structured facts.

        Returns:
            The result.
        """
        return cls(spec=spec, status=ScenarioStatus.SKIPPED, reason=reason, detail=detail)

    @classmethod
    def failed(cls, spec: PerturbationSpec, reason: str, **detail: Any) -> PerturbationResult:
        """Build the outcome of a perturbation that raised.

        Args:
            spec: The perturbation.
            reason: What went wrong.
            **detail: Structured facts.

        Returns:
            The result.
        """
        return cls(spec=spec, status=ScenarioStatus.FAILED, reason=reason, detail=detail)

    @property
    def measurable(self) -> bool:
        """Return whether the outcome carries a view worth measuring."""
        return self.status is ScenarioStatus.EVALUATED and self.view is not None

    def describe(self) -> dict[str, Any]:
        """Return the outcome as a JSON-ready mapping.

        Returns:
            The specification, the status, the reason and the derivation's detail.
        """
        return {
            "perturbation": self.spec.describe(),
            "status": self.status.value,
            "reason": self.reason,
            "detail": self.detail,
            "view": self.view.describe() if self.view is not None else None,
        }


@dataclass(frozen=True, slots=True)
class _Entry:
    """One registered check: its specification and the applier that runs it."""

    spec: RobustnessSpec
    applier: Applier


class PerturbationRegistry:
    """The set of checks a robustness run may draw on.

    Example:
        >>> registry = PerturbationRegistry()
        >>> len(registry)
        0
        >>> registry.checks()
        ()
    """

    def __init__(self, entries: Iterable[tuple[RobustnessSpec, Applier]] = ()) -> None:
        """Build a registry.

        Args:
            entries: The checks to register, as specification and applier pairs.

        Raises:
            PerturbationSpecError: If two checks claim one identifier. Refused
                rather than resolved by registration order: a check identifier is
                what a stored scenario, a report row and a caller's selection all
                name, and two meanings for one identifier makes every one of those
                unsound.
        """
        self._entries: dict[str, _Entry] = {}
        self._by_kind: dict[PerturbationKind, Applier] = {}
        for spec, applier in entries:
            self.register(spec, applier)

    def register(self, spec: RobustnessSpec, applier: Applier) -> None:
        """Add one check.

        Args:
            spec: What the check is.
            applier: What it does.

        Raises:
            PerturbationSpecError: If the identifier is already registered.
        """
        if spec.check_id in self._entries:
            message = "two checks claim one identifier"
            raise PerturbationSpecError(
                message,
                context={"check_id": spec.check_id, "registered": sorted(self._entries)},
            )
        self._entries[spec.check_id] = _Entry(spec=spec, applier=applier)
        for kind in spec.kinds:
            self._by_kind.setdefault(kind, applier)

    def __len__(self) -> int:
        """Return how many checks are registered."""
        return len(self._entries)

    def __contains__(self, check_id: str) -> bool:
        """Return whether a check identifier is registered."""
        return check_id in self._entries

    def __iter__(self) -> Iterator[RobustnessSpec]:
        """Iterate the check specifications in identifier order."""
        return iter(self.checks())

    def checks(self) -> tuple[RobustnessSpec, ...]:
        """Return every registered check's specification, in identifier order.

        Returns:
            The specifications. What ``aqrp robustness list`` renders, and what a
            caller browses before writing a scenario.
        """
        return tuple(self._entries[key].spec for key in sorted(self._entries))

    def of_family(self, family: CheckFamily) -> tuple[RobustnessSpec, ...]:
        """Return every check in one family, in identifier order.

        Args:
            family: The robustness question.

        Returns:
            The matching specifications.
        """
        return tuple(spec for spec in self.checks() if spec.family is family)

    def kinds(self) -> tuple[PerturbationKind, ...]:
        """Return every perturbation kind a registered check can apply.

        Returns:
            The kinds, in value order. What ``available_perturbations`` returns.
        """
        return tuple(sorted(self._by_kind, key=lambda kind: kind.value))

    def require(self, check_id: str) -> RobustnessSpec:
        """Return one check's specification, refusing an unknown identifier.

        Args:
            check_id: The identifier.

        Returns:
            The specification.

        Raises:
            CheckNotFoundError: If nothing registers it, naming what is available.
        """
        found = self._entries.get(check_id)
        if found is None:
            message = "no check is registered under that identifier"
            raise CheckNotFoundError(
                message, context={"check_id": check_id, "available": sorted(self._entries)}
            )
        return found.spec

    def applier_for(self, kind: PerturbationKind) -> Applier:
        """Return the applier that performs one perturbation kind.

        Args:
            kind: The mechanical operation.

        Returns:
            The applier.

        Raises:
            CheckNotFoundError: If no registered check performs it.
        """
        found = self._by_kind.get(kind)
        if found is None:
            message = "no registered check performs that perturbation kind"
            raise CheckNotFoundError(
                message,
                context={
                    "kind": kind.value,
                    "available": [item.value for item in self.kinds()],
                },
            )
        return found

    def fingerprint(self) -> str:
        """Return a digest over every registered check's full specification.

        Returns:
            A hex digest. Reaches the cache key, so a result produced under an
            older definition of a check is never served to a run under the newer
            one.
        """
        from aqrp.utils.hashing import hash_value  # noqa: PLC0415 - keeps import graph flat

        return hash_value([spec.describe() for spec in self.checks()])

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"PerturbationRegistry(checks={len(self._entries)}, kinds={len(self._by_kind)})"
