"""What the columns of a design matrix are, and what the target means.

Two frozen values. :class:`FeatureSchema` says which columns occupy which positions
and what each one meant when it was built; :class:`TargetSchema` says which column is
being predicted, what kind of prediction that is, and how far ahead it looks.

**Order is part of the feature schema and of nothing else in this package.** A design
matrix is positional: column 3 is whatever column 3 was during the fit, and a model
handed the same columns in a different order produces confident nonsense with nothing
in the numbers to say so. So the schema is an ordered tuple, its identity covers the
order, and a prediction whose schema does not match the one the model was fitted
against is refused rather than reordered. Reordering silently would be the helpful
thing to do and the wrong one — it would hide the fact that a caller's pipeline
changed.

**Per-column fingerprints come from Module 017 and are not recomputed here.** A
``ColumnSpec`` already carries a fingerprint over the recipe that produced it, so a
feature whose *definition* changed while its name did not changes this schema's
identity. A name-only digest would miss exactly that case, which is the one that
silently invalidates a stored model.

**The target's horizon is carried, not inferred.** Module 017 records how far forward
a label reads. This module copies that number and uses it to decide whether the gap
between two partitions is wide enough — which is the whole of the purge check in
:mod:`aqrp.ml.leakage`. Inferring a horizon from the values would mean guessing, and
a guessed purge is no purge.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aqrp.ml.enums import TaskKind
from aqrp.ml.errors import ModelSpecError
from aqrp.ml.identity import feature_schema_identity
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from aqrp.datasets.columns import DatasetSchema

__all__ = ["FeatureSchema", "TargetSchema"]


@dataclass(frozen=True, slots=True, kw_only=True)
class FeatureSchema:
    """The ordered columns of a design matrix.

    Attributes:
        names: The feature names, in the order they occupy columns. Ordered and
            duplicate-free.
        fingerprints: Module 017's per-column fingerprint, by name, where the caller
            has one. Absent entries are recorded as absent rather than filled in.
        roles: Module 017's ``ColumnRole`` value per column, by name, where known.
            Carried so that :mod:`aqrp.ml.leakage` can refuse a forward-looking
            feature without re-deriving what the column is.
        horizons: Module 017's declared horizon per column, by name. A non-zero
            horizon on a *feature* is a leakage finding, checked elsewhere and recorded
            here.

    Raises:
        ModelSpecError: If the schema is empty, holds a blank name, or repeats a name.

    Example:
        >>> schema = FeatureSchema(names=("x1", "x2"))
        >>> schema.width
        2
        >>> schema.position("x2")
        1
        >>> schema.schema_id.startswith("fx-")
        True
        >>> FeatureSchema(names=("x2", "x1")).schema_id != schema.schema_id
        True
    """

    names: tuple[str, ...]
    fingerprints: Mapping[str, str] = field(default_factory=dict)
    roles: Mapping[str, str] = field(default_factory=dict)
    horizons: Mapping[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Validate the schema where it is built.

        Raises:
            ModelSpecError: If the schema is empty, a name is blank, or a name repeats.
        """
        if not self.names:
            message = "a feature schema needs at least one column"
            raise ModelSpecError(message, context={"field": "names"})
        for name in self.names:
            if not name.strip():
                message = "a feature name cannot be blank"
                raise ModelSpecError(message, context={"field": "names"})
        duplicates = sorted({name for name in self.names if self.names.count(name) > 1})
        if duplicates:
            message = "a feature schema names each column once"
            raise ModelSpecError(message, context={"field": "names", "duplicates": duplicates})

    @classmethod
    def of_dataset(cls, schema: DatasetSchema, names: Sequence[str]) -> FeatureSchema:
        """Build a feature schema from a Module 017 dataset schema.

        The route a caller should normally take, because it carries the fingerprints,
        the roles and the horizons across rather than leaving them empty — and those
        three are what every leakage check reads.

        Args:
            schema: The dataset's schema.
            names: The feature names to use, in the order they will occupy columns.

        Returns:
            The feature schema.

        Raises:
            ModelSpecError: If a named column is not in the dataset schema.
        """
        missing = sorted(set(names) - set(schema.names()))
        if missing:
            message = "the dataset schema does not hold every named feature"
            raise ModelSpecError(
                message, context={"missing": missing, "available": list(schema.names())}
            )
        columns = {column.name: column for column in schema}
        return cls(
            names=tuple(names),
            fingerprints={
                name: columns[name].fingerprint for name in names if columns[name].fingerprint
            },
            roles={name: columns[name].role.value for name in names},
            horizons={name: columns[name].horizon for name in names},
        )

    @property
    def width(self) -> int:
        """Return how many columns the design matrix has."""
        return len(self.names)

    @property
    def schema_id(self) -> str:
        """Return the schema's identity.

        Returns:
            The ``fx-`` identifier, over the names **in order** and their per-column
            fingerprints.
        """
        return feature_schema_identity(names=self.names, fingerprints=self.fingerprints)

    def position(self, name: str) -> int:
        """Return which column a feature occupies.

        Args:
            name: The feature's name.

        Returns:
            The zero-based column index.

        Raises:
            ModelSpecError: If the schema does not hold the feature.
        """
        try:
            return self.names.index(name)
        except ValueError as error:
            message = "the feature schema does not hold that column"
            raise ModelSpecError(
                message, context={"name": name, "names": list(self.names)}, cause=error
            ) from error

    def matches(self, other: FeatureSchema) -> bool:
        """Return whether two schemas are the same design matrix.

        Args:
            other: The schema to compare with.

        Returns:
            Whether the identities agree — which means the same names, in the same
            order, with the same per-column fingerprints. Deliberately strict: a
            prediction matrix that merely has the right *width* is the mistake this
            exists to catch.
        """
        return self.schema_id == other.schema_id

    def forward_looking(self) -> tuple[str, ...]:
        """Return the features that read past their own row's instant.

        Returns:
            Every feature whose Module 017 role is forward-looking or whose declared
            horizon is positive, sorted. Empty is the only acceptable answer for a
            schema a model may be fitted against, and :mod:`aqrp.ml.leakage` is what
            refuses the rest.
        """
        from aqrp.datasets.enums import ColumnRole  # noqa: PLC0415 - avoids a load cycle

        offending: set[str] = set()
        for name in self.names:
            role = self.roles.get(name, "")
            if role and ColumnRole(role).is_forward_looking:
                offending.add(name)
            if self.horizons.get(name, 0) > 0:
                offending.add(name)
        return tuple(sorted(offending))

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view."""
        return {
            "fingerprints": dict(sorted(self.fingerprints.items())),
            "forward_looking": list(self.forward_looking()),
            "horizons": dict(sorted(self.horizons.items())),
            "names": list(self.names),
            "roles": dict(sorted(self.roles.items())),
            "schema_id": self.schema_id,
            "width": self.width,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> FeatureSchema:
        """Rebuild a schema from its document.

        Args:
            payload: A document produced by :meth:`describe`.

        Returns:
            The schema.

        Raises:
            ModelSpecError: If the document is malformed.
        """
        try:
            return cls(
                names=tuple(str(item) for item in payload["names"]),
                fingerprints=dict(payload.get("fingerprints", {})),
                roles=dict(payload.get("roles", {})),
                horizons={
                    str(key): int(value) for key, value in dict(payload.get("horizons", {})).items()
                },
            )
        except (KeyError, TypeError, ValueError) as error:
            message = "feature-schema document is malformed"
            raise ModelSpecError(message, context={"detail": str(error)}, cause=error) from error

    def __len__(self) -> int:
        """Return how many columns the schema holds."""
        return len(self.names)

    def __contains__(self, name: object) -> bool:
        """Return whether the schema holds a named column."""
        return name in self.names

    def __iter__(self) -> Iterator[str]:
        """Iterate the feature names in column order."""
        return iter(self.names)

    def __str__(self) -> str:
        """Render the schema as its width and identity."""
        return f"{self.width} feature(s) {self.schema_id}"


@dataclass(frozen=True, slots=True, kw_only=True)
class TargetSchema:
    """What is being predicted, and what kind of prediction that is.

    Attributes:
        name: The target column's name.
        task: What kind of prediction. **Declared, never inferred** — a binary target
            encoded as ``0.0``/``1.0`` is indistinguishable from a two-valued
            regression target, and a module that guessed would silently change which
            metrics mean anything.
        horizon: How many rows forward the target reads, from Module 017's column
            specification. Used by the purge check and recorded on every artefact.
        classes: The class labels, in ascending order, for a classification task.
            Declared by the caller or resolved from the *training* partition alone —
            never from the full column, because the set of classes present in the test
            partition is information from the test partition.
        fingerprint: Module 017's fingerprint for the column, where the caller has one.

    Raises:
        ModelSpecError: If the name is blank, the horizon is negative, or a
            classification task declares fewer than two classes.

    Example:
        >>> target = TargetSchema(name="y", task=TaskKind.REGRESSION)
        >>> target.is_classification
        False
        >>> TargetSchema(
        ...     name="up", task=TaskKind.BINARY_CLASSIFICATION, classes=(0.0, 1.0)
        ... ).class_count
        2
    """

    name: str
    task: TaskKind
    horizon: int = 0
    classes: tuple[float, ...] = ()
    fingerprint: str = ""

    def __post_init__(self) -> None:
        """Validate the schema where it is built.

        Raises:
            ModelSpecError: If the name is blank, the horizon is negative, or a
                classification declares fewer than two classes.
        """
        if not self.name.strip():
            message = "a target schema must name its column"
            raise ModelSpecError(message, context={"field": "name"})
        if self.horizon < 0:
            message = "a target horizon cannot be negative"
            raise ModelSpecError(message, context={"field": "horizon", "value": self.horizon})
        minimum_classes = 2
        if self.task.is_classification and self.classes and len(self.classes) < minimum_classes:
            message = "a classification target needs at least two classes"
            raise ModelSpecError(
                message, context={"field": "classes", "classes": list(self.classes)}
            )
        if self.classes != tuple(sorted(self.classes)):
            message = "class labels are recorded in ascending order"
            raise ModelSpecError(
                message, context={"field": "classes", "classes": list(self.classes)}
            )

    @classmethod
    def of_dataset(cls, schema: DatasetSchema, name: str, task: TaskKind) -> TargetSchema:
        """Build a target schema from a Module 017 dataset schema.

        Args:
            schema: The dataset's schema.
            name: The target column's name.
            task: What kind of prediction it is.

        Returns:
            The target schema, carrying the column's declared horizon and fingerprint.

        Raises:
            ModelSpecError: If the dataset schema does not hold the column.
        """
        if name not in schema:
            message = "the dataset schema does not hold that target column"
            raise ModelSpecError(message, context={"name": name, "available": list(schema.names())})
        column = schema.column(name)
        return cls(
            name=name,
            task=task,
            horizon=column.horizon,
            fingerprint=column.fingerprint,
        )

    @property
    def is_classification(self) -> bool:
        """Return whether the target is a class rather than a quantity."""
        return self.task.is_classification

    @property
    def class_count(self) -> int:
        """Return how many classes were declared, or ``0`` for a regression."""
        return len(self.classes)

    def with_classes(self, classes: Sequence[float]) -> TargetSchema:
        """Return a copy carrying resolved class labels.

        Args:
            classes: The labels, which the caller resolved from the **training**
                partition alone.

        Returns:
            A new schema. The original is unchanged.

        Raises:
            ModelSpecError: If the result is not a valid schema.
        """
        return TargetSchema(
            name=self.name,
            task=self.task,
            horizon=self.horizon,
            classes=tuple(sorted(float(item) for item in classes)),
            fingerprint=self.fingerprint,
        )

    def fingerprint_of(self) -> str:
        """Return the digest of the whole target declaration."""
        return hash_value({"kind": "ml-target-schema", **self.describe()})

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view."""
        return {
            "classes": list(self.classes),
            "column_fingerprint": self.fingerprint,
            "horizon": self.horizon,
            "name": self.name,
            "task": self.task.value,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> TargetSchema:
        """Rebuild a schema from its document.

        Args:
            payload: A document produced by :meth:`describe`.

        Returns:
            The schema.

        Raises:
            ModelSpecError: If the document is malformed or names an unknown task.
        """
        try:
            return cls(
                name=str(payload["name"]),
                task=TaskKind(payload["task"]),
                horizon=int(payload.get("horizon", 0)),
                classes=tuple(float(item) for item in payload.get("classes", ())),
                fingerprint=str(payload.get("column_fingerprint", "")),
            )
        except (KeyError, TypeError, ValueError) as error:
            message = "target-schema document is malformed"
            raise ModelSpecError(message, context={"detail": str(error)}, cause=error) from error

    def __str__(self) -> str:
        """Render the target as its name and task."""
        return f"{self.name} [{self.task.value}]"
