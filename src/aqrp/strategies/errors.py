"""Typed failures the strategy engine raises.

The taxonomy separates four things that must never be confused, because the
correct response to each is different and because a framework that raised one
kind for all four would make a declaration error indistinguishable from a bug in
a rule.

**The declaration is wrong.** A strategy whose specification cannot be built: no
identity, an empty universe, a duplicate parameter, an indicator that is not in
Module 012's registry. :class:`StrategyDefinitionError` and
:class:`StrategyParameterError`. Raised at construction, before any bar, so an
unrunnable strategy fails in the first millisecond rather than on bar four
hundred thousand.

**The rule asked for something impossible.** A quantity that is ``nan``, a stop
above a long entry, two contradictory instructions on one order, an intent whose
identifier has already been used. :class:`IntentError`. Raised at the moment the
intent is built, and never repaired: an order intent silently corrected is a
strategy that is not the strategy anybody wrote down.

**The rule acted before it was allowed to.** A decision taken while a dependency
is still warming up. :class:`WarmupError`. This one is a framework failure rather
than a user one - the runner gates on warm-up before calling a rule - and it
exists so that a rule reaching around the gate is loud rather than plausible.

**The state is not usable.** A snapshot whose digest does not match its payload,
a restore into a strategy with a different identity, a counter that moved
backwards. :class:`StrategyStateError`.

Every class here derives from :class:`~aqrp.core.errors.PlatformError`, so each
carries a machine-readable ``code`` and JSON-serialisable ``context``.

A *refused* order is not in this taxonomy at all. Module 013 records a rejection
in its order ledger and Module 015 records a risk decision in its audit trail;
both are normal market behaviour, and a strategy whose orders are refused is a
finding rather than a crash.
"""

from __future__ import annotations

from aqrp.core.errors import PlatformError

__all__ = [
    "IntentError",
    "StrategyDefinitionError",
    "StrategyError",
    "StrategyParameterError",
    "StrategyStateError",
    "UniverseError",
    "WarmupError",
]


class StrategyError(PlatformError):
    """Base class for every failure originating in the strategy engine."""


class StrategyDefinitionError(StrategyError):
    """The strategy's declaration cannot be turned into a specification.

    A missing identifier, an empty universe, a dependency that names an
    indicator nobody registered, an object submitted as a strategy that does not
    have the protocol's members. Raised before a run starts.
    """


class StrategyParameterError(StrategyError):
    """A parameter is not one this strategy accepts.

    Undeclared, of the wrong type, outside its bounds, or violating a
    cross-parameter constraint. Nothing is corrected and nothing is rounded into
    range: ``period = 20`` means twenty, and a framework that quietly moved it to
    nineteen would be searching a parameter space on the author's behalf.
    """


class UniverseError(StrategyError):
    """The strategy reached for an instrument it did not declare.

    The universe is part of the specification, so an instrument outside it is
    a declaration error rather than a missing key. Raised rather than returning
    an empty view: a rule trading a symbol its record does not name produces a
    result whose attribution cannot be reconstructed.
    """


class IntentError(StrategyError):
    """An order intent is not something a venue could be asked for.

    A non-finite or non-positive quantity, a price that is not positive, a
    protective level on the wrong side of the entry, a limit price on a market
    order, a duplicate intent identifier. Raised at construction, so a malformed
    intent never reaches sizing, risk or execution.
    """


class WarmupError(StrategyError):
    """A decision was taken before every declared dependency was ready.

    The runner refuses to call a rule until the warm-up bar is reached, so this
    is raised only when a rule is driven directly. It exists to make the
    boundary observable: an indicator's warm-up value is ``nan``, and a rule
    acting on one produces orders whose size is ``nan`` and whose refusal is
    three layers away from the cause.
    """


class StrategyStateError(StrategyError):
    """The strategy's state cannot be trusted.

    A snapshot whose digest does not match its payload, a restore into a
    strategy with a different identity, or a transition the state model does not
    permit. Raised rather than absorbed: a run resumed from a state that is not
    the state it claims to be produces decisions that cannot be reproduced from
    either record.
    """
