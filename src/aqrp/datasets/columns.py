"""The dataset schema: what every column is, and what may be done with it.

A research dataset is a wall of floats, and every way of getting one wrong
produces a wall of floats that looks correct. The schema is what makes it
readable: each column carries its role, the recipe that produced it, its
warm-up, and - the field the rest of the package is organised around - whether
it is knowable at the instant its row describes.

**Feature and label are separated structurally, not by convention.** A column's
:class:`~aqrp.datasets.enums.ColumnRole` decides whether it is forward-looking,
:meth:`DatasetSchema.decision_time` returns everything that is not, and
:meth:`DatasetSchema.labels` returns everything that is. There is no flag an
author can forget and no default that quietly includes a target: a caller asking
for "the features" is asking a question with one answer.

**A schema is fingerprinted, and the digest is part of the dataset's identity.**
Two datasets with the same columns in the same order, computed by the same
recipes, have the same schema digest. A column renamed, reordered, added or
re-parameterised changes it - which is what stops a cached dataset built under
one feature set from being served to a study that asked for another.

**Ordering is the declaration's, not a dictionary's.** Columns are held in a
tuple, in the order the specification named them, so a feature matrix has the
same column ordering on every machine and in every process. A schema built from
a mapping would inherit that mapping's iteration order, which is a property of
insertion history rather than of the study.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aqrp.core.errors import NotFoundError
from aqrp.datasets.enums import ColumnRole
from aqrp.datasets.errors import DatasetSpecError
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence

__all__ = ["ColumnSpec", "DatasetSchema"]

#: Column names are restricted to what survives being a dictionary key, a
#: file-name fragment, a database identifier and a model input name at once -
#: the same restriction :mod:`aqrp.features.spec` places on a feature name, for
#: the same reasons.
_PERMITTED = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_")


@dataclass(frozen=True, slots=True)
class ColumnSpec:
    """One column of a research dataset.

    Attributes:
        name: The column name, unique within the dataset.
        role: What the column is, and therefore whether it may be read at
            decision time.
        recipe: What produced it - a bar field, a feature factory, an indicator
            name, a label factory. Free text by design: a bar column's recipe is
            ``close`` and a feature's is ``volatility.atr``, and forcing both
            into one vocabulary would gain nothing.
        instrument: Which symbol the column describes, or empty for a column
            that describes the row rather than an instrument.
        params: The parameters the recipe was applied with, as sorted pairs.
        warmup: How many leading rows of the aligned series cannot be filled.
        horizon: How many bars *forward* the column reads. Non-zero only for a
            label, and it is what an embargo is sized from.
        dependencies: Names of the other columns this one consumed.
        summary: One sentence, from the underlying definition.
        fingerprint: Digest of the recipe that produced the column, where the
            producing layer publishes one.

    Example:
        >>> spec = ColumnSpec(
        ...     name="close", role=ColumnRole.BAR, recipe="close", instrument="EURUSD"
        ... )
        >>> spec.is_forward_looking
        False
        >>> label = ColumnSpec(
        ...     name="fwd_5", role=ColumnRole.LABEL, recipe="labels.forward_return", horizon=5
        ... )
        >>> label.is_forward_looking
        True
    """

    name: str
    role: ColumnRole
    recipe: str = ""
    instrument: str = ""
    params: tuple[tuple[str, Any], ...] = ()
    warmup: int = 0
    horizon: int = 0
    dependencies: tuple[str, ...] = ()
    summary: str = ""
    fingerprint: str = ""

    def __post_init__(self) -> None:
        """Validate the column.

        Raises:
            DatasetSpecError: If the name is empty or holds a character that
                would not survive being a database identifier and a model input
                name at once; if the warm-up is negative; if the horizon is
                negative; or if a non-label declares a forward horizon. That
                last check is the structural half of the feature/label
                separation - a column reading five bars ahead under the
                ``feature`` role is exactly the mistake the roles exist to make
                impossible.
        """
        if not self.name or set(self.name) - _PERMITTED or self.name[0].isdigit():
            message = "a dataset column name must be letters, digits and underscores"
            raise DatasetSpecError(message, context={"name": self.name})
        if self.warmup < 0:
            message = "a dataset column warm-up must not be negative"
            raise DatasetSpecError(message, context={"column": self.name, "warmup": self.warmup})
        if self.horizon < 0:
            message = "a dataset column horizon must not be negative"
            raise DatasetSpecError(message, context={"column": self.name, "horizon": self.horizon})
        if self.horizon and not self.role.is_forward_looking:
            message = "only a label column may read bars ahead of its own row"
            raise DatasetSpecError(
                message,
                context={"column": self.name, "role": self.role.value, "horizon": self.horizon},
            )

    @property
    def is_forward_looking(self) -> bool:
        """Return whether the column reads bars after the one it describes."""
        return self.role.is_forward_looking

    def describe(self) -> dict[str, Any]:
        """Return the column as a JSON-ready mapping.

        Returns:
            Every field that changes what the column holds.
        """
        return {
            "name": self.name,
            "role": self.role.value,
            "recipe": self.recipe,
            "instrument": self.instrument,
            "params": {key: _jsonable(value) for key, value in self.params},
            "warmup": self.warmup,
            "horizon": self.horizon,
            "dependencies": list(self.dependencies),
            "fingerprint": self.fingerprint,
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        where = f" [{self.instrument}]" if self.instrument else ""
        ahead = f", reads {self.horizon} bar(s) ahead" if self.horizon else ""
        flag = " LABEL" if self.is_forward_looking else ""
        return f"{self.name}{where} ({self.role.value}, warm-up {self.warmup}{ahead}){flag}"


@dataclass(frozen=True, slots=True)
class DatasetSchema:
    """Every column of a dataset, in declaration order.

    Attributes:
        columns: The column specifications, ordered as the dataset declared
            them. A tuple rather than a mapping, because the ordering is part of
            what a feature matrix is and a mapping's ordering is a property of
            insertion history.

    Example:
        >>> schema = DatasetSchema.of(
        ...     ColumnSpec(name="close", role=ColumnRole.BAR, recipe="close"),
        ...     ColumnSpec(name="atr", role=ColumnRole.INDICATOR, recipe="atr", warmup=14),
        ...     ColumnSpec(
        ...         name="fwd", role=ColumnRole.LABEL, recipe="labels.forward_return", horizon=5
        ...     ),
        ... )
        >>> schema.names()
        ('close', 'atr', 'fwd')
        >>> schema.decision_time()
        ('close', 'atr')
        >>> schema.labels()
        ('fwd',)
        >>> schema.warmup, schema.horizon
        (14, 5)
    """

    columns: tuple[ColumnSpec, ...] = ()

    def __post_init__(self) -> None:
        """Validate the schema.

        Raises:
            DatasetSpecError: If two columns claim one name. Refused rather than
                resolved by order: two recipes producing one column is an
                aliasing bug, and the second silently winning is how a study
                reports the wrong parameterisation.
        """
        seen: set[str] = set()
        for column in self.columns:
            if column.name in seen:
                message = "two dataset columns claim the same name"
                raise DatasetSpecError(
                    message, context={"column": column.name, "recipe": column.recipe}
                )
            seen.add(column.name)

    @classmethod
    def of(cls, *columns: ColumnSpec) -> DatasetSchema:
        """Build a schema from column specifications.

        Args:
            *columns: The columns, in declaration order.

        Returns:
            The schema.

        Raises:
            DatasetSpecError: If two columns claim one name.
        """
        return cls(columns=tuple(columns))

    def __len__(self) -> int:
        """Return how many columns the schema holds."""
        return len(self.columns)

    def __bool__(self) -> bool:
        """Return whether the schema holds any column."""
        return bool(self.columns)

    def __iter__(self) -> Iterator[ColumnSpec]:
        """Iterate the columns in declaration order."""
        return iter(self.columns)

    def __contains__(self, name: str) -> bool:
        """Return whether a column is present."""
        return any(column.name == name for column in self.columns)

    def column(self, name: str) -> ColumnSpec:
        """Return one column's specification.

        Args:
            name: The column name.

        Returns:
            The specification.

        Raises:
            NotFoundError: If the schema does not hold it. The available names
                are in the error, because a typo on a schema of two hundred
                columns is otherwise a five-minute hunt.
        """
        for column in self.columns:
            if column.name == name:
                return column
        message = "the dataset holds no such column"
        raise NotFoundError(
            message, context={"column": name, "available": sorted(self.names())[:20]}
        )

    def names(self) -> tuple[str, ...]:
        """Return every column name, in declaration order."""
        return tuple(column.name for column in self.columns)

    def of_role(self, *roles: ColumnRole) -> tuple[str, ...]:
        """Return the names of the columns in the given roles.

        Args:
            *roles: The roles to select.

        Returns:
            The matching names, in declaration order.
        """
        wanted = set(roles)
        return tuple(column.name for column in self.columns if column.role in wanted)

    def decision_time(self) -> tuple[str, ...]:
        """Return every column knowable at the instant its row describes.

        Returns:
            Everything that is not a label, in declaration order. The answer to
            "what may a rule read?", computed from the roles rather than from a
            caller's list - which is what stops the question having two answers.
        """
        return tuple(column.name for column in self.columns if not column.is_forward_looking)

    def labels(self) -> tuple[str, ...]:
        """Return every forward-looking column.

        Returns:
            The label names, in declaration order. Empty for a dataset built
            without labels, which is the shape a backtest wants.
        """
        return tuple(column.name for column in self.columns if column.is_forward_looking)

    def instruments(self) -> tuple[str, ...]:
        """Return every instrument any column describes, sorted."""
        return tuple(sorted({column.instrument for column in self.columns if column.instrument}))

    @property
    def warmup(self) -> int:
        """Return the longest warm-up of any column.

        Returns:
            How many leading rows are not yet meaningful for *every* column. The
            maximum rather than the mean, because a row is usable only when all
            of its columns are.
        """
        return max((column.warmup for column in self.columns), default=0)

    @property
    def horizon(self) -> int:
        """Return the furthest a label column reads ahead.

        Returns:
            How many bars of the tail no label can fill, and the figure an
            embargo between two chronological segments must be at least as wide
            as. Zero for a dataset with no labels.
        """
        return max((column.horizon for column in self.columns), default=0)

    def select(self, names: Iterable[str]) -> DatasetSchema:
        """Return a schema holding only the named columns.

        Args:
            names: The columns to keep, in the order wanted.

        Returns:
            A new schema.

        Raises:
            NotFoundError: If a name is not present.
        """
        return DatasetSchema(columns=tuple(self.column(name) for name in names))

    def extended(self, columns: Sequence[ColumnSpec]) -> DatasetSchema:
        """Return a schema with more columns appended.

        Args:
            columns: The columns to add, in order.

        Returns:
            A new schema.

        Raises:
            DatasetSpecError: If a name is already taken.
        """
        return DatasetSchema(columns=(*self.columns, *columns))

    def fingerprint(self) -> str:
        """Return a content digest of the schema.

        Returns:
            A hex digest over every column's description, in declaration order.
            Part of the dataset's identity, and what stops a cached dataset
            built under one feature set from being served to a study that asked
            for another.
        """
        return hash_value([column.describe() for column in self.columns])

    def describe(self) -> dict[str, Any]:
        """Return the schema as a JSON-ready mapping.

        Returns:
            The counts, the warm-up, the horizon, the role breakdown and every
            column.
        """
        return {
            "columns": len(self.columns),
            "warmup": self.warmup,
            "horizon": self.horizon,
            "decision_time": list(self.decision_time()),
            "labels": list(self.labels()),
            "instruments": list(self.instruments()),
            "roles": {
                role.value: len(self.of_role(role)) for role in ColumnRole if self.of_role(role)
            },
            "fields": [column.describe() for column in self.columns],
            "fingerprint": self.fingerprint(),
        }

    def lines(self) -> list[str]:
        """Return the schema as human-readable lines.

        Returns:
            A header, then one line per column.
        """
        return [
            (
                f"{len(self.columns)} column(s), warm-up {self.warmup}, "
                f"horizon {self.horizon}, {len(self.labels())} label(s)"
            ),
            *[f"  {column}" for column in self.columns],
        ]


def _jsonable(value: Any) -> Any:
    """Convert a normalised parameter value into a JSON-ready one.

    Args:
        value: The value.

    Returns:
        Tuples and frozensets rendered as lists, everything else unchanged.
    """
    if isinstance(value, tuple):
        return [_jsonable(item) for item in value]
    if isinstance(value, frozenset):
        return sorted(_jsonable(item) for item in value)
    return value
