"""What a perturbation is, and what a check is, as values a report can carry.

Two specifications live here and they answer different questions.

:class:`PerturbationSpec` says **what this scenario does**: a kind from a closed
vocabulary, a parameter mapping, a provenance and a name. It is a *value* -
frozen, fingerprintable, serialisable, holding no callable and no live object -
and that is the property the whole module rests on. A scenario reproducible from
its recorded configuration is a scenario somebody can re-run in two years; a
scenario configured by a lambda is a row in a table nobody can check.

:class:`RobustnessSpec` says **what this check is**: a stable identifier, the
family it belongs to, what it reads from the baseline, one sentence defining it,
and its own version. It is the counterpart of Module 019's
:class:`~aqrp.statistics.spec.MetricSpec` and Module 018's ``RuleSpec``, and it
exists for the same reason: ``aqrp robustness list`` must be able to say what a
check means before anybody runs one.

**Every parameter is explicit and every parameter is recorded.** There is no
constructor here that invents a window, a multiplier, a count or a set. The
factory helpers on :class:`PerturbationSpec` are conveniences that check what the
caller supplied and give it a name; each one refuses a malformed value at
construction rather than at run time, because a malformed scenario discovered at
the end of a four-hundred-scenario study has wasted the study.

**Nothing here can generate a search space.** There is no ``sweep``, no ``range``,
no ``grid`` and no ``sample``. A caller who wants nine slippage multipliers builds
nine specifications, and the nine appear individually in the result. That is the
whole anti-optimisation mechanism at this layer: a scenario the caller did not
write down cannot exist.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Final

from aqrp.robustness.enums import (
    CheckFamily,
    PerturbationKind,
    Provenance,
    TradeSelection,
)
from aqrp.robustness.errors import PerturbationSpecError
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from datetime import datetime

    from aqrp.statistics.enums import TradeSide

__all__ = ["CHECK_ID_PREFIX", "PerturbationSpec", "RobustnessSpec"]

#: Prefix on every registered check identifier, so that a check named in a log
#: line is recognisable without its column name.
CHECK_ID_PREFIX: Final[str] = "check."

#: The cost components a multiplier may name. Deliberately the same five Module
#: 019 records, because a multiplier on a component the source never measured is a
#: multiplier on a number that does not exist.
COST_COMPONENTS: Final[frozenset[str]] = frozenset(
    {"commission", "spread", "slippage", "impact", "fees"}
)


@dataclass(frozen=True, slots=True, kw_only=True)
class PerturbationSpec:
    """One perturbation, completely declared.

    Attributes:
        kind: The mechanical operation.
        name: A short label a reader identifies the scenario by. Required: a
            robustness table whose rows are digests is a table nobody reads.
        parameters: Every value the operation needs, as JSON-ready data. Held as a
            mapping rather than as typed fields because the twelve kinds need
            twelve different parameter sets and a union of them would be a class
            with forty optional attributes, thirty-eight of which are ``None`` on
            any given row.
        provenance: Where the configuration came from.
        description: One sentence for a human reader.
        notes: Free-form caller annotations - a ticket, a rationale, the name of
            whoever specified it. Excluded from the fingerprint.

    Example:
        >>> spec = PerturbationSpec.slippage(2.0, name="slippage x2")
        >>> spec.kind.value
        'cost_multiplier'
        >>> spec.parameters["multipliers"]["slippage"]
        2.0
        >>> spec.fingerprint() == PerturbationSpec.slippage(2.0, name="slippage x2").fingerprint()
        True
    """

    kind: PerturbationKind
    name: str
    parameters: dict[str, Any] = field(default_factory=dict)
    provenance: Provenance = Provenance.UNDECLARED
    description: str = ""
    notes: dict[str, str] = field(default_factory=dict, compare=False)

    def __post_init__(self) -> None:
        """Refuse an unnamed perturbation.

        Raises:
            PerturbationSpecError: If the name is empty. A scenario without a name
                is a row in a report that a reader can identify only by its
                digest, and a robustness table nobody can read is a robustness
                table nobody checks.
        """
        if not self.name.strip():
            message = "a perturbation must carry a name a reader can identify it by"
            raise PerturbationSpecError(message, context={"kind": self.kind.value})
        object.__setattr__(self, "name", self.name.strip())

    # ---------------------------------------------------------------- factories

    @classmethod
    def identity(cls, *, name: str = "baseline") -> PerturbationSpec:
        """Build the perturbation that changes nothing.

        Args:
            name: The scenario's label.

        Returns:
            The specification. Present so that a report shows the unperturbed
            numbers in the same table, in the same units and under the same
            conventions as everything they are compared with.
        """
        return cls(
            kind=PerturbationKind.IDENTITY,
            name=name,
            provenance=Provenance.PREDEFINED,
            description="The source's own observations, unaltered.",
        )

    @classmethod
    def date_window(
        cls,
        start: datetime | None,
        end: datetime | None,
        *,
        name: str,
        **overrides: Any,
    ) -> PerturbationSpec:
        """Build a window over an explicit half-open instant range.

        Args:
            start: The first instant to keep, or ``None`` to start at the source's
                own beginning.
            end: The first instant to exclude, or ``None`` to run to the source's
                own end.
            name: The scenario's label.
            **overrides: ``provenance``, ``description`` or ``notes``.

        Returns:
            The specification.

        Raises:
            PerturbationSpecError: If the end is not after the start, or either
                instant is naive. A window whose end precedes its start selects
                nothing, and a scenario that silently selected nothing would be
                reported as undefined rather than as the mistake it is.
        """
        for label, moment in (("start", start), ("end", end)):
            if moment is not None and moment.tzinfo is None:
                message = "a date window must be specified in an explicit timezone"
                raise PerturbationSpecError(
                    message, context={"field": label, "value": moment.isoformat()}
                )
        if start is not None and end is not None and end <= start:
            message = "a date window's end must be after its start"
            raise PerturbationSpecError(
                message, context={"start": start.isoformat(), "end": end.isoformat()}
            )
        return cls(
            kind=PerturbationKind.DATE_WINDOW,
            name=name,
            parameters={
                "start": start.isoformat() if start else None,
                "end": end.isoformat() if end else None,
            },
            **overrides,
        )

    @classmethod
    def index_window(cls, start: int, end: int, *, name: str, **overrides: Any) -> PerturbationSpec:
        """Build a window over an explicit half-open index range.

        Args:
            start: The first observation index to keep.
            end: The first index to exclude.
            name: The scenario's label.
            **overrides: ``provenance``, ``description`` or ``notes``.

        Returns:
            The specification.

        Raises:
            PerturbationSpecError: If the range is negative or empty.
        """
        if start < 0 or end <= start:
            message = "an index window must be a non-empty, non-negative half-open range"
            raise PerturbationSpecError(message, context={"start": start, "end": end})
        return cls(
            kind=PerturbationKind.INDEX_WINDOW,
            name=name,
            parameters={"start": start, "end": end},
            **overrides,
        )

    @classmethod
    def rolling_window(
        cls,
        *,
        length: int,
        step: int,
        offset: int,
        name: str,
        **overrides: Any,
    ) -> PerturbationSpec:
        """Build one window of an explicitly sized, explicitly stepped series.

        Args:
            length: How many observations the window holds.
            step: The stride between consecutive windows, recorded so that a
                reader can see the series this window belongs to.
            offset: This window's ordinal in that series, from zero.
            name: The scenario's label.
            **overrides: ``provenance``, ``description`` or ``notes``.

        Returns:
            The specification. One window, not a series: a caller who wants twelve
            rolling windows builds twelve specifications, and all twelve appear
            individually in the result. There is no constructor here that returns
            a sequence, because a sequence produced by the engine is a set of
            scenarios nobody wrote down.

        Raises:
            PerturbationSpecError: If the length or the step is not positive, or
                the offset is negative.
        """
        if length <= 0 or step <= 0 or offset < 0:
            message = "a rolling window needs a positive length, a positive step and an offset >= 0"
            raise PerturbationSpecError(
                message, context={"length": length, "step": step, "offset": offset}
            )
        return cls(
            kind=PerturbationKind.ROLLING_WINDOW,
            name=name,
            parameters={"length": length, "step": step, "offset": offset},
            **overrides,
        )

    @classmethod
    def labels(
        cls,
        keep: Sequence[str],
        *,
        name: str,
        label_set: str = "regime",
        **overrides: Any,
    ) -> PerturbationSpec:
        """Build a selection over the caller's own observation labels.

        Args:
            keep: The label values to keep.
            name: The scenario's label.
            label_set: Which caller-supplied label array to read - ``regime``,
                ``session``, or any other name the caller registered on the
                context. Named rather than inferred, because a context may carry
                several and a scenario that guessed would be a scenario nobody can
                reproduce.
            **overrides: ``provenance``, ``description`` or ``notes``.

        Returns:
            The specification. The labels are the caller's: this module discovers
            no regime, fits no classifier and infers no session boundary. A regime
            this engine discovered would be a regime chosen because a strategy did
            well in it.

        Raises:
            PerturbationSpecError: If no label was named.
        """
        wanted = tuple(sorted({item for item in keep if item}))
        if not wanted:
            message = "a label subset must name at least one label to keep"
            raise PerturbationSpecError(message, context={"label_set": label_set})
        return cls(
            kind=PerturbationKind.LABEL_SUBSET,
            name=name,
            parameters={"label_set": label_set, "keep": list(wanted)},
            **overrides,
        )

    @classmethod
    def exclude_observations(
        cls,
        *,
        name: str,
        rows: Sequence[int] = (),
        instants: Sequence[datetime] = (),
        ranges: Sequence[tuple[datetime, datetime]] = (),
        **overrides: Any,
    ) -> PerturbationSpec:
        """Build an explicit exclusion of named observations.

        Args:
            name: The scenario's label.
            rows: Observation indices to drop, against the baseline's own
                timeline.
            instants: Instants to drop.
            ranges: Half-open instant ranges to drop.
            **overrides: ``provenance``, ``description`` or ``notes``.

        Returns:
            The specification. Every excluded observation is named here and
            recorded on the scenario. Nothing is removed because removing it
            improved a number, and a reader can see exactly what was taken out.

        Raises:
            PerturbationSpecError: If nothing was named, a row index is negative,
                or a range's end does not follow its start.
        """
        if not rows and not instants and not ranges:
            message = "an exclusion must name the observations it removes"
            raise PerturbationSpecError(message, context={"scenario": name})
        negative = sorted(index for index in rows if index < 0)
        if negative:
            message = "an observation index cannot be negative"
            raise PerturbationSpecError(message, context={"rows": negative})
        for start, end in ranges:
            if end <= start:
                message = "an excluded range's end must be after its start"
                raise PerturbationSpecError(
                    message, context={"start": start.isoformat(), "end": end.isoformat()}
                )
        return cls(
            kind=PerturbationKind.EXCLUDE_OBSERVATIONS,
            name=name,
            parameters={
                "rows": sorted(set(rows)),
                "instants": sorted({moment.isoformat() for moment in instants}),
                "ranges": [[start.isoformat(), end.isoformat()] for start, end in ranges],
            },
            **overrides,
        )

    @classmethod
    def exclude_findings(
        cls,
        *,
        name: str,
        rule_ids: Sequence[str] = (),
        categories: Sequence[str] = (),
        severities: Sequence[str] = (),
        **overrides: Any,
    ) -> PerturbationSpec:
        """Build an exclusion defined by named Module 018 findings.

        Args:
            name: The scenario's label.
            rule_ids: Validation rule identifiers whose findings define the set.
            categories: Finding categories, likewise.
            severities: Finding severities, likewise.
            **overrides: ``provenance``, ``description`` or ``notes``.

        Returns:
            The specification. The set is resolved against the report the caller
            registered on the context, and both the rule identifiers and the
            resolved spans reach the scenario record - so a reader can disagree
            with the exclusion as well as with the strategy.

        Raises:
            PerturbationSpecError: If no selector was named. An exclusion that
                matched every finding in a report would be a scenario nobody
                specified, and one that matched none would be a scenario claiming
                to have tested something it did not.
        """
        if not rule_ids and not categories and not severities:
            message = "a findings-based exclusion must name a rule, a category or a severity"
            raise PerturbationSpecError(message, context={"scenario": name})
        return cls(
            kind=PerturbationKind.EXCLUDE_OBSERVATIONS,
            name=name,
            parameters={
                "rule_ids": sorted({item for item in rule_ids if item}),
                "categories": sorted({item for item in categories if item}),
                "severities": sorted({item for item in severities if item}),
            },
            **overrides,
        )

    @classmethod
    def trades(  # noqa: C901 - one branch per selection rule; splitting it hides the set
        cls,
        selection: TradeSelection,
        *,
        name: str,
        count: int = 0,
        trade_ids: Sequence[str] = (),
        side: TradeSide | None = None,
        symbols: Sequence[str] = (),
        start: datetime | None = None,
        end: datetime | None = None,
        **overrides: Any,
    ) -> PerturbationSpec:
        """Build an explicitly configured trade selection.

        Args:
            selection: The rule. Named by the caller, never chosen by the engine.
            name: The scenario's label.
            count: How many trades a ``TOP_WINNERS`` or ``TOP_LOSERS`` rule
                withholds. Supplied by the caller; nothing here searches for the
                count that produces an interesting answer.
            trade_ids: The identifiers a ``NAMED_TRADES`` or ``LEAVE_ONE_OUT``
                rule withholds.
            side: The side a ``SIDE`` rule keeps.
            symbols: The instruments a ``SYMBOL`` rule keeps.
            start: The first instant a ``PERIOD`` rule withholds from.
            end: The first instant it stops withholding at.
            **overrides: ``provenance``, ``description`` or ``notes``.

        Returns:
            The specification.

        Raises:
            PerturbationSpecError: If the rule's own parameter is missing or
                malformed - a count that is not positive, an empty identifier
                list, a ``LEAVE_ONE_OUT`` naming more than one trade, a period
                with no bounds.
        """
        parameters: dict[str, Any] = {"selection": selection.value}
        match selection:
            case TradeSelection.TOP_WINNERS | TradeSelection.TOP_LOSERS:
                if count <= 0:
                    message = "an influence scenario must withhold a positive number of trades"
                    raise PerturbationSpecError(
                        message, context={"selection": selection.value, "count": count}
                    )
                parameters["count"] = count
            case TradeSelection.NAMED_TRADES | TradeSelection.LEAVE_ONE_OUT:
                wanted = tuple(sorted({item for item in trade_ids if item}))
                if not wanted:
                    message = "a named-trade scenario must name at least one trade"
                    raise PerturbationSpecError(message, context={"selection": selection.value})
                if selection is TradeSelection.LEAVE_ONE_OUT and len(wanted) != 1:
                    message = "a leave-one-out scenario names exactly one trade"
                    raise PerturbationSpecError(message, context={"trade_ids": list(wanted)})
                parameters["trade_ids"] = list(wanted)
            case TradeSelection.SIDE:
                if side is None:
                    message = "a side scenario must name the side it keeps"
                    raise PerturbationSpecError(message, context={"scenario": name})
                parameters["side"] = side.value
            case TradeSelection.SYMBOL:
                wanted = tuple(sorted({item.strip().upper() for item in symbols if item.strip()}))
                if not wanted:
                    message = "a symbol scenario must name at least one instrument"
                    raise PerturbationSpecError(message, context={"scenario": name})
                parameters["symbols"] = list(wanted)
            case TradeSelection.PERIOD:
                if start is None or end is None:
                    message = "a period scenario must name both bounds"
                    raise PerturbationSpecError(message, context={"scenario": name})
                if end <= start:
                    message = "a withheld period's end must be after its start"
                    raise PerturbationSpecError(
                        message, context={"start": start.isoformat(), "end": end.isoformat()}
                    )
                parameters["start"] = start.isoformat()
                parameters["end"] = end.isoformat()
        return cls(
            kind=PerturbationKind.TRADE_SUBSET,
            name=name,
            parameters=parameters,
            **overrides,
        )

    @classmethod
    def costs(
        cls,
        multipliers: Mapping[str, float],
        *,
        name: str,
        **overrides: Any,
    ) -> PerturbationSpec:
        """Build an explicit scaling of recorded cost components.

        Args:
            multipliers: Component name to factor. Only the five components Module
                019 records may be named, and a component the source never
                recorded produces a skipped scenario with that as its reason
                rather than a scaled zero.
            name: The scenario's label.
            **overrides: ``provenance``, ``description`` or ``notes``.

        Returns:
            The specification. Nothing here searches for a multiplier: "does the
            result survive a doubled spread" is a question a caller asked, and
            "what spread makes this look best" is a question this module refuses.

        Raises:
            PerturbationSpecError: If a component is not one of the five, or a
                factor is negative or not finite.
        """
        unknown = sorted(set(multipliers) - COST_COMPONENTS)
        if unknown:
            message = "a cost multiplier may name only a recorded cost component"
            raise PerturbationSpecError(
                message, context={"components": unknown, "available": sorted(COST_COMPONENTS)}
            )
        if not multipliers:
            message = "a cost scenario must name at least one component to scale"
            raise PerturbationSpecError(message, context={"scenario": name})
        bad = sorted(
            component
            for component, factor in multipliers.items()
            if not (math.isfinite(factor) and factor >= 0.0)
        )
        if bad:
            message = "a cost multiplier must be a finite, non-negative number"
            raise PerturbationSpecError(
                message, context={"components": bad, "multipliers": dict(multipliers)}
            )
        return cls(
            kind=PerturbationKind.COST_MULTIPLIER,
            name=name,
            parameters={
                "multipliers": {key: float(multipliers[key]) for key in sorted(multipliers)}
            },
            **overrides,
        )

    @classmethod
    def slippage(cls, multiplier: float, *, name: str, **overrides: Any) -> PerturbationSpec:
        """Build a slippage-only cost scenario.

        Args:
            multiplier: The factor, supplied by the caller.
            name: The scenario's label.
            **overrides: ``provenance``, ``description`` or ``notes``.

        Returns:
            The specification.
        """
        return cls.costs({"slippage": multiplier}, name=name, **overrides)

    @classmethod
    def spread(cls, multiplier: float, *, name: str, **overrides: Any) -> PerturbationSpec:
        """Build a spread-only cost scenario.

        Args:
            multiplier: The factor, supplied by the caller.
            name: The scenario's label.
            **overrides: ``provenance``, ``description`` or ``notes``.

        Returns:
            The specification. Requires Module 014 cost breakdowns or a recorded
            order stream: a bare backtest result nets the spread into its fill
            prices, so there is no recorded spread line to scale and the scenario
            is skipped with that as its reason.
        """
        return cls.costs({"spread": multiplier}, name=name, **overrides)

    @classmethod
    def commission(cls, multiplier: float, *, name: str, **overrides: Any) -> PerturbationSpec:
        """Build a commission-only cost scenario.

        Args:
            multiplier: The factor, supplied by the caller.
            name: The scenario's label.
            **overrides: ``provenance``, ``description`` or ``notes``.

        Returns:
            The specification.
        """
        return cls.costs({"commission": multiplier}, name=name, **overrides)

    @classmethod
    def cost_model(cls, model_key: str, *, name: str, **overrides: Any) -> PerturbationSpec:
        """Build a re-costing scenario against a caller-supplied cost model.

        Args:
            model_key: The name the caller registered the model under on the
                context. A key rather than the model itself, because a
                specification holding a live object could not be fingerprinted,
                stored or re-run - and a scenario nobody can re-run is not
                evidence.
            name: The scenario's label.
            **overrides: ``provenance``, ``description`` or ``notes``.

        Returns:
            The specification. Applied through
            :func:`~aqrp.execution.recosting.recost`, which holds the recorded
            decisions fixed and re-prices them. This module runs no cost model of
            its own; Module 014 owns what trading costs.

        Raises:
            PerturbationSpecError: If the key is empty.
        """
        if not model_key.strip():
            message = "a re-costing scenario must name the cost model it uses"
            raise PerturbationSpecError(message, context={"scenario": name})
        return cls(
            kind=PerturbationKind.COST_MODEL,
            name=name,
            parameters={"model_key": model_key.strip()},
            **overrides,
        )

    @classmethod
    def supplied(
        cls,
        source_key: str,
        *,
        name: str,
        parameters: Mapping[str, Any] | None = None,
        **overrides: Any,
    ) -> PerturbationSpec:
        """Build a scenario over a completed result the caller produced.

        Args:
            source_key: The name the caller registered the result under on the
                context.
            name: The scenario's label.
            parameters: What distinguishes this result from the baseline - most
                often the strategy parameter values it was produced under.
                Recorded verbatim, so a parameter-sensitivity table says which
                configuration produced which row.
            **overrides: ``provenance``, ``description`` or ``notes``.

        Returns:
            The specification. This is the only way a parameter configuration
            enters a robustness analysis, and it is deliberately the caller's job
            to run it: this module does not execute strategies, does not vary a
            parameter it was given, and does not enumerate a parameter space.
            It evaluates the configurations somebody ran and wrote down.

        Raises:
            PerturbationSpecError: If the key is empty.
        """
        if not source_key.strip():
            message = "a supplied-result scenario must name the result it measures"
            raise PerturbationSpecError(message, context={"scenario": name})
        return cls(
            kind=PerturbationKind.SUPPLIED_RESULT,
            name=name,
            parameters={
                "source_key": source_key.strip(),
                "configuration": dict(sorted((parameters or {}).items())),
            },
            **overrides,
        )

    @classmethod
    def reorder_trades(cls, ordering: str, *, name: str, **overrides: Any) -> PerturbationSpec:
        """Build an explicitly named re-sequencing of the completed trades.

        Args:
            ordering: The ordering to apply - ``reverse`` or ``by_symbol``. Named
                from a closed set rather than supplied as a comparator, so the
                scenario fingerprints and can be re-run.
            name: The scenario's label.
            **overrides: ``provenance``, ``description`` or ``notes``.

        Returns:
            The specification. Its purpose is narrow and worth stating: an
            order-independent statistic - the trade count, the win rate, the
            profit factor, the expectancy - must be *unchanged* by a reordering,
            and a scenario that shows it moving has found a bug rather than a
            fragility. Order-dependent statistics - every drawdown figure, every
            streak - change by construction, and the scenario carries a warning
            saying they are not comparable.

        Raises:
            PerturbationSpecError: If the ordering is not one of the named ones.
        """
        permitted = {"reverse", "by_symbol"}
        if ordering not in permitted:
            message = "a trade reordering must name one of the declared orderings"
            raise PerturbationSpecError(
                message, context={"ordering": ordering, "available": sorted(permitted)}
            )
        return cls(
            kind=PerturbationKind.TRADE_REORDER,
            name=name,
            parameters={"ordering": ordering},
            **overrides,
        )

    # ------------------------------------------------------------------ record

    def declaring(self, provenance: Provenance) -> PerturbationSpec:
        """Return a copy declaring where the configuration came from.

        Args:
            provenance: The declaration.

        Returns:
            A new specification; this one is unchanged.
        """
        return replace(self, provenance=provenance)

    def parameter(self, key: str, default: Any = None) -> Any:
        """Return one parameter.

        Args:
            key: The parameter name.
            default: What to return when the parameter is absent.

        Returns:
            The value.
        """
        return self.parameters.get(key, default)

    def fingerprint(self) -> str:
        """Return a content digest over everything the perturbation does.

        Returns:
            A hex digest over the kind, the name, the parameters and the
            provenance. The notes are excluded: an annotation for a reader must
            not change what a scenario is.

            The provenance is *included* deliberately. The same window declared as
            predefined and declared as data-dependent are two different pieces of
            evidence, and a cache that served one for the other would erase the
            distinction the field exists to record.
        """
        return hash_value(
            {
                "kind": self.kind.value,
                "name": self.name,
                "parameters": self.parameters,
                "provenance": self.provenance.value,
            }
        )

    def describe(self) -> dict[str, Any]:
        """Return the perturbation as a JSON-ready mapping.

        Returns:
            Every field plus the fingerprint. This is what makes a scenario
            reproducible from its record: everything needed to rebuild it is here,
            in data, with no callable and no live object anywhere.
        """
        return {
            "kind": self.kind.value,
            "name": self.name,
            "parameters": self.parameters,
            "provenance": self.provenance.value,
            "description": self.description,
            "notes": dict(sorted(self.notes.items())),
            "fingerprint": self.fingerprint(),
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.name} ({self.kind.value})"

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return (
            f"PerturbationSpec(kind={self.kind.value!r}, name={self.name!r}, "
            f"provenance={self.provenance.value!r})"
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class RobustnessSpec:
    """What one registered check is, as a value a report can carry.

    Attributes:
        check_id: The stable identifier, prefixed ``check.``. Never renamed: it is
            what a stored row, a report column and a caller's selection all name.
        name: A short human name.
        family: Which robustness question the check asks.
        kinds: The perturbation kinds the check builds.
        requires: What the check needs from the baseline - ``trades``,
            ``order_stream``, ``labels``, ``costs``, ``supplied_result``. A check
            whose requirement the baseline does not meet is *skipped* with that as
            its reason, never silently omitted.
        definition: One sentence saying exactly what the check does.
        limitations: What the check cannot tell a reader. Present on every check,
            because a robustness result read without its limitations is a stronger
            claim than the method supports.
        version: The check's own version. Changes when what it computes changes,
            and invalidates every cached result produced under the old definition.

    Example:
        >>> spec = RobustnessSpec(
        ...     check_id="check.cost.slippage",
        ...     name="Slippage sensitivity",
        ...     family=CheckFamily.SLIPPAGE_SENSITIVITY,
        ...     kinds=(PerturbationKind.COST_MULTIPLIER,),
        ...     definition="Scales the recorded slippage by explicit factors.",
        ... )
        >>> spec.check_id
        'check.cost.slippage'
        >>> spec.describe()["family"]
        'slippage_sensitivity'
    """

    check_id: str
    name: str
    family: CheckFamily
    kinds: tuple[PerturbationKind, ...] = ()
    requires: tuple[str, ...] = ()
    definition: str = ""
    limitations: str = ""
    version: str = "1.0.0"

    def __post_init__(self) -> None:
        """Check the identifier carries the declared prefix.

        Raises:
            PerturbationSpecError: If the identifier does not begin ``check.``.
                Enforced at construction so that a registry cannot hold a check
                whose identifier a caller could not guess the shape of.
        """
        if not self.check_id.startswith(CHECK_ID_PREFIX):
            message = "a check identifier must begin with the declared prefix"
            raise PerturbationSpecError(
                message, context={"check_id": self.check_id, "prefix": CHECK_ID_PREFIX}
            )
        object.__setattr__(self, "requires", tuple(sorted(set(self.requires))))

    def fingerprint(self) -> str:
        """Return a content digest over the whole specification.

        Returns:
            A hex digest including the version, so a check whose definition
            changed invalidates every cached result that used it.
        """
        return hash_value(self.describe())

    def describe(self) -> dict[str, Any]:
        """Return the specification as a JSON-ready mapping.

        Returns:
            Every field. What ``aqrp robustness list`` renders.
        """
        return {
            "check_id": self.check_id,
            "name": self.name,
            "family": self.family.value,
            "kinds": [kind.value for kind in self.kinds],
            "requires": list(self.requires),
            "definition": self.definition,
            "limitations": self.limitations,
            "version": self.version,
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.check_id} - {self.name}"
