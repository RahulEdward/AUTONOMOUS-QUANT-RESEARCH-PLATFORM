"""What a caller asked to have tested, as one recordable value.

A :class:`RobustnessRequest` carries the context, the experiments and the
configuration - and nothing else. It fingerprints, it serialises, and it reads no
clock, which is what lets a result identity be derived *before* the run rather
than after it. That ordering matters: a cache has to look a result up before
producing it, and an identity that depended on the numbers could not be looked up
at all.

**The caller names everything.** Which experiments, which scenarios, which metrics,
which conventions, which thresholds. This module supplies no experiment, invents
no scenario and applies no threshold. Every default here is either "the whole
declared set" - the registry's checks - or "none of them" - no thresholds, no
supplied results, no regime labels - and never "the one that suits".

**Nothing is ranked.** The request has no notion of a primary metric, a sort order,
an objective or a comparison between two strategies. Experiments come back in
identifier order; scenarios come back in identifier order; and nothing anywhere
returns "the best".
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from aqrp.robustness.config import RobustnessConfig
from aqrp.robustness.errors import RobustnessConfigError
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Sequence

    from aqrp.robustness.context import RobustnessContext
    from aqrp.robustness.experiment import RobustnessExperiment

__all__ = ["REQUEST_ID_PREFIX", "RobustnessRequest"]

#: Prefix on every robustness request identifier.
REQUEST_ID_PREFIX: str = "rq-"


@dataclass(frozen=True, slots=True, kw_only=True)
class RobustnessRequest:
    """One robustness analysis, fully specified.

    Attributes:
        context: The baseline's data and the caller's registered inputs.
        experiments: The questions to answer, held in fingerprint order so two
            requests built in different orders fingerprint identically.
        config: The policy to run under. Taken from the context when omitted, so a
            request and the context it runs against cannot disagree about which
            metrics are measured.
        name: A label for the analysis, for a human reader.

    Example:
        >>> import numpy as np
        >>> from aqrp.robustness.context import RobustnessContext
        >>> from aqrp.robustness.enums import CheckFamily, Provenance
        >>> from aqrp.robustness.experiment import RobustnessExperiment
        >>> from aqrp.robustness.spec import PerturbationSpec
        >>> from aqrp.statistics.observations import Observations
        >>> series = Observations.of(
        ...     timestamps=np.array(["2026-01-01", "2026-01-02"], dtype="datetime64[ns]"),
        ...     equity=[100.0, 110.0],
        ... )
        >>> context = RobustnessContext.of(series, config=RobustnessConfig())
        >>> experiment = RobustnessExperiment.of(
        ...     name="windows",
        ...     family=CheckFamily.SAMPLE_STABILITY,
        ...     scenarios=[PerturbationSpec.index_window(0, 2, name="first half")],
        ...     provenance=Provenance.USER_SPECIFIED,
        ... )
        >>> request = RobustnessRequest(context=context, experiments=(experiment,))
        >>> request.request_id.startswith("rq-")
        True
        >>> request.scenario_count
        1
    """

    context: RobustnessContext
    experiments: tuple[RobustnessExperiment, ...] = ()
    config: RobustnessConfig = field(default_factory=RobustnessConfig)
    name: str = ""

    def __post_init__(self) -> None:
        """Order the experiments and check they can be told apart.

        Raises:
            RobustnessConfigError: If two experiments claim one name. Refused for
                the reason two scenarios in one experiment may not: a report's
                sections are identified by name to a reader, and two sections
                called "cost sensitivity" is a document nobody can act on.
        """
        names = [item.name for item in self.experiments]
        duplicated = sorted({item for item in names if names.count(item) > 1})
        if duplicated:
            message = "two experiments in one request claim the same name"
            raise RobustnessConfigError(message, context={"names": duplicated})
        object.__setattr__(
            self,
            "experiments",
            tuple(sorted(self.experiments, key=lambda item: (item.name, item.fingerprint()))),
        )

    @classmethod
    def of(
        cls,
        context: RobustnessContext,
        experiments: Sequence[RobustnessExperiment],
        **overrides: Any,
    ) -> RobustnessRequest:
        """Build a request over a context and the experiments to run on it.

        Args:
            context: The baseline's data and the caller's registered inputs.
            experiments: The questions to answer.
            **overrides: ``config`` or ``name``.

        Returns:
            The request, carrying the context's own configuration when the caller
            did not name one.
        """
        overrides.setdefault("config", context.config)
        return cls(context=context, experiments=tuple(experiments), **overrides)

    def adding(self, experiment: RobustnessExperiment) -> RobustnessRequest:
        """Return a copy with one more experiment.

        Args:
            experiment: The question to add.

        Returns:
            A new request; this one is unchanged.
        """
        return replace(self, experiments=(*self.experiments, experiment))

    @property
    def scenario_count(self) -> int:
        """Return how many scenarios the request will evaluate."""
        return sum(len(item) for item in self.experiments)

    @property
    def trial_count(self) -> int:
        """Return the total number of configurations evaluated across the run.

        Returns:
            The scenario count. Reported so a reader knows how many comparisons
            the report rests on; no correction is applied to anything on the
            strength of it, and the limitation is documented on the result.
        """
        return self.scenario_count

    def fingerprint(self) -> str:
        """Return a content digest over everything the request asks for.

        Returns:
            A hex digest over the baseline's identity, the configuration and every
            experiment. No clock is read, and no measured value reaches it - which
            is what lets the result identity be derived before the run.
        """
        return hash_value(
            {
                "baseline": self.context.baseline.fingerprint(),
                "config": self.config.fingerprint(),
                "experiments": [item.fingerprint() for item in self.experiments],
            }
        )

    @property
    def request_id(self) -> str:
        """Return the request's deterministic identifier.

        Returns:
            The fingerprint under the ``rq-`` prefix. Two requests that would
            produce the same result share it.
        """
        return f"{REQUEST_ID_PREFIX}{self.fingerprint()}"

    def describe(self) -> dict[str, Any]:
        """Return the request as a JSON-ready mapping.

        Returns:
            What was asked for, never the columns themselves: a ten-million-point
            equity curve does not belong in a request record, and the baseline's
            digest identifies it exactly.
        """
        return {
            "request_id": self.request_id,
            "name": self.name,
            "baseline": self.context.baseline.describe(),
            "config": self.config.describe(),
            "experiments": [item.describe() for item in self.experiments],
            "scenario_count": self.scenario_count,
            "inputs": self.context.describe(),
        }

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return (
            f"RobustnessRequest(baseline={self.context.baseline.baseline_id!r}, "
            f"experiments={len(self.experiments)}, scenarios={self.scenario_count})"
        )
