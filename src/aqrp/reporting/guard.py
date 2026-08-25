"""The boundary, enforced by a machine rather than promised by a docstring.

Module 028 presents results; it does not judge them. Every other file in these
two packages is written to honour that. This one checks it, at three moments, and
raises the relevant typed error when it does not hold.

**At value time.** :func:`check_value_is_not_invented` refuses a value whose
number and status disagree. It is called from
:class:`~aqrp.reporting.value.ReportValue`'s constructor, so an undefined metric
cannot acquire a zero anywhere in the module - which is the one failure that
would be invisible in the artefact.

**At order time.** :func:`check_order_is_declared` refuses a table of results
whose row ordering nobody explained. It is not called automatically, because a
table of configuration facts needs no such statement; a caller publishing a
results table calls it and finds out before a reader wonders why one row is at
the top.

**At import time, on demand.** :func:`verify_no_judgement_surface` walks the
public names of **both** :mod:`aqrp.reporting` and :mod:`aqrp.charting` and
refuses any that claims a forbidden capability. Both packages, from one function,
because they are one module and a prohibition enforced in two places drifts. It
is what makes the guarantee testable rather than aspirational: it fails if
somebody adds ``rank_strategies`` or ``best_result`` to either package in two
years' time.

**A vocabulary check.** :func:`check_status_vocabulary_is_complete` verifies that
:class:`~aqrp.reporting.enums.ValueStatus` and
:class:`~aqrp.charting.enums.PointStatus` still carry three members each. Both
mirror the three states Module 019 attaches to a metric, and both mirror rather
than import because this module imports no application package. A mirror is a
promise that decays silently; this turns it into one that fails loudly.

**What is forbidden, and why each one.**

*Ranking, scoring, ordering by outcome, selecting a best or a winner.* Module
028's contract forbids all of them by name. They share one property: each puts a
result where readers look first, on the basis of a comparison the reporting layer
made, and no artefact records that the comparison happened. A report that sorted
its candidate table by Sharpe ratio would be doing optimisation's job in the one
layer nobody audits.

*Declaring profitability, recommending, approving, concluding.* The reporting
layer is downstream of every module that could establish such a thing, and it
holds none of the evidence needed to establish it. A verdict written here would
be a verdict with no author.

*Computing a metric, fitting anything, searching anything.* Not because the
arithmetic would be wrong, but because a number computed at render time has no
configuration recorded against it, and a reader could not tell it apart from one
the statistics engine produced.

*Filling a gap.* An interpolated point, a defaulted zero, a forward-filled
exposure. Each turns an absence into a value, and the value looks exactly like a
measurement.
"""

from __future__ import annotations

import importlib
import inspect
from typing import TYPE_CHECKING, Any, Final

from aqrp.charting.enums import PointStatus
from aqrp.reporting.enums import ValueStatus
from aqrp.reporting.errors import ForbiddenCapabilityError, InventedValueError

if TYPE_CHECKING:
    from collections.abc import Iterable

    from aqrp.reporting.table import TableSpec

__all__ = [
    "FORBIDDEN_CAPABILITIES",
    "FORBIDDEN_NAME_FRAGMENTS",
    "GUARDED_PACKAGES",
    "JUDGEMENT_LAYER",
    "check_order_is_declared",
    "check_status_vocabulary_is_complete",
    "check_value_is_not_invented",
    "verify_no_judgement_surface",
]

#: Where a judgement about a result belongs, named as a constant so that every
#: refusal can point somewhere rather than merely saying no.
JUDGEMENT_LAYER: Final[str] = "the research layer that produced the result"

#: The two packages Module 028 owns. Both are walked by
#: :func:`verify_no_judgement_surface`, because they are one module and a
#: prohibition enforced in two places drifts.
GUARDED_PACKAGES: Final[tuple[str, ...]] = ("aqrp.reporting", "aqrp.charting")

#: Every capability this module refuses to have, as an operator sees them. Each
#: entry is quoted back in the error when something asks for one.
FORBIDDEN_CAPABILITIES: Final[tuple[str, ...]] = (
    "ranking or scoring results",
    "sorting results by outcome",
    "selecting a best, winning or recommended candidate",
    "declaring a strategy profitable or unprofitable",
    "recommending or approving a strategy, parameter set or allocation",
    "computing a performance metric at render time",
    "generating a trading strategy or parameter set",
    "optimising or searching a parameter space",
    "training or fitting a model",
    "running a backtest, an experiment or an autonomous research loop",
    "interpolating, defaulting or forward-filling a missing value",
    "summarising or concluding on an author's behalf",
)

#: Name fragments that claim a forbidden capability. Checked against both
#: packages' public surfaces by :func:`verify_no_judgement_surface`.
#:
#: Deliberately blunt, and deliberately chosen not to collide with the vocabulary
#: these packages legitimately use. ``summary`` is a field a person writes and is
#: not matched; ``summarise`` and ``auto_summar`` are. ``sorted_mapping`` is a
#: canonicalisation helper and is not matched; ``sort_by_value`` would be. A
#: fragment list produces false positives, and that is the right trade: the cost
#: of one is renaming a function, and the cost of a false negative is a judgement
#: this layer made that nobody can attribute.
FORBIDDEN_NAME_FRAGMENTS: Final[tuple[str, ...]] = (
    "approve",
    "auto_fill",
    "auto_summar",
    "backfill",
    "best_",
    "_best",
    "conclude",
    "extrapolate",
    "fill_gap",
    "fill_missing",
    "forward_fill",
    "highlight_best",
    "interpolate",
    "leaderboard",
    "llm",
    "optimise",
    "optimize",
    "outperform_",
    "pick_best",
    "profitab",
    "rank_",
    "_rank",
    "recommend",
    "relevance",
    "score_",
    "_score",
    "select_best",
    "semantic",
    "sort_by_outcome",
    "sort_by_value",
    "summarise",
    "summarize",
    "top_n",
    "train_",
    "verdict",
    "winner",
)


def check_value_is_not_invented(
    *,
    status: ValueStatus,
    number: float | None,
    text: str,
    reason: str,
    label: str,
) -> ValueStatus:
    """Refuse a reported value that disagrees with its own status.

    The machine-readable form of Module 028's rule that an unavailable metric is
    never converted into a valid number. Called from
    :class:`~aqrp.reporting.value.ReportValue`'s constructor, so the sentence is
    enforced rather than asserted.

    Args:
        status: What the value claims about itself.
        number: The number, if any.
        text: The text, if any.
        reason: Why there is no value.
        label: What the value is called, for the error message.

    Returns:
        The status, unchanged, so a caller can use this inline.

    Raises:
        InventedValueError: If an absent value carries a number or text, if a
            present one carries neither, or if an absence has no reason.

    Example:
        >>> check_value_is_not_invented(
        ...     status=ValueStatus.DEFINED, number=1.0, text="", reason="", label="x"
        ... )
        <ValueStatus.DEFINED: 'defined'>
        >>> check_value_is_not_invented(
        ...     status=ValueStatus.UNDEFINED, number=0.0, text="", reason="r", label="x"
        ... )
        Traceback (most recent call last):
        ...
        aqrp.reporting.errors.InventedValueError: a reported value carries a number...
    """
    if not status.is_present:
        if number is not None:
            message = "a reported value carries a number its status says it has not"
            raise InventedValueError(
                message,
                context={
                    "label": label,
                    "status": status.value,
                    "number": number,
                    "judgement_belongs_to": JUDGEMENT_LAYER,
                },
            )
        if text:
            message = "a reported value carries text its status says it has not"
            raise InventedValueError(
                message, context={"label": label, "status": status.value, "text": text}
            )
        if not reason.strip():
            message = "a reported value is absent and states no reason"
            raise InventedValueError(message, context={"label": label, "status": status.value})
    elif number is None and not text:
        message = "a reported value is declared defined and carries nothing"
        raise InventedValueError(message, context={"label": label, "status": status.value})
    return status


def check_order_is_declared(table: TableSpec) -> TableSpec:
    """Refuse a multi-row results table whose ordering nobody explained.

    Nothing in this module sorts rows, so a table's order is whatever the caller
    supplied. That is the correct behaviour and it leaves one gap: a reader
    cannot tell an order somebody chose from an order that fell out of a
    dictionary. :attr:`~aqrp.reporting.table.TableSpec.row_order` closes it, and
    this makes stating it a condition a caller can enforce before publishing.

    **Opt-in, deliberately.** A two-row configuration table needs no such
    statement, and a layer that demanded one everywhere would be answered with
    ``row_order="whatever"`` by the second week.

    Args:
        table: The table to check.

    Returns:
        The table, unchanged.

    Raises:
        ForbiddenCapabilityError: If the table has more than one row and states
            no reason for their order.

    Example:
        >>> from aqrp.reporting.table import TableColumn, TableSpec
        >>> single = TableSpec(columns=(TableColumn(key="a"),))
        >>> check_order_is_declared(single) is single
        True
    """
    minimum_rows = 2
    if len(table.rows) >= minimum_rows and not table.row_order.strip():
        message = (
            "a results table with more than one row must state why the rows are in "
            "this order; this layer never sorts them"
        )
        raise ForbiddenCapabilityError(
            message,
            context={
                "title": table.title,
                "rows": len(table.rows),
                "judgement_belongs_to": JUDGEMENT_LAYER,
                "forbidden": list(FORBIDDEN_CAPABILITIES),
            },
        )
    return table


def check_status_vocabulary_is_complete() -> tuple[str, ...]:
    """Refuse this module if either three-state absence vocabulary has drifted.

    :class:`~aqrp.reporting.enums.ValueStatus` and
    :class:`~aqrp.charting.enums.PointStatus` both mirror the three states Module
    019 attaches to a metric - present, undefined, not applicable - because these
    packages import no application package and must still carry the distinction
    to the rendered page. A mirror is a promise that decays silently. This turns
    it into one that fails loudly.

    Returns:
        The members inspected, sorted, so a caller can assert the check looked at
        something rather than passing vacuously.

    Raises:
        ForbiddenCapabilityError: If either vocabulary no longer has exactly
            three members, or has lost a way to say "there is no value here".

    Example:
        >>> len(check_status_vocabulary_is_complete())
        6
    """
    expected = 3
    for name, vocabulary in (("ValueStatus", ValueStatus), ("PointStatus", PointStatus)):
        if len(list(vocabulary)) != expected:
            message = (
                "an absence vocabulary no longer has three members; a missing value "
                "must stay distinguishable from a zero"
            )
            raise ForbiddenCapabilityError(
                message,
                context={
                    "vocabulary": name,
                    "found": [member.value for member in vocabulary],
                    "expected_members": expected,
                },
            )
    absent_value = [member for member in ValueStatus if not member.is_present]
    absent_point = [member for member in PointStatus if not member.has_value]
    if len(absent_value) != len(absent_point):
        message = "the two absence vocabularies no longer agree on how many absences exist"
        raise ForbiddenCapabilityError(
            message,
            context={
                "value_absences": [member.value for member in absent_value],
                "point_absences": [member.value for member in absent_point],
            },
        )
    return tuple(
        sorted(
            [f"ValueStatus.{member.value}" for member in ValueStatus]
            + [f"PointStatus.{member.value}" for member in PointStatus]
        )
    )


def verify_no_judgement_surface(names: Iterable[str] | None = None) -> tuple[str, ...]:
    """Refuse this module if it has grown a name that claims to judge.

    Walks the public surface of **both** :mod:`aqrp.reporting` and
    :mod:`aqrp.charting` - every exported name, and every public member of every
    exported class - and checks each against :data:`FORBIDDEN_NAME_FRAGMENTS`.

    Args:
        names: The names to check. Both packages' ``__all__`` when omitted, which
            is what a caller wants; supplied explicitly by anything proving the
            check can fail.

    Returns:
        Every name inspected, sorted, so a caller can assert the check actually
        looked at something. A guard that silently inspected nothing would pass
        forever.

    Raises:
        ForbiddenCapabilityError: If any inspected name claims a forbidden
            capability.

    Example:
        >>> inspected = verify_no_judgement_surface()
        >>> len(inspected) > 100
        True
        >>> verify_no_judgement_surface(["rank_by_sharpe"])
        Traceback (most recent call last):
        ...
        aqrp.reporting.errors.ForbiddenCapabilityError: this module exposes a name...
    """
    inspected: list[str] = []
    for name in sorted(_surface(names)):
        inspected.append(name)
        lowered = name.lower()
        for fragment in FORBIDDEN_NAME_FRAGMENTS:
            if fragment in lowered:
                message = (
                    "this module exposes a name that claims a capability Module 028 "
                    "does not have; presenting a result is not judging it"
                )
                raise ForbiddenCapabilityError(
                    message,
                    context={
                        "name": name,
                        "fragment": fragment,
                        "judgement_belongs_to": JUDGEMENT_LAYER,
                        "forbidden": list(FORBIDDEN_CAPABILITIES),
                    },
                )
    return tuple(inspected)


def _surface(names: Iterable[str] | None) -> set[str]:
    """Return every public name both packages expose, members included.

    Args:
        names: An explicit list, or ``None`` to read both packages' ``__all__``.

    Returns:
        The names. When reading the packages, each exported class contributes its
        public members too, because a forbidden capability is at least as likely
        to arrive as ``TableSpec.sort_by_value`` as it is as a bare function.
    """
    if names is not None:
        return set(names)
    found: set[str] = set()
    for module_name in GUARDED_PACKAGES:
        # Resolved through importlib rather than a static import. This is
        # self-inspection - the module reading its own public surface - and a
        # static `import aqrp.reporting` here would make `guard` depend on the
        # package `__init__` that imports `guard`, which is a real cycle.
        package: Any = importlib.import_module(module_name)
        for name in getattr(package, "__all__", ()):
            found.add(name)
            value = getattr(package, name, None)
            if inspect.isclass(value):
                found.update(
                    f"{name}.{member}"
                    for member, _ in inspect.getmembers(value)
                    if not member.startswith("_")
                )
    return found
