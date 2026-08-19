"""What a perturbation is given, with every measurement computed once.

A :class:`RobustnessContext` is the working object of the module. The
:class:`~aqrp.robustness.baseline.Baseline` is the *record* - identifiers, digests,
no columns - and this is what actually holds the equity curve, the trades, the
caller's label arrays, the recorded order stream and the cost models the caller
registered by name.

Four properties matter.

**Everything a scenario may read is registered by name, in advance.** A cost model
is looked up by the key its specification names; a supplied result likewise; a
label array likewise. That is what lets a :class:`PerturbationSpec` stay a *value*
- fingerprintable, storable, re-runnable - while still reaching a live
``TransactionCostModel``. A specification that carried the model itself could not
be stored, and a scenario nobody can re-run is not evidence.

**A measurement happens once per distinct view.** Ninety scenarios over one
baseline measure the baseline once, not ninety times, and two scenarios that
derive the same view share a measurement. The memo is keyed on the view's content
digest and the run's statistics configuration, so it can never serve one view's
numbers for another - the same rule Module 019's own cache follows, for the same
reason.

**The context is per-analysis and never global.** It is constructed, handed to an
analyser, and discarded. A module-level context shared by every caller in a
process is a context whose contents depend on what else the process happened to
do, which is the failure Module 017, 018 and 019 each avoided by the same means.

**It reads; it never writes.** No method here mutates the observations, the
trades, the order stream or the supplied results. Every perturbation returns a
derived view, and the source is exactly as it was afterwards - which is what makes
it safe to run ninety scenarios over one result and still quote the original.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import numpy as np  # noqa: TC002 - read at runtime by instants()

from aqrp.robustness.errors import BaselineError
from aqrp.statistics.analyzer import PerformanceAnalyzer
from aqrp.statistics.observations import Observations  # noqa: TC001 - a runtime field type
from aqrp.statistics.request import PerformanceRequest

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from aqrp.execution.costing import TransactionCostModel
    from aqrp.execution.recosting import OrderStream
    from aqrp.robustness.baseline import Baseline
    from aqrp.robustness.config import RobustnessConfig
    from aqrp.statistics.result import PerformanceResult
    from aqrp.validation.report import ValidationReport

__all__ = ["RobustnessContext"]


@dataclass(slots=True)
class RobustnessContext:
    """The baseline's data, the caller's inputs, and one measurement per view.

    Attributes:
        baseline: The immutable record every scenario is compared against.
        observations: The baseline's own normalised columns. Read, never written.
        config: The policy the run is under.
        labels: Named label arrays, one label per observation. ``regime`` and
            ``session`` are the usual names and neither is special: this module
            derives no regime and no session boundary, because a regime it
            discovered would be a regime chosen because a strategy did well in it.
        order_stream: The recorded order stream, when the caller extracted one with
            :func:`~aqrp.execution.recosting.order_stream_from_result`. Required by
            every re-costing scenario and by nothing else.
        cost_models: Cost models registered by name, for a re-costing scenario to
            look up. Supplied by the caller: this module runs no cost model of its
            own and Module 014 owns what trading costs.
        supplied: Completed results registered by name, normalised. The only route
            by which a parameter configuration enters an analysis - this module
            does not run strategies.
        validation: The Module 018 report over the dataset, when there was one.
            Read by the data-quality scenarios to turn a named rule into an
            explicit set of excluded instants.
        analyzer: The Module 019 analyser. Built from the run's statistics
            configuration when not supplied.

    Example:
        >>> import numpy as np
        >>> from aqrp.robustness.baseline import Baseline
        >>> from aqrp.robustness.config import RobustnessConfig
        >>> from aqrp.statistics.observations import Observations
        >>> series = Observations.of(
        ...     timestamps=np.array(["2026-01-01", "2026-01-02"], dtype="datetime64[ns]"),
        ...     equity=[100.0, 110.0],
        ... )
        >>> context = RobustnessContext.of(series, config=RobustnessConfig())
        >>> len(context.observations)
        2
        >>> context.has_trades
        False
        >>> context.measure(series) is context.measure(series)
        True
    """

    baseline: Baseline
    observations: Observations
    config: RobustnessConfig
    labels: dict[str, tuple[str, ...]] = field(default_factory=dict)
    order_stream: OrderStream | None = None
    cost_models: dict[str, TransactionCostModel] = field(default_factory=dict)
    supplied: dict[str, Observations] = field(default_factory=dict)
    validation: ValidationReport | None = None
    analyzer: PerformanceAnalyzer | None = None
    _measurements: dict[str, PerformanceResult] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        """Check the label arrays cover the observations and build the analyser.

        Raises:
            BaselineError: If a label array does not hold one label per
                observation. Refused rather than broadcast or truncated: a regime
                array one element short silently shifts every label by one
                observation, and every number derived from it looks entirely
                reasonable.
        """
        rows = len(self.observations)
        for name, values in self.labels.items():
            if len(values) != rows:
                message = "a label array must hold one label per observation"
                raise BaselineError(
                    message,
                    context={"label_set": name, "labels": len(values), "observations": rows},
                )
        if self.analyzer is None:
            self.analyzer = PerformanceAnalyzer(self.config.statistics)

    @classmethod
    def of(
        cls,
        observations: Observations,
        *,
        config: RobustnessConfig,
        baseline: Baseline | None = None,
        **inputs: Any,
    ) -> RobustnessContext:
        """Build a context over a normalised source.

        Args:
            observations: The baseline's columns. Read, never modified.
            config: The policy the run is under.
            baseline: The record, derived from the observations when omitted.
            **inputs: ``labels``, ``order_stream``, ``cost_models``, ``supplied``,
                ``validation`` or ``analyzer``.

        Returns:
            The context.
        """
        from aqrp.robustness.baseline import Baseline as BaselineModel  # noqa: PLC0415

        record = baseline if baseline is not None else BaselineModel.of(observations)
        return cls(baseline=record, observations=observations, config=config, **inputs)

    # ------------------------------------------------------------- what is here

    @property
    def has_trades(self) -> bool:
        """Return whether the baseline recorded any completed trade."""
        return bool(self.observations.trades)

    @property
    def has_order_stream(self) -> bool:
        """Return whether a recorded order stream is available for re-costing."""
        return self.order_stream is not None and bool(len(self.order_stream))

    @property
    def has_validation(self) -> bool:
        """Return whether a Module 018 report was supplied."""
        return self.validation is not None

    def recorded_costs(self) -> frozenset[str]:
        """Return which cost components the source actually recorded.

        Returns:
            The component names. A scenario scaling a component absent from this
            set is *skipped* with that as its reason rather than scaling a zero: a
            backtest result nets market impact and venue fees into its fill prices,
            and "impact x 2" over one of those is a multiplier on a number nobody
            measured.
        """
        return frozenset(component.value for component in self.observations.costs.recorded)

    def label_array(self, name: str) -> tuple[str, ...]:
        """Return one caller-supplied label array.

        Args:
            name: Which array - ``regime``, ``session``, or any name the caller
                registered.

        Returns:
            One label per observation.

        Raises:
            BaselineError: If the caller registered no such array. Refused rather
                than defaulted to an empty selection, which would report a regime
                scenario as "undefined" when the real fault is that nobody supplied
                the labels.
        """
        found = self.labels.get(name)
        if found is None:
            if name == "session" and self.observations.session_ids:
                return self.observations.session_ids
            message = "no label array was registered under that name"
            raise BaselineError(
                message,
                context={"label_set": name, "available": sorted(self.labels)},
            )
        return found

    def cost_model(self, key: str) -> TransactionCostModel:
        """Return one caller-registered cost model.

        Args:
            key: The name it was registered under.

        Returns:
            The model.

        Raises:
            BaselineError: If nothing is registered under the key.
        """
        found = self.cost_models.get(key)
        if found is None:
            message = "no cost model was registered under that name"
            raise BaselineError(
                message, context={"model_key": key, "available": sorted(self.cost_models)}
            )
        return found

    def supplied_result(self, key: str) -> Observations:
        """Return one caller-registered completed result.

        Args:
            key: The name it was registered under.

        Returns:
            The normalised observations.

        Raises:
            BaselineError: If nothing is registered under the key.
        """
        found = self.supplied.get(key)
        if found is None:
            message = "no completed result was registered under that name"
            raise BaselineError(
                message, context={"source_key": key, "available": sorted(self.supplied)}
            )
        return found

    def instants(self) -> NDArray[np.datetime64]:
        """Return the baseline's instants, as a read-only view.

        Returns:
            The timestamp column. Marked non-writeable, so a perturbation that
            tried to alter the baseline in place would raise rather than corrupt
            every scenario that ran after it.
        """
        column = self.observations.timestamps.view()
        column.flags.writeable = False
        return column

    # -------------------------------------------------------------- measurement

    def measure(self, observations: Observations) -> PerformanceResult:
        """Measure one view under the run's statistics conventions.

        Args:
            observations: The view to measure - the baseline, or a derived view.

        Returns:
            The Module 019 result. Memoised on the view's content digest, so
            ninety scenarios over one baseline measure the baseline once and two
            scenarios deriving the same view share a measurement.

            The memo can never serve one view's numbers for another: the key
            covers the digest over every measured column, which is precisely what
            distinguishes two views that a source identifier alone would not.
        """
        assert self.analyzer is not None  # noqa: S101 - established in __post_init__
        key = f"{observations.identity.source_id}|{observations.content_digest()}"
        found = self._measurements.get(key)
        if found is not None:
            return found
        result = self.analyzer.analyze(
            PerformanceRequest(
                observations=observations,
                config=self.config.statistics,
                metrics=self.config.metric_set,
                sides=False,
            )
        )
        self._measurements[key] = result
        return result

    def measured_views(self) -> int:
        """Return how many distinct views have been measured.

        Returns:
            The memo's size. What a run's execution metadata records, so a reader
            can see that a hundred scenarios cost forty measurements rather than a
            hundred.
        """
        return len(self._measurements)

    def describe(self) -> dict[str, Any]:
        """Return what the context holds, as a JSON-ready mapping.

        Returns:
            The baseline, the counts and which optional inputs the caller supplied.
            Which inputs are *absent* is the useful half: a robustness report whose
            cost scenarios were all skipped is explained by "no order stream and no
            recorded spread", and that has to be visible.
        """
        return {
            "baseline": self.baseline.describe(),
            "observations": len(self.observations),
            "trades": len(self.observations.trades),
            "recorded_costs": sorted(self.recorded_costs()),
            "label_sets": sorted(self.labels),
            "has_order_stream": self.has_order_stream,
            "cost_models": sorted(self.cost_models),
            "supplied_results": sorted(self.supplied),
            "validation_report": (
                self.validation.report_id if self.validation is not None else None
            ),
            "measured_views": self.measured_views(),
        }

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return (
            f"RobustnessContext(baseline={self.baseline.baseline_id!r}, "
            f"observations={len(self.observations)}, trades={len(self.observations.trades)})"
        )
