"""The one immutable thing every scenario is measured against.

A robustness analysis is a set of comparisons, and a comparison needs a fixed
point. :class:`Baseline` is that fixed point: it names which result was tested,
which strategy produced it, which dataset it was produced over, which validation
report certified the dataset, and which statistics configuration measured it.

Three properties matter more than what it holds.

**It is never silently replaced.** Every scenario in a result carries the same
``baseline_id``, and the analyser refuses a scenario derived from a different one.
A robustness report whose baseline moved partway through is a table of numbers
that cannot be compared with each other, and nothing in the table says so.

**It identifies rather than contains.** The baseline holds the source's
:class:`~aqrp.statistics.observations.SourceRef`, its column digest, the strategy
fingerprint, the dataset identifiers - not the ten-million-point curve. The
observations travel on the :class:`~aqrp.robustness.context.RobustnessContext`,
which is the working object; the baseline is the record, and a record that carried
its own gigabyte could not be stored beside a result.

**Nothing in this package writes through it.** A perturbation reads the baseline
and returns a *derived view*. The source :class:`~aqrp.engine.result.BacktestResult`,
the source :class:`~aqrp.statistics.result.PerformanceResult`, the
:class:`~aqrp.strategies.spec.StrategySpec` and the dataset are untouched by every
code path here - which is what makes it safe to run ninety scenarios over one
result and quote the ninety-first as the original.

**What the baseline does not assert.** It does not say the source is good, or
correct, or worth testing. It says which source this was. A baseline over a
result somebody produced by looking at a hundred parameter sets is a perfectly
valid baseline and a perfectly invalid piece of evidence, and the field that says
which is :class:`~aqrp.robustness.enums.Provenance` on the scenarios, not
anything here.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final

from aqrp.robustness.errors import BaselineError
from aqrp.statistics.observations import Observations, SourceRef, observations_from_backtest
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Sequence

    from aqrp.datasets.identity import DatasetIdentity
    from aqrp.engine.result import BacktestResult
    from aqrp.execution.costing import CostBreakdown
    from aqrp.statistics.result import PerformanceResult
    from aqrp.strategies.spec import StrategySpec
    from aqrp.validation.report import ValidationReport

__all__ = ["BASELINE_ID_PREFIX", "Baseline"]

#: Prefix on every baseline identifier, so that one appearing in a log line is
#: recognisable without its column name.
BASELINE_ID_PREFIX: Final[str] = "bl-"


@dataclass(frozen=True, slots=True, kw_only=True)
class Baseline:
    """What every scenario in one analysis is compared against.

    Attributes:
        source: Which result was tested, and which version of it.
        source_digest: A digest over the measured columns. In the identity because
            two results sharing an identifier and holding different numbers are
            the one confusion an identifier alone cannot prevent.
        source_result_id: The Module 019 ``ps-`` identifier of the performance
            measurement over this source, when the caller already has one. Empty
            otherwise; the analyser measures the baseline itself and records what
            it produced.
        strategy_id: Which strategy produced the source, empty when the caller did
            not say.
        strategy_version: Which revision of its code.
        strategy_fingerprint: The whole strategy configuration's digest - the
            parameters, the universe and the declared dependencies. This is what
            makes "the same strategy" a checkable claim rather than a name.
        dataset_id: The dataset the source was produced over.
        dataset_version: Which build of it. Separate from the identifier because a
            restated source produces the same dataset and a different build, and
            two results over different builds are not comparable.
        validation_report_id: The Module 018 ``vr-`` report that certified the
            dataset, when there was one.
        validation_status: That report's verdict, as a string.
        currency: The currency every monetary figure is expressed in.
        labels: Free-form caller annotations. Excluded from the identity, because
            a label is a note for a reader and not a fact a comparison depends on.

    Example:
        >>> from aqrp.statistics.observations import SourceRef
        >>> baseline = Baseline(
        ...     source=SourceRef(source_id="run-1", source_version="1", kind="backtest"),
        ...     strategy_id="ma_crossover",
        ... )
        >>> baseline.baseline_id.startswith("bl-")
        True
        >>> baseline.is_same_baseline(baseline)
        True
        >>> str(baseline)
        'bl-... over backtest run-1 @ 1'
    """

    source: SourceRef
    source_digest: str = ""
    source_result_id: str = ""
    strategy_id: str = ""
    strategy_version: str = ""
    strategy_fingerprint: str = ""
    dataset_id: str = ""
    dataset_version: str = ""
    validation_report_id: str = ""
    validation_status: str = ""
    currency: str = ""
    labels: dict[str, str] = field(default_factory=dict, compare=False)

    def __post_init__(self) -> None:
        """Take the currency from the source when the caller did not name one."""
        if not self.currency:
            object.__setattr__(self, "currency", self.source.currency)

    @classmethod
    def of(
        cls,
        observations: Observations,
        *,
        strategy: StrategySpec | None = None,
        dataset: DatasetIdentity | None = None,
        validation: ValidationReport | None = None,
        measurement: PerformanceResult | None = None,
        **overrides: Any,
    ) -> Baseline:
        """Build a baseline from a normalised source and whatever else is known.

        Args:
            observations: The normalised source result. Read, never modified.
            strategy: The strategy configuration that produced it, when the caller
                has it. Supplied rather than inferred: a source result does not
                carry an executable strategy, and a baseline that guessed one
                would let two analyses over different rules share an identity.
            dataset: The dataset the source was produced over, when known.
            validation: The Module 018 report that certified the dataset, when
                there was one. Its verdict is recorded here so that a robustness
                report over data nobody validated says so rather than omitting it.
            measurement: A Module 019 measurement of the same source, when the
                caller already has one.
            **overrides: Any other field of the baseline.

        Returns:
            The baseline.

        Raises:
            BaselineError: If the source holds no observation. A robustness
                analysis over nothing produces a table of undefined scenarios and
                a reader who has to work out why.
        """
        if not len(observations):
            message = "a baseline needs at least one observation"
            raise BaselineError(message, context={"source": observations.identity.source_id})
        if strategy is not None:
            identity = strategy.identity
            overrides.setdefault("strategy_id", identity.strategy_id)
            overrides.setdefault("strategy_version", identity.version)
            overrides.setdefault("strategy_fingerprint", identity.fingerprint())
        if dataset is not None:
            overrides.setdefault("dataset_id", dataset.dataset_id)
            overrides.setdefault("dataset_version", dataset.dataset_version)
        if validation is not None:
            overrides.setdefault("validation_report_id", validation.report_id)
            overrides.setdefault("validation_status", str(validation.status))
        if measurement is not None:
            overrides.setdefault("source_result_id", measurement.identity.result_id)
        return cls(
            source=observations.identity,
            source_digest=observations.content_digest(),
            **overrides,
        )

    @classmethod
    def from_backtest(
        cls,
        result: BacktestResult,
        *,
        breakdowns: Sequence[CostBreakdown] | None = None,
        session_ids: Sequence[str] = (),
        **overrides: Any,
    ) -> tuple[Baseline, Observations]:
        """Build a baseline and its observations from a completed backtest.

        Args:
            result: The completed run. Read, never modified.
            breakdowns: Module 014 cost breakdowns for the same run, when the
                caller has them. Without them, market impact and venue fees are
                unrecorded, so a scenario that scales either is refused with that
                as its reason rather than scaling a zero.
            session_ids: A session label per observation, when the caller has
                labelled the replay.
            **overrides: Any other field of the baseline - the strategy, the
                dataset, the validation report.

        Returns:
            The baseline and the normalised observations, which the caller hands
            to a :class:`~aqrp.robustness.context.RobustnessContext`.
        """
        observations = observations_from_backtest(
            result, breakdowns=breakdowns, session_ids=session_ids
        )
        return cls.of(observations, **overrides), observations

    @property
    def baseline_id(self) -> str:
        """Return the baseline's deterministic identifier.

        Returns:
            The fingerprint under the ``bl-`` prefix. Two baselines naming the
            same source, strategy, dataset and validation report share it.
        """
        return f"{BASELINE_ID_PREFIX}{self.fingerprint()}"

    def is_same_baseline(self, other: Baseline) -> bool:
        """Return whether two baselines pin down the same fixed point.

        Args:
            other: The baseline to compare against.

        Returns:
            ``True`` when the identifiers match. What the analyser checks before
            admitting a scenario: a report whose baseline moved partway through is
            a table whose rows cannot be compared with each other.
        """
        return self.baseline_id == other.baseline_id

    def differences(self, other: Baseline) -> tuple[str, ...]:
        """Return the fields in which two baselines disagree.

        Args:
            other: The baseline to compare against.

        Returns:
            The differing field names, sorted. The first thing to look at when two
            analyses that should have shared a baseline did not, and it answers
            directly rather than leaving a reader to diff two digests by eye.
        """
        mine = self.describe()
        theirs = other.describe()
        return tuple(sorted(key for key in mine if mine[key] != theirs.get(key)))

    def fingerprint(self) -> str:
        """Return a content digest over everything that identifies the baseline.

        Returns:
            A hex digest over the source's identity and version, the column
            digest, the strategy fingerprint, the dataset identity and version and
            the validation report. The labels are excluded: a note for a reader
            must not change what a scenario is compared against.
        """
        return hash_value(
            {
                "source_id": self.source.source_id,
                "source_version": self.source.source_version,
                "source_kind": self.source.kind,
                "source_digest": self.source_digest,
                "strategy_id": self.strategy_id,
                "strategy_version": self.strategy_version,
                "strategy_fingerprint": self.strategy_fingerprint,
                "dataset_id": self.dataset_id,
                "dataset_version": self.dataset_version,
                "validation_report_id": self.validation_report_id,
                "currency": self.currency,
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the baseline as a JSON-ready mapping.

        Returns:
            Every identifying field plus the derived identifier. Not the columns:
            a ten-million-point equity curve does not belong in a baseline record,
            and its digest identifies it exactly.
        """
        return {
            "baseline_id": self.baseline_id,
            "source": self.source.describe(),
            "source_digest": self.source_digest,
            "source_result_id": self.source_result_id,
            "strategy_id": self.strategy_id,
            "strategy_version": self.strategy_version,
            "strategy_fingerprint": self.strategy_fingerprint,
            "dataset_id": self.dataset_id,
            "dataset_version": self.dataset_version,
            "validation_report_id": self.validation_report_id,
            "validation_status": self.validation_status,
            "currency": self.currency,
            "labels": dict(sorted(self.labels.items())),
        }

    def lines(self) -> tuple[str, ...]:
        """Return the baseline as human-readable lines.

        Returns:
            One line per identifying fact that was supplied. A fact the caller did
            not supply is rendered as ``not recorded`` rather than omitted,
            because "no dataset identity" is itself worth a reader's attention.
        """
        unknown = "not recorded"
        return (
            f"baseline       {self.baseline_id}",
            f"source         {self.source}",
            f"strategy       {self.strategy_id or unknown}"
            + (f"@{self.strategy_version}" if self.strategy_version else ""),
            f"dataset        {self.dataset_id or unknown}"
            + (f" @ {self.dataset_version}" if self.dataset_version else ""),
            f"validation     {self.validation_status or unknown}",
            f"currency       {self.currency}",
        )

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.baseline_id} over {self.source}"

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return (
            f"Baseline(source={self.source.source_id!r}, "
            f"strategy={self.strategy_id or None!r}, dataset={self.dataset_id or None!r})"
        )
