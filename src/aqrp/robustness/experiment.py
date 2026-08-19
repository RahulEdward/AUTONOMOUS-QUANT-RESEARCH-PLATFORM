"""A named group of scenarios that answer one robustness question together.

An experiment is the unit a caller reasons in. "Does this survive execution costs"
is not one scenario; it is four multipliers evaluated the same way, reported
together, and read as a set. Grouping them buys three things.

**A shared provenance declaration.** The four multipliers were chosen at one
moment by one person for one reason, and declaring that once - on the experiment -
is both less work and less error-prone than declaring it four times. A scenario
that does not declare its own inherits the experiment's, which is why the field
exists at the experiment level at all.

**A trial count that means something.** The number of scenarios in an experiment
is the number of configurations that were evaluated to answer one question, and
that is exactly the quantity a multiple-testing correction would need. This module
records it and applies no correction - see the limitation documented on
:class:`~aqrp.robustness.result.RobustnessResult` - but a count recorded per
question is worth something later, and a count aggregated over unrelated questions
is worth nothing.

**A stable, order-independent identity.** Two experiments declaring the same
family, the same provenance and the same scenarios are the same experiment,
whatever order the scenarios were written in. Scenarios come back in identifier
order, never in an order derived from what they produced.

**An experiment holds scenarios; it does not generate them.** There is no
constructor that expands a range, no ``sweep``, no ``grid`` and no ``product``.
:meth:`RobustnessExperiment.of` takes the specifications the caller built and
groups them. A caller who wants nine slippage multipliers writes nine
specifications, and all nine appear in the result under their own identifiers -
which is the whole anti-optimisation mechanism at this layer, restated: a scenario
the caller did not write down cannot exist.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from aqrp.robustness.enums import Provenance
from aqrp.robustness.errors import PerturbationSpecError
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from aqrp.robustness.enums import CheckFamily
    from aqrp.robustness.spec import PerturbationSpec

__all__ = ["RobustnessExperiment"]


@dataclass(frozen=True, slots=True, kw_only=True)
class RobustnessExperiment:
    """One robustness question, and the scenarios that answer it.

    Attributes:
        name: A short label a reader identifies the experiment by.
        family: Which robustness question it asks.
        scenarios: The perturbations to evaluate, held in fingerprint order so two
            experiments built in different orders are the same experiment.
        provenance: Where the whole set of configurations came from. A scenario
            that declared none of its own inherits it.
        check_id: The registered check these scenarios exercise, when they all
            exercise one. Recorded so a report can print the check's definition
            and its limitations beside the numbers.
        description: One sentence for a human reader.
        notes: Free-form caller annotations. Excluded from the fingerprint.

    Example:
        >>> from aqrp.robustness.enums import CheckFamily
        >>> from aqrp.robustness.spec import PerturbationSpec
        >>> experiment = RobustnessExperiment.of(
        ...     name="slippage",
        ...     family=CheckFamily.SLIPPAGE_SENSITIVITY,
        ...     scenarios=[
        ...         PerturbationSpec.slippage(1.5, name="slippage x1.5"),
        ...         PerturbationSpec.slippage(2.0, name="slippage x2"),
        ...     ],
        ...     provenance=Provenance.USER_SPECIFIED,
        ... )
        >>> len(experiment)
        2
        >>> experiment.trial_count
        2
        >>> all(item.provenance is Provenance.USER_SPECIFIED for item in experiment)
        True
    """

    name: str
    family: CheckFamily
    scenarios: tuple[PerturbationSpec, ...] = ()
    provenance: Provenance = Provenance.UNDECLARED
    check_id: str = ""
    description: str = ""
    notes: dict[str, str] = field(default_factory=dict, compare=False)

    def __post_init__(self) -> None:
        """Order the scenarios and refuse an experiment that cannot be read.

        Raises:
            PerturbationSpecError: If the experiment has no name, holds no
                scenario, or two scenarios claim one name. The last is refused
                because a report's rows are identified by name to a reader, and
                two rows called "slippage x2" under one heading is a table nobody
                can act on.
        """
        if not self.name.strip():
            message = "an experiment must carry a name a reader can identify it by"
            raise PerturbationSpecError(message, context={"family": self.family.value})
        object.__setattr__(self, "name", self.name.strip())
        if not self.scenarios:
            message = "an experiment must hold at least one scenario"
            raise PerturbationSpecError(
                message, context={"experiment": self.name, "family": self.family.value}
            )
        names = [item.name for item in self.scenarios]
        duplicated = sorted({item for item in names if names.count(item) > 1})
        if duplicated:
            message = "two scenarios in one experiment claim the same name"
            raise PerturbationSpecError(
                message, context={"experiment": self.name, "names": duplicated}
            )
        object.__setattr__(
            self,
            "scenarios",
            tuple(sorted(self.scenarios, key=lambda item: (item.name, item.fingerprint()))),
        )

    @classmethod
    def of(
        cls,
        *,
        name: str,
        family: CheckFamily,
        scenarios: Sequence[PerturbationSpec],
        provenance: Provenance = Provenance.UNDECLARED,
        **overrides: Any,
    ) -> RobustnessExperiment:
        """Group scenarios the caller built into one experiment.

        Args:
            name: The experiment's label.
            family: Which robustness question it asks.
            scenarios: The perturbations. Taken as given: nothing here expands a
                range, enumerates a grid or samples a space.
            provenance: Where the whole set came from. Applied to every scenario
                that did not declare its own, so a caller declares once rather
                than nine times.
            **overrides: ``check_id``, ``description`` or ``notes``.

        Returns:
            The experiment.
        """
        stamped = tuple(
            item if item.provenance is not Provenance.UNDECLARED else item.declaring(provenance)
            for item in scenarios
        )
        return cls(
            name=name,
            family=family,
            scenarios=stamped,
            provenance=provenance,
            **overrides,
        )

    def __len__(self) -> int:
        """Return how many scenarios the experiment holds."""
        return len(self.scenarios)

    def __iter__(self) -> Iterator[PerturbationSpec]:
        """Iterate the scenarios in their stable order."""
        return iter(self.scenarios)

    @property
    def trial_count(self) -> int:
        """Return how many configurations were evaluated to answer this question.

        Returns:
            The scenario count. Recorded rather than acted on: this module applies
            no multiple-testing correction, and the count is here so that a layer
            which does can read a number that was aggregated per question rather
            than across unrelated ones.
        """
        return len(self.scenarios)

    @property
    def is_data_dependent(self) -> bool:
        """Return whether any scenario was chosen after inspecting performance."""
        return any(item.provenance is Provenance.DATA_DEPENDENT for item in self.scenarios)

    @property
    def is_undeclared(self) -> bool:
        """Return whether any scenario did not say where it came from."""
        return any(item.provenance is Provenance.UNDECLARED for item in self.scenarios)

    def declaring(self, provenance: Provenance) -> RobustnessExperiment:
        """Return a copy declaring where every configuration came from.

        Args:
            provenance: The declaration, applied to the experiment and to every
                scenario that did not declare its own.

        Returns:
            A new experiment; this one is unchanged.
        """
        return replace(
            self,
            provenance=provenance,
            scenarios=tuple(
                item if item.provenance is not Provenance.UNDECLARED else item.declaring(provenance)
                for item in self.scenarios
            ),
        )

    def fingerprint(self) -> str:
        """Return a content digest over the whole experiment.

        Returns:
            A hex digest over the name, the family, the provenance, the check and
            every scenario's own fingerprint, taken in the scenarios' stable order.
            The notes are excluded.
        """
        return hash_value(
            {
                "name": self.name,
                "family": self.family.value,
                "provenance": self.provenance.value,
                "check_id": self.check_id,
                "scenarios": [item.fingerprint() for item in self.scenarios],
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the experiment as a JSON-ready mapping.

        Returns:
            Every field plus the trial count and the fingerprint.
        """
        return {
            "name": self.name,
            "family": self.family.value,
            "provenance": self.provenance.value,
            "check_id": self.check_id,
            "description": self.description,
            "trial_count": self.trial_count,
            "scenarios": [item.describe() for item in self.scenarios],
            "notes": dict(sorted(self.notes.items())),
            "fingerprint": self.fingerprint(),
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.name} ({self.family.value}, {len(self.scenarios)} scenario(s))"

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return (
            f"RobustnessExperiment(name={self.name!r}, family={self.family.value!r}, "
            f"scenarios={len(self.scenarios)})"
        )
