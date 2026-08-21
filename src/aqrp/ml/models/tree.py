"""A depth-limited binary decision tree, split deterministically.

One recursive partitioning of the feature space by axis-aligned thresholds, usable for
regression (squared-error impurity) and binary or multiclass classification (Gini
impurity). It is here because it is the one non-linear family that can be implemented
in a few hundred lines of numpy without adding a dependency, and because a catalogue
of only linear models makes every non-linear relationship look like noise.

**Every tie-break is written down, because a tree is made of tie-breaks.** Candidate
thresholds are the midpoints between consecutive distinct values of a feature, taken in
ascending order. Features are considered in **schema order**. When two candidate splits
reduce impurity by exactly the same amount — which happens constantly on discrete
features — the winner is the one with the **lower feature index**, and among those, the
**lower threshold**. That rule is total, so a tree fitted twice on the same data is the
same tree, on any machine, in any order the rows happen to sit in memory.

Without a stated tie-break a tree is not reproducible, and the usual implementations do
not have one: they take whichever split the loop reached first, which depends on
floating-point comparison order.

**It considers every feature at every node.** There is no random feature subsampling,
no bagging and no boosting. Those are ensembles: they fit many trees and combine them,
they need a seed, and each is a different model family with a different budget
footprint. A single tree is what this is.

**Growth is bounded by declared limits, never by a validation score.** Maximum depth,
minimum samples to split, minimum samples per leaf and a minimum impurity decrease are
all caller-declared. There is no pruning pass that consults held-out data, because that
would be fitting to the held-out data — which is the thing the whole leakage layer
exists to prevent.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np

from aqrp.ml.enums import DeterminismLevel, ModelFamily, TaskKind
from aqrp.ml.errors import ModelSpecError, PredictionError
from aqrp.ml.models.base import check_matrix, finite_or_refuse, require_rows

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from aqrp.ml.schema import FeatureSchema, TargetSchema

__all__ = ["DEFAULT_MAX_DEPTH", "DecisionTree", "FittedTree", "TreeNode"]

#: How deep a tree may grow when the caller declares no limit. Bounded rather than
#: unlimited: an unlimited tree memorises its training set, and a default that
#: memorises is a default that flatters.
DEFAULT_MAX_DEPTH = 5

#: The smallest impurity decrease that justifies a split. Zero would split on
#: floating-point noise.
DEFAULT_MIN_IMPURITY_DECREASE = 1e-12


@dataclass(frozen=True, slots=True, kw_only=True)
class TreeNode:
    """One node: either a split, or a leaf holding a prediction.

    Attributes:
        feature: Which column the node splits on, or ``-1`` for a leaf.
        threshold: Values at or below go left, above go right. ``0.0`` for a leaf.
        value: The prediction, for a leaf — the mean target for a regression, the
            majority class for a classification.
        samples: How many training rows reached this node.
        impurity: The node's impurity before splitting.
        left: The index of the left child in the flat node list, or ``-1``.
        right: The index of the right child, or ``-1``.
        distribution: For a classification leaf, the training count per class in
            ascending class order.

    Example:
        >>> TreeNode(feature=-1, value=1.5, samples=10).is_leaf
        True
    """

    feature: int = -1
    threshold: float = 0.0
    value: float = 0.0
    samples: int = 0
    impurity: float = 0.0
    left: int = -1
    right: int = -1
    distribution: tuple[float, ...] = ()

    @property
    def is_leaf(self) -> bool:
        """Return whether this node predicts rather than splits."""
        return self.feature < 0

    def describe(self) -> dict[str, Any]:
        """Return the JSON-serialisable view."""
        if self.is_leaf:
            return {
                "distribution": list(self.distribution),
                "impurity": round(self.impurity, 12),
                "kind": "leaf",
                "samples": self.samples,
                "value": self.value,
            }
        return {
            "feature": self.feature,
            "impurity": round(self.impurity, 12),
            "kind": "split",
            "left": self.left,
            "right": self.right,
            "samples": self.samples,
            "threshold": self.threshold,
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class DecisionTree:
    """A depth-limited CART configuration.

    Attributes:
        task: What kind of prediction to make.
        max_depth: How deep the tree may grow. The root is depth zero.
        min_samples_split: The fewest rows a node needs before it may split.
        min_samples_leaf: The fewest rows either child must receive for a split to be
            considered at all.
        min_impurity_decrease: The smallest impurity reduction that justifies a split.

    Raises:
        ModelSpecError: If any limit is unusable.

    Example:
        >>> tree = DecisionTree(task=TaskKind.REGRESSION, max_depth=3)
        >>> tree.family.value, tree.determinism.value
        ('tree', 'deterministic')
    """

    task: TaskKind
    max_depth: int = DEFAULT_MAX_DEPTH
    min_samples_split: int = 2
    min_samples_leaf: int = 1
    min_impurity_decrease: float = DEFAULT_MIN_IMPURITY_DECREASE

    def __post_init__(self) -> None:
        """Validate the growth limits.

        Raises:
            ModelSpecError: If any is unusable.
        """
        if self.max_depth < 1:
            message = "a tree depth starts at 1"
            raise ModelSpecError(message, context={"field": "max_depth", "value": self.max_depth})
        minimum_split = 2
        if self.min_samples_split < minimum_split:
            message = "a node needs at least two rows to split"
            raise ModelSpecError(
                message,
                context={"field": "min_samples_split", "value": self.min_samples_split},
            )
        if self.min_samples_leaf < 1:
            message = "a leaf needs at least one row"
            raise ModelSpecError(
                message,
                context={"field": "min_samples_leaf", "value": self.min_samples_leaf},
            )
        if self.min_impurity_decrease < 0.0:
            message = "a minimum impurity decrease cannot be negative"
            raise ModelSpecError(
                message,
                context={
                    "field": "min_impurity_decrease",
                    "value": self.min_impurity_decrease,
                },
            )

    @property
    def family(self) -> ModelFamily:
        """Return the model family."""
        return ModelFamily.TREE

    @property
    def determinism(self) -> DeterminismLevel:
        """Return how reproducible fitting this model is.

        Returns:
            ``DETERMINISTIC``. Every feature is considered at every node, thresholds
            are enumerated in ascending order, and ties are broken by the lower feature
            index and then the lower threshold. There is no sampling anywhere, so no
            seed is needed and none is accepted.
        """
        return DeterminismLevel.DETERMINISTIC

    def hyperparameters(self) -> dict[str, Any]:
        """Return the declared configuration.

        Returns:
            The growth limits and **the task**, for the reason
            :meth:`~aqrp.ml.models.baseline.BaselineModel.hyperparameters` gives: the
            registry's factory takes the task, and a resolved specification has to be
            able to rebuild the model it describes.
        """
        return {
            "max_depth": self.max_depth,
            "min_impurity_decrease": self.min_impurity_decrease,
            "min_samples_leaf": self.min_samples_leaf,
            "min_samples_split": self.min_samples_split,
            "task": self.task.value,
        }

    def fit(
        self,
        features: NDArray[np.float64],
        target: NDArray[np.float64],
        *,
        feature_schema: FeatureSchema,
        target_schema: TargetSchema,
        weights: NDArray[np.float64] | None = None,
        seed: int | None = None,
    ) -> FittedTree:
        """Grow the tree by recursive binary partitioning.

        Args:
            features: The training design matrix.
            target: The training target.
            feature_schema: What the columns are.
            target_schema: What the target is.
            weights: Ignored. Weighted impurity is not implemented, and the fit says
                so rather than silently ignoring the weights a caller supplied.
            seed: Ignored. Nothing here is random.

        Returns:
            The fitted tree.

        Raises:
            FitError: If there are too few rows or a value is not finite.
            ModelSpecError: If sample weights were supplied.
        """
        del seed
        if weights is not None:
            message = (
                "this decision tree does not implement weighted impurity; supplying "
                "weights it would ignore would misreport what was fitted"
            )
            raise ModelSpecError(message, context={"family": self.family.value})
        require_rows(features, target, minimum=1)
        finite_or_refuse(features, what="design matrix")
        finite_or_refuse(target, what="target")

        classes = (
            tuple(float(item) for item in np.unique(target)) if self.task.is_classification else ()
        )
        nodes: list[TreeNode] = []
        self._grow(features, target, classes, depth=0, nodes=nodes)
        return FittedTree(
            task=self.task,
            nodes=tuple(nodes),
            feature_schema=feature_schema,
            target_schema=(target_schema.with_classes(classes) if classes else target_schema),
            hyperparameters_used=self.hyperparameters(),
            training_rows=int(features.shape[0]),
        )

    def _grow(
        self,
        features: NDArray[np.float64],
        target: NDArray[np.float64],
        classes: tuple[float, ...],
        *,
        depth: int,
        nodes: list[TreeNode],
    ) -> int:
        """Grow one subtree and return the index of its root in the flat node list.

        Args:
            features: The rows reaching this node.
            target: Their targets.
            classes: The class labels, for a classification.
            depth: How deep this node is.
            nodes: The flat node list, appended to in place.

        Returns:
            The index this node occupies.
        """
        index = len(nodes)
        nodes.append(TreeNode())
        impurity = _impurity(target, classes)
        leaf = _leaf(target, classes, impurity)

        if depth >= self.max_depth or target.size < self.min_samples_split or impurity <= 0.0:
            nodes[index] = TreeNode(
                feature=-1,
                value=leaf[0],
                samples=int(target.size),
                impurity=impurity,
                distribution=leaf[1],
            )
            return index

        split = self._best_split(features, target, classes, impurity)
        if split is None:
            nodes[index] = TreeNode(
                feature=-1,
                value=leaf[0],
                samples=int(target.size),
                impurity=impurity,
                distribution=leaf[1],
            )
            return index

        column, threshold = split
        mask = features[:, column] <= threshold
        left = self._grow(features[mask], target[mask], classes, depth=depth + 1, nodes=nodes)
        right = self._grow(features[~mask], target[~mask], classes, depth=depth + 1, nodes=nodes)
        nodes[index] = TreeNode(
            feature=column,
            threshold=threshold,
            samples=int(target.size),
            impurity=impurity,
            left=left,
            right=right,
        )
        return index

    def _best_split(
        self,
        features: NDArray[np.float64],
        target: NDArray[np.float64],
        classes: tuple[float, ...],
        parent_impurity: float,
    ) -> tuple[int, float] | None:
        """Return the split that reduces impurity most, with a total tie-break.

        Args:
            features: The rows reaching this node.
            target: Their targets.
            classes: The class labels, for a classification.
            parent_impurity: This node's impurity before splitting.

        Returns:
            The ``(feature index, threshold)`` of the best split, or ``None`` when no
            candidate clears the declared minimum decrease.

        Note:
            Features are visited in **ascending index** order and thresholds in
            **ascending value** order, and a candidate replaces the incumbent only when
            it is **strictly** better. Between those two rules the winner of any tie is
            the lowest feature index and then the lowest threshold — which is what makes
            the tree reproducible on data full of discrete features, where exact ties
            are the norm rather than the exception.
        """
        rows = int(target.size)
        best_gain = self.min_impurity_decrease
        best: tuple[int, float] | None = None

        for column in range(features.shape[1]):
            values = features[:, column]
            distinct = np.unique(values)
            if distinct.size < 2:  # noqa: PLR2004 - a constant column cannot split
                continue
            thresholds = (distinct[:-1] + distinct[1:]) / 2.0
            for threshold in thresholds:
                mask = values <= threshold
                left_rows = int(np.sum(mask))
                right_rows = rows - left_rows
                if left_rows < self.min_samples_leaf or right_rows < self.min_samples_leaf:
                    continue
                weighted = (
                    left_rows * _impurity(target[mask], classes)
                    + right_rows * _impurity(target[~mask], classes)
                ) / rows
                gain = parent_impurity - weighted
                if gain > best_gain:
                    best_gain = gain
                    best = (column, float(threshold))
        return best


@dataclass(frozen=True, slots=True, kw_only=True)
class FittedTree:
    """A grown tree, stored as a flat node list.

    Attributes:
        task: What kind of prediction it makes.
        nodes: The nodes, the root at index zero.
        feature_schema: The schema it was fitted against.
        target_schema: What it predicts.
        hyperparameters_used: The configuration that grew it.
        training_rows: How many observations it saw.

    Example:
        >>> import numpy as np
        >>> from aqrp.ml.enums import TaskKind
        >>> from aqrp.ml.schema import FeatureSchema, TargetSchema
        >>> rows = np.array([[0.0], [1.0], [2.0], [3.0]])
        >>> values = np.array([0.0, 0.0, 10.0, 10.0])
        >>> fitted = DecisionTree(task=TaskKind.REGRESSION, max_depth=2).fit(
        ...     rows,
        ...     values,
        ...     feature_schema=FeatureSchema(names=("x",)),
        ...     target_schema=TargetSchema(name="y", task=TaskKind.REGRESSION),
        ... )
        >>> fitted.predict(np.array([[0.5], [2.5]])).tolist()
        [0.0, 10.0]
        >>> fitted.depth
        1
    """

    task: TaskKind
    nodes: tuple[TreeNode, ...]
    feature_schema: FeatureSchema
    target_schema: TargetSchema
    hyperparameters_used: dict[str, Any]
    training_rows: int = 0

    @property
    def family(self) -> ModelFamily:
        """Return the model family."""
        return ModelFamily.TREE

    @property
    def leaf_count(self) -> int:
        """Return how many leaves the tree has."""
        return sum(1 for node in self.nodes if node.is_leaf)

    @property
    def depth(self) -> int:
        """Return how deep the tree actually grew.

        Returns:
            The longest root-to-leaf path in edges. A tree that could not split at all
            has depth ``0``.
        """
        return self._depth_from(0)

    def _depth_from(self, index: int) -> int:
        """Return the depth of the subtree rooted at one node.

        Args:
            index: The node's index.

        Returns:
            The longest path in edges.
        """
        node = self.nodes[index]
        if node.is_leaf:
            return 0
        return 1 + max(self._depth_from(node.left), self._depth_from(node.right))

    def parameters(self) -> dict[str, Any]:
        """Return the fitted state."""
        return {
            "classes": list(self.target_schema.classes),
            "depth": self.depth,
            "hyperparameters": dict(sorted(self.hyperparameters_used.items())),
            "leaf_count": self.leaf_count,
            "nodes": [node.describe() for node in self.nodes],
            "training_rows": self.training_rows,
        }

    def predict(self, features: NDArray[np.float64]) -> NDArray[np.float64]:
        """Route every row to a leaf and return its value.

        Args:
            features: A design matrix with the columns this model was fitted against.

        Returns:
            One prediction per row.

        Raises:
            PredictionError: If the matrix does not match the fitted schema.
        """
        check_matrix(features, self.feature_schema, family=self.family)
        return np.array([self.nodes[self._route(row)].value for row in features], dtype=np.float64)

    def predict_proba(self, features: NDArray[np.float64]) -> NDArray[np.float64]:
        """Return the class distribution of each row's leaf.

        Args:
            features: A design matrix with the columns this model was fitted against.

        Returns:
            An array of shape ``(rows, classes)``, each row the training class
            proportions of the leaf the row reached, in ascending class order.

        Raises:
            PredictionError: If the model is not a classifier, or the matrix does not
                match the fitted schema.
        """
        if not self.task.is_classification:
            message = "a regression tree produces no class probabilities"
            raise PredictionError(message, context={"task": self.task.value})
        check_matrix(features, self.feature_schema, family=self.family)
        width = len(self.target_schema.classes)
        output = np.zeros((features.shape[0], width), dtype=np.float64)
        for position, row in enumerate(features):
            leaf = self.nodes[self._route(row)]
            total = sum(leaf.distribution) or 1.0
            output[position] = np.asarray(leaf.distribution, dtype=np.float64) / total
        return output

    def _route(self, row: NDArray[np.float64]) -> int:
        """Return the index of the leaf one row reaches.

        Args:
            row: One observation.

        Returns:
            The leaf's index.
        """
        index = 0
        while not self.nodes[index].is_leaf:
            node = self.nodes[index]
            index = node.left if row[node.feature] <= node.threshold else node.right
        return index

    def explain(self) -> dict[str, Any]:
        """Return the model-native explanation.

        Returns:
            The structure summary and the impurity decrease attributable to each
            feature, weighted by the rows reaching each split. Reported as a
            **description of this fitted tree**, not as a recommendation: this module
            does not act on it, drop a feature because of it, or rank features across
            models. A tree's importance is also known to favour high-cardinality
            features, and the note says so rather than leaving a reader to be misled.
        """
        importance = dict.fromkeys(self.feature_schema.names, 0.0)
        total = float(self.nodes[0].samples) if self.nodes else 0.0
        for node in self.nodes:
            if node.is_leaf or total <= 0.0:
                continue
            left, right = self.nodes[node.left], self.nodes[node.right]
            weighted = (
                node.samples * node.impurity
                - left.samples * left.impurity
                - right.samples * right.impurity
            ) / total
            importance[self.feature_schema.names[node.feature]] += max(0.0, weighted)
        return {
            "depth": self.depth,
            "family": self.family.value,
            "impurity_decrease": {name: round(value, 12) for name, value in importance.items()},
            "leaf_count": self.leaf_count,
            "node_count": len(self.nodes),
            "note": (
                "impurity decrease describes this fitted tree and is not a feature "
                "ranking; it favours high-cardinality features, and this module "
                "neither corrects for that nor acts on the numbers"
            ),
        }


def _impurity(target: NDArray[np.float64], classes: tuple[float, ...]) -> float:
    """Return a node's impurity.

    Args:
        target: The targets reaching the node.
        classes: The class labels, empty for a regression.

    Returns:
        The Gini impurity for a classification, the target variance for a regression,
        and ``0.0`` for an empty node.
    """
    if target.size == 0:
        return 0.0
    if not classes:
        return float(np.var(target))
    proportions = np.array([float(np.sum(target == label)) / target.size for label in classes])
    return float(1.0 - np.sum(proportions**2))


def _leaf(
    target: NDArray[np.float64], classes: tuple[float, ...], impurity: float
) -> tuple[float, tuple[float, ...]]:
    """Return a leaf's prediction and its class distribution.

    Args:
        target: The targets reaching the leaf.
        classes: The class labels, empty for a regression.
        impurity: The leaf's impurity, unused but kept in the signature so the call
            sites read the same.

    Returns:
        The prediction and, for a classification, the training count per class. The
        classification prediction is the majority class, ties broken by the **smaller
        label** — the same total tie-break the split search uses, for the same reason.
    """
    del impurity
    if not classes:
        return float(np.mean(target)) if target.size else 0.0, ()
    counts = tuple(float(np.sum(target == label)) for label in classes)
    return float(classes[int(np.argmax(counts))]), counts
