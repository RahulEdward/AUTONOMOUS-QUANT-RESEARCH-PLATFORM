"""A claim a study can be designed against, fingerprinted before anything runs.

A :class:`Hypothesis` is frozen, content-addressed under ``ah-``, and carries the
metric it is about inside its identity. That last detail is the mechanism behind
ADR-0038's fourth refusal: changing which metric a hypothesis concerns produces a
*different hypothesis*, so "we were always looking at Sharpe" cannot be said about a
study that was designed around drawdown.

**Nothing in this module generates a hypothesis from data.** A
:class:`HypothesisSpace` enumerates candidates from a declared, finite set of
conditions a caller wrote down - a cross product, in a fixed order, with no
sampling, no ranking and no scoring. Two enumerations of the same space produce the
same hypotheses in the same order, on any machine, in any year.

That is a deliberate weakness. An agent that could invent a hypothesis nobody
declared would be more useful and its findings would be unreplicable, and the
platform has spent twenty-six modules deciding which of those it wants.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.agents.errors import HypothesisError
from aqrp.agents.identity import canonical_payload, hypothesis_identity

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from aqrp.agents.enums import HypothesisKind

__all__ = ["Hypothesis", "HypothesisSpace"]


@dataclass(frozen=True, slots=True, kw_only=True)
class Hypothesis:
    """One falsifiable claim, with the conditions and the metric it concerns.

    Attributes:
        kind: What sort of claim it is.
        statement: The claim, in the proposer's words. Required.
        metric_key: The metric the claim is about. Required, and **inside the
            identity**.
        conditions: The stated conditions - instrument, timeframe, window, regime.
            Opaque identifiers and literals; this module never resolves one.
        space_key: The declared space it was enumerated from, where there was one.
        rationale: Why it was proposed, including the recorded knowledge or memory
            identifiers it was grounded in. **Never generated**: an agent's
            proposal strategy writes this, and a strategy that wrote nothing leaves
            it empty rather than inventing a justification.

    Raises:
        HypothesisError: If the statement or the metric key is blank.

    Example:
        >>> from aqrp.agents.enums import HypothesisKind
        >>> hypothesis = Hypothesis(
        ...     kind=HypothesisKind.EFFECT_EXISTS,
        ...     statement="the overnight gap effect survives 0.8pip costs",
        ...     metric_key="statistics.sharpe",
        ...     conditions={"instrument": "EURUSD", "timeframe": "M5"},
        ... )
        >>> hypothesis.hypothesis_id.startswith("ah-")
        True
        >>> other = Hypothesis(
        ...     kind=HypothesisKind.EFFECT_EXISTS,
        ...     statement="the overnight gap effect survives 0.8pip costs",
        ...     metric_key="statistics.max_drawdown",
        ...     conditions={"instrument": "EURUSD", "timeframe": "M5"},
        ... )
        >>> hypothesis.hypothesis_id == other.hypothesis_id
        False
    """

    kind: HypothesisKind
    statement: str
    metric_key: str
    conditions: Mapping[str, Any] = field(default_factory=dict)
    space_key: str = ""
    rationale: str = ""
    grounded_in: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """Refuse a hypothesis that states nothing, or names no metric.

        Raises:
            HypothesisError: If ``statement`` or ``metric_key`` is blank. A
                hypothesis with no metric is one no result can address, and a
                proposal that cannot be addressed still consumes a trial - which is
                the cleanest way to under-report a search.
        """
        for name in ("statement", "metric_key"):
            value = str(getattr(self, name)).strip()
            if not value:
                message = f"a hypothesis needs a {name.replace('_', ' ')}"
                raise HypothesisError(message, context={"kind": self.kind.value})
            object.__setattr__(self, name, value)
        canonical_payload(dict(self.conditions), field="conditions")

    @property
    def hypothesis_id(self) -> str:
        """Return this hypothesis's content-derived identifier.

        Returns:
            The identifier under the ``ah-`` prefix, over the kind, statement,
            conditions, metric and space. **The rationale is not in it**: two
            people proposing the same claim for different reasons proposed the same
            claim, and a study designed against it addresses both.
        """
        return hypothesis_identity(
            kind=self.kind.value,
            statement=self.statement,
            conditions=dict(self.conditions),
            metric_key=self.metric_key,
            space_key=self.space_key,
        )

    def as_payload(self) -> dict[str, Any]:
        """Return the canonical mapping a record or document stores.

        Returns:
            Every field plus the identifier, keys sorted.
        """
        return {
            "conditions": dict(self.conditions),
            "grounded_in": list(self.grounded_in),
            "hypothesis_id": self.hypothesis_id,
            "kind": self.kind.value,
            "metric_key": self.metric_key,
            "rationale": self.rationale,
            "space_key": self.space_key,
            "statement": self.statement,
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class HypothesisSpace:
    """A declared, finite set of hypotheses, enumerated in a fixed order.

    The space is a cross product over condition axes a caller wrote down. It is
    **enumerated, never sampled**: :meth:`enumerate` walks it in sorted axis order
    and yields every member, so two runs over the same space produce the same
    hypotheses in the same order.

    **There is no scoring, no ranking and no pruning.** A space that returned "the
    promising ones" would be a search whose trial count is the number it returned
    rather than the number it considered, and Module 021 exists because that
    difference matters.

    Attributes:
        key: A stable name for the space, folded into every member's identity so a
            hypothesis carries the space it came from.
        kind: The kind every member claims.
        statement_template: A ``str.format`` template for the statement, filled from
            the condition values. Literal formatting only - no expression is
            evaluated.
        metric_key: The metric every member concerns.
        axes: The condition axes, each a name and its declared values. Sorted by
            name before enumeration, so declaration order does not change the
            result.
        fixed_conditions: Conditions every member shares.
        rationale: Why this space is worth enumerating, in the author's words.

    Raises:
        HypothesisError: If the key is blank, there are no axes, or any axis has no
            values.

    Example:
        >>> from aqrp.agents.enums import HypothesisKind
        >>> space = HypothesisSpace(
        ...     key="gap-sweep",
        ...     kind=HypothesisKind.EFFECT_EXISTS,
        ...     statement_template="gap effect holds on {instrument} at {timeframe}",
        ...     metric_key="statistics.sharpe",
        ...     axes={"instrument": ("EURUSD", "GBPUSD"), "timeframe": ("M5",)},
        ... )
        >>> len(space)
        2
        >>> [h.conditions["instrument"] for h in space.enumerate()]
        ['EURUSD', 'GBPUSD']
        >>> space.enumerate()[0].statement
        'gap effect holds on EURUSD at M5'
    """

    key: str
    kind: HypothesisKind
    statement_template: str
    metric_key: str
    axes: Mapping[str, Sequence[Any]]
    fixed_conditions: Mapping[str, Any] = field(default_factory=dict)
    rationale: str = ""

    def __post_init__(self) -> None:
        """Refuse a space that enumerates nothing.

        Raises:
            HypothesisError: If the key is blank, there are no axes, or an axis
                declares no values. An empty space is not an agent with nothing to
                do; it is a configuration error that would otherwise be reported as
                ``SPACE_EXHAUSTED`` on the first step and read as a completed
                investigation.
        """
        cleaned = self.key.strip()
        if not cleaned:
            message = "a hypothesis space needs a key"
            raise HypothesisError(message, context={"metric_key": self.metric_key})
        object.__setattr__(self, "key", cleaned)
        if not self.axes:
            message = "a hypothesis space needs at least one axis"
            raise HypothesisError(message, context={"key": self.key})
        for name, values in self.axes.items():
            if not values:
                message = "a hypothesis space axis needs at least one value"
                raise HypothesisError(message, context={"key": self.key, "axis": name})
        canonical_payload({name: list(values) for name, values in self.axes.items()}, field="axes")
        canonical_payload(dict(self.fixed_conditions), field="fixed_conditions")

    def __len__(self) -> int:
        """Return how many hypotheses this space holds.

        Returns:
            The size of the cross product. Known **before** enumeration, which is
            what lets a charter's ``max_proposals`` be compared against the space up
            front rather than discovered part-way through.
        """
        total = 1
        for values in self.axes.values():
            total *= len(values)
        return total

    def enumerate(self) -> tuple[Hypothesis, ...]:
        """Return every hypothesis in this space, in a deterministic order.

        Returns:
            The full cross product, axes walked in **sorted name order** and values
            in declaration order. Declaration order of the axes deliberately does
            not affect the result, for the same reason Module 023's canonical stage
            order does not use the author's declaration order: an ordering that
            depends on how somebody typed a dict is an ordering that changes when
            somebody tidies it.

        Example:
            >>> from aqrp.agents.enums import HypothesisKind
            >>> space = HypothesisSpace(
            ...     key="k",
            ...     kind=HypothesisKind.ROBUSTNESS,
            ...     statement_template="{b}/{a}",
            ...     metric_key="m",
            ...     axes={"b": (1, 2), "a": ("x",)},
            ... )
            >>> [h.statement for h in space.enumerate()]
            ['1/x', '2/x']
        """
        return tuple(self._walk())

    def _walk(self) -> Iterator[Hypothesis]:
        """Yield each hypothesis in the space.

        Returns:
            An iterator over the cross product, in sorted-axis order.
        """
        names = sorted(self.axes)
        for combination in itertools.product(*(self.axes[name] for name in names)):
            conditions: dict[str, Any] = dict(self.fixed_conditions)
            conditions.update(dict(zip(names, combination, strict=True)))
            yield Hypothesis(
                kind=self.kind,
                statement=self.statement_template.format(**conditions),
                metric_key=self.metric_key,
                conditions=conditions,
                space_key=self.key,
                rationale=self.rationale,
            )
