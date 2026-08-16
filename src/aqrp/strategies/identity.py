"""Who a strategy is, and what makes two of them different.

A backtest result is worthless if its record cannot name the rule that produced
it, and "the moving-average crossover" does not name a rule: the ten/thirty
version and the twelve/twenty-six version are two different strategies that will
disagree about most bars. :class:`StrategyIdentity` is the value that says which
one ran.

Five things go into it, and each earns its place by being able to change a
decision without changing any of the others:

* **strategy_id** - which rule. A stable slug, not a display name.
* **version** - which revision of that rule's *code*. Bumped by the author when
  the logic changes, because a parameter fingerprint cannot see a rewritten
  comparison.
* **parameters** - the digest of one complete validated parameterisation.
* **universe** - which instruments. The same rule on EURUSD and on GBPUSD are
  two runs, and a record that could not tell them apart would be useless.
* **dependencies** - the digest of the declared indicators and features,
  *including the version of every indicator convention*. Module 012 versions its
  conventions precisely so that a change to what "RSI(14)" means is visible; an
  identity that ignored it would let a strategy silently become a different
  strategy without anybody editing it.

The identity is a value, not a registry entry: it is frozen, hashable, and
derived entirely from what it names. Nothing allocates it, nothing sequences it,
and computing it twice produces the same answer on two machines and in two
years.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aqrp.strategies.errors import StrategyDefinitionError
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = ["SHORT_DIGEST_LENGTH", "StrategyIdentity", "normalise_universe", "validate_identifier"]

#: How many hex characters a short digest carries. Twelve is the git convention
#: and gives a collision probability under one in a billion for the number of
#: strategies any research programme will ever hold.
SHORT_DIGEST_LENGTH = 12

#: A strategy identifier is a lowercase slug: letters, digits and underscores,
#: starting with a letter. Restrictive on purpose - the identifier appears in
#: file names, database keys, report headings and column labels, and a rule
#: called "MA Crossover (v2)!" is a different string in each of them.
_IDENTIFIER = re.compile(r"^[a-z][a-z0-9_]*$")

#: A version is one to four dot-separated numbers, optionally with a
#: ``-suffix``. Deliberately looser than semantic versioning: an author
#: numbering a rule 1.0 or 2026.3 is stating something a reader can order, and
#: refusing it would buy nothing.
_VERSION = re.compile(r"^\d+(\.\d+){0,3}(-[0-9A-Za-z.]+)?$")


def validate_identifier(value: str, *, field: str) -> str:
    """Check a strategy identifier or version and return it.

    Args:
        value: The candidate.
        field: Which field it is - ``strategy_id`` or ``version`` - for both the
            pattern applied and the error message.

    Returns:
        The value, unchanged. Nothing is normalised: a framework that lowercased
        an identifier would make two records disagree about which one it wrote.

    Raises:
        StrategyDefinitionError: If it is empty or does not match its pattern.

    Example:
        >>> validate_identifier("ma_crossover", field="strategy_id")
        'ma_crossover'
        >>> validate_identifier("MA Crossover", field="strategy_id")
        Traceback (most recent call last):
            ...
        aqrp.strategies.errors.StrategyDefinitionError: a strategy identifier is malformed ...
    """
    pattern = _VERSION if field == "version" else _IDENTIFIER
    if not value or not pattern.fullmatch(value):
        message = "a strategy identifier is malformed"
        raise StrategyDefinitionError(
            message,
            context={"field": field, "value": value, "pattern": pattern.pattern},
        )
    return value


def normalise_universe(symbols: Sequence[str]) -> tuple[str, ...]:
    """Check a declared universe and return it in canonical form.

    Args:
        symbols: The instruments the strategy declares it trades.

    Returns:
        The symbols, stripped, upper-cased and sorted. Sorted so that two
        callers who listed the same instruments in different orders produce one
        identity; upper-cased to match
        :class:`~aqrp.domain.orders.OrderRequest`, which normalises the same way
        and would otherwise disagree with the declaration about what was traded.

    Raises:
        StrategyDefinitionError: If the universe is empty, holds an empty
            symbol, or names the same instrument twice. Each is refused rather
            than repaired: a strategy with no declared universe would silently
            accept whatever data a run happened to carry, which is how a rule
            written for one market gets evaluated on another.

    Example:
        >>> normalise_universe([" eurusd ", "GBPUSD"])
        ('EURUSD', 'GBPUSD')
        >>> normalise_universe([])
        Traceback (most recent call last):
            ...
        aqrp.strategies.errors.StrategyDefinitionError: a strategy must declare ... universe
    """
    cleaned = [symbol.strip().upper() for symbol in symbols]
    if not cleaned:
        message = "a strategy must declare at least one instrument in its universe"
        raise StrategyDefinitionError(message)
    if any(not symbol for symbol in cleaned):
        message = "a strategy universe holds an empty symbol"
        raise StrategyDefinitionError(message, context={"universe": list(symbols)})
    if len(set(cleaned)) != len(cleaned):
        message = "a strategy universe names the same instrument twice"
        raise StrategyDefinitionError(message, context={"universe": sorted(cleaned)})
    return tuple(sorted(cleaned))


@dataclass(frozen=True, slots=True, kw_only=True)
class StrategyIdentity:
    """What identifies one strategy configuration, reproducibly.

    Attributes:
        strategy_id: Which rule.
        version: Which revision of the rule's code.
        parameters: Digest of the bound parameterisation.
        universe: The declared instruments, canonical and sorted.
        dependencies: Digest of the declared indicators and features, including
            every indicator convention's version.

    Example:
        >>> base = StrategyIdentity(
        ...     strategy_id="ma_crossover",
        ...     version="1.0.0",
        ...     parameters="aaaa",
        ...     universe=("EURUSD",),
        ...     dependencies="bbbb",
        ... )
        >>> other = StrategyIdentity(
        ...     strategy_id="ma_crossover",
        ...     version="1.0.0",
        ...     parameters="cccc",
        ...     universe=("EURUSD",),
        ...     dependencies="bbbb",
        ... )
        >>> base.fingerprint() == other.fingerprint()
        False
        >>> base.label
        'ma_crossover@1.0.0'
        >>> len(base.short)
        12
    """

    strategy_id: str
    version: str
    parameters: str
    universe: tuple[str, ...]
    dependencies: str = ""

    def __post_init__(self) -> None:
        """Validate the identifier and the version.

        Raises:
            StrategyDefinitionError: If either is malformed.
        """
        validate_identifier(self.strategy_id, field="strategy_id")
        validate_identifier(self.version, field="version")

    @property
    def label(self) -> str:
        """Return the human-readable ``id@version`` label."""
        return f"{self.strategy_id}@{self.version}"

    def fingerprint(self) -> str:
        """Return the digest of this whole configuration.

        Returns:
            A hex digest over every field. Two configurations that differ in any
            one of them produce different digests; two that agree in all of them
            are the same strategy and must produce the same decisions.
        """
        return hash_value(
            {
                "strategy_id": self.strategy_id,
                "version": self.version,
                "parameters": self.parameters,
                "universe": list(self.universe),
                "dependencies": self.dependencies,
            }
        )

    @property
    def short(self) -> str:
        """Return the first :data:`SHORT_DIGEST_LENGTH` characters of the digest."""
        return self.fingerprint()[:SHORT_DIGEST_LENGTH]

    def describe(self) -> dict[str, Any]:
        """Return the identity as a JSON-ready mapping.

        Returns:
            Every field plus the derived fingerprint, which is what a run
            manifest and an experiment record store.
        """
        return {
            "strategy_id": self.strategy_id,
            "version": self.version,
            "parameters": self.parameters,
            "universe": list(self.universe),
            "dependencies": self.dependencies,
            "fingerprint": self.fingerprint(),
        }

    def __str__(self) -> str:
        """Return a compact rendering: the label and the short digest."""
        return f"{self.label} [{self.short}]"
