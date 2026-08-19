"""The live objects a run executes against, kept apart from the values that identify it.

A :class:`~aqrp.optimization.spec.OptimizationSpec` is a value: frozen, small,
fingerprintable, serialisable, and enough to say what a run *was*. It holds no bars,
no strategy object and no analyser, because none of those can be fingerprinted or
written to a record. Those live here, in the context, and the split is what lets an
optimisation record its whole identity without carrying a gigabyte of market data
around inside it.

**The context supplies exactly four things.** The data for each declared segment;
the factory that turns a configuration into a Module 016 strategy; the Module 019
conventions every metric is measured under; and the Module 013/014/015 configuration
the backtests run under. Optionally it also supplies the Module 020 robustness
configuration and experiments, and a cache.

**The strategy factory belongs to the caller, and that is the boundary.** This
module never invents a strategy, never edits one, and never decides what a parameter
means. It hands a resolved :class:`~aqrp.optimization.space.Configuration` to a
callable the caller wrote, and whatever comes back is run unchanged by Module 013. A
factory that ignored the configuration would produce four hundred identical
backtests, and the run would say so - four hundred candidates sharing one
measurement is visible in the record.

**The execution configuration is fingerprinted, honestly.** Each backtest option is
asked for its own ``fingerprint()`` - the convention Module 013's cost models, risk
controls and sizers already follow - and anything that has none contributes its class
name and is listed in the context's warnings. A caller who needs the fingerprint to
be exact supplies ``execution_fingerprint`` themselves. The alternative - hashing a
``repr`` that embeds a memory address - would produce a cache key that changed every
process.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.optimization.errors import OptimizationConfigError
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Callable

    from aqrp.domain.chunks import BarChunk
    from aqrp.engine.specs import TradingSpec
    from aqrp.optimization.cache import EvaluationCache
    from aqrp.optimization.space import Configuration
    from aqrp.robustness.config import RobustnessConfig
    from aqrp.robustness.experiment import RobustnessExperiment
    from aqrp.statistics.config import StatisticsConfig
    from aqrp.strategies.protocol import Strategy
    from aqrp.validation.report import ValidationReport

__all__ = ["OptimizationContext", "SegmentData", "options_fingerprint"]


def options_fingerprint(options: Mapping[str, Any]) -> tuple[str, tuple[str, ...]]:
    """Fingerprint a mapping of backtest options, saying what it could not describe.

    Args:
        options: The keyword arguments handed to Module 013 - the cost model, the
            sizer, the risk controls, the fill timing, the initial balance.

    Returns:
        The digest, and one warning per option that could not describe itself. An
        object carrying ``fingerprint()`` - which every Module 013 cost model, risk
        control and sizer does - contributes its full description; an enumeration or
        a scalar contributes its value; anything else contributes its class name and
        raises a warning, because a digest that silently ignored an option would key
        a cache on less than the thing it is caching.

    Example:
        >>> digest, warnings = options_fingerprint({"initial_balance": 100_000.0})
        >>> digest == options_fingerprint({"initial_balance": 100_000.0})[0]
        True
        >>> warnings
        ()
    """
    described: dict[str, Any] = {}
    warnings: list[str] = []
    for key, value in sorted(options.items()):
        fingerprint = getattr(value, "fingerprint", None)
        if callable(fingerprint):
            described[key] = fingerprint()
        elif isinstance(value, (str, int, float, bool)) or value is None:
            described[key] = value
        elif isinstance(value, (list, tuple)):
            described[key] = [repr(item) for item in value]
        elif isinstance(value, Mapping):
            described[key] = {str(name): repr(item) for name, item in sorted(value.items())}
        else:
            described[key] = type(value).__qualname__
            warnings.append(
                f"the backtest option {key!r} of type {type(value).__qualname__} cannot "
                "describe itself; only its class name is in the execution fingerprint. "
                "Supply execution_fingerprint explicitly for an exact cache key."
            )
    return hash_value(described), tuple(warnings)


@dataclass(frozen=True, slots=True, kw_only=True)
class SegmentData:
    """The data and terms one evaluation segment is measured on.

    Attributes:
        segment_id: Which segment this is, matching the protocol's declaration.
        bars: Module 006 chunks by symbol. Read, never modified.
        specs: Module 013 trading terms by symbol.
        validation: The Module 018 report certifying this segment's dataset, when the
            caller has one. Required under a ``REQUIRED`` validation policy, and the
            run is refused before the first candidate when it is absent.
        options: Backtest options that apply to this segment alone, merged over the
            context's own. A walk-forward fold that starts with a different balance
            declares it here.

    Example:
        >>> data = SegmentData(segment_id="train", bars={})
        >>> data.symbols()
        ()
    """

    segment_id: str
    bars: Mapping[str, BarChunk]
    specs: Mapping[str, TradingSpec] = field(default_factory=dict)
    validation: ValidationReport | None = None
    options: Mapping[str, Any] = field(default_factory=dict)

    def symbols(self) -> tuple[str, ...]:
        """Return the instruments this segment carries, sorted."""
        return tuple(sorted(self.bars))

    def describe(self) -> dict[str, Any]:
        """Return the segment's data as a JSON-ready mapping, without the bars."""
        return {
            "segment_id": self.segment_id,
            "symbols": list(self.symbols()),
            "rows": {symbol: len(chunk) for symbol, chunk in sorted(self.bars.items())},
            "validation_report_id": "" if self.validation is None else self.validation.report_id,
            "options": sorted(self.options),
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class OptimizationContext:
    """What a run executes against: data, a strategy factory, and the conventions.

    Attributes:
        strategy_factory: Turns one resolved configuration into one Module 016
            strategy. The caller's, always: this module has no opinion about what a
            parameter means.
        segments: Segment identifier to its data.
        statistics: The Module 019 conventions every metric is measured under. One
            configuration for the whole run, because candidates measured under
            different conventions are not comparable and a search that compared them
            would be ranking the conventions.
        backtest_options: Keyword arguments handed to Module 013 for every candidate -
            the cost model, the sizer, the risk controls, the fill timing, the seed.
        robustness: The Module 020 configuration, when the robustness gate is on.
        experiments: The Module 020 experiments run for each candidate. Explicitly
            supplied, as that module requires: this one does not invent a perturbation
            any more than it invents an objective.
        cache: An optional bounded evaluation cache.
        execution_fingerprint: An exact digest of the execution configuration, when
            the caller would rather supply one than have it derived.
        strategy_id: The strategy the configurations parameterise, for the run's
            identity.
        strategy_version: Which revision of it.

    Example:
        >>> context = OptimizationContext(
        ...     strategy_factory=lambda configuration: configuration,
        ...     segments={"train": SegmentData(segment_id="train", bars={})},
        ... )
        >>> context.data_for("train").segment_id
        'train'
    """

    strategy_factory: Callable[[Configuration], Strategy]
    segments: Mapping[str, SegmentData]
    statistics: StatisticsConfig | None = None
    backtest_options: Mapping[str, Any] = field(default_factory=dict)
    robustness: RobustnessConfig | None = None
    experiments: tuple[RobustnessExperiment, ...] = ()
    cache: EvaluationCache | None = None
    execution_fingerprint: str = ""
    strategy_id: str = ""
    strategy_version: str = ""

    def data_for(self, segment_id: str) -> SegmentData:
        """Return one segment's data.

        Args:
            segment_id: The identifier.

        Returns:
            The data.

        Raises:
            OptimizationConfigError: If the context carries nothing for the segment.
                Refused rather than measured on whatever data happens to be first: a
                run that silently evaluated its validation segment on its training
                bars would report an out-of-sample number that is nothing of the kind.
        """
        found = self.segments.get(segment_id)
        if found is None:
            message = "the context carries no data for this evaluation segment"
            raise OptimizationConfigError(
                message,
                context={"segment_id": segment_id, "supplied": sorted(self.segments)},
            )
        return found

    def options_for(self, segment_id: str) -> dict[str, Any]:
        """Return the backtest options in force for one segment.

        Args:
            segment_id: The identifier.

        Returns:
            The run-wide options with the segment's own merged over them.
        """
        return {**dict(self.backtest_options), **dict(self.data_for(segment_id).options)}

    def build(self, configuration: Configuration) -> Strategy:
        """Turn one configuration into one strategy.

        Args:
            configuration: The resolved point in the space.

        Returns:
            Whatever the caller's factory returns, unchanged. This module never
            edits it, never overrides a parameter it was given and never substitutes
            one it prefers.
        """
        return self.strategy_factory(configuration)

    def execution_digest(self, segment_id: str) -> tuple[str, tuple[str, ...]]:
        """Return the digest of the execution configuration for one segment.

        Args:
            segment_id: The identifier.

        Returns:
            The digest and any warnings about options that could not describe
            themselves. When the caller supplied ``execution_fingerprint`` it is
            returned as-is, with no warnings, because an exact digest supplied by the
            caller needs no caveat.
        """
        if self.execution_fingerprint:
            return self.execution_fingerprint, ()
        return options_fingerprint(self.options_for(segment_id))

    def statistics_config_id(self) -> str:
        """Return the Module 019 configuration identifier, or an empty string."""
        return "" if self.statistics is None else self.statistics.config_id

    def fingerprint(self) -> str:
        """Return the digest of everything in the context that changes a number.

        Returns:
            A hex digest over the statistics conventions, the execution
            configuration of every segment, the robustness configuration and the
            experiments. The data itself is covered by the dataset identity and
            version on each :class:`~aqrp.optimization.evaluation.EvaluationSegment`,
            which is where a dataset's identity belongs.
        """
        return hash_value(
            {
                "statistics": self.statistics_config_id(),
                "execution": {
                    segment_id: self.execution_digest(segment_id)[0]
                    for segment_id in sorted(self.segments)
                },
                "robustness": None if self.robustness is None else self.robustness.fingerprint(),
                "experiments": sorted(item.fingerprint() for item in self.experiments),
                "strategy": f"{self.strategy_id}@{self.strategy_version}",
            }
        )

    def warnings(self) -> tuple[str, ...]:
        """Return every warning the execution configuration raised, de-duplicated."""
        found: list[str] = []
        for segment_id in sorted(self.segments):
            for warning in self.execution_digest(segment_id)[1]:
                if warning not in found:
                    found.append(warning)
        return tuple(found)

    def describe(self) -> dict[str, Any]:
        """Return the context as a JSON-ready mapping, without any market data."""
        return {
            "segments": [self.segments[key].describe() for key in sorted(self.segments)],
            "statistics_config_id": self.statistics_config_id(),
            "execution": {
                segment_id: self.execution_digest(segment_id)[0]
                for segment_id in sorted(self.segments)
            },
            "robustness_config_id": "" if self.robustness is None else self.robustness.config_id,
            "experiments": [item.name for item in self.experiments],
            "strategy_id": self.strategy_id,
            "strategy_version": self.strategy_version,
            "cache": self.cache is not None,
            "warnings": list(self.warnings()),
            "fingerprint": self.fingerprint(),
        }
