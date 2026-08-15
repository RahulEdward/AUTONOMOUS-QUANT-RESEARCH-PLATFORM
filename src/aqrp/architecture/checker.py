"""The architecture checker.

Architecture documents rot because nothing verifies them. This module makes the
contract executable: it parses every module under ``src/aqrp``, extracts the
imports, and reports five classes of violation.

**Layer violations.** A package importing something its layer does not permit.
This is what stops the domain from acquiring a dependency on the database, and
the kernel from acquiring one on anything at all.

**Boundary violations.** A package importing something a declared
:class:`~aqrp.architecture.contract.Boundary` forbids, *even though its layer
permits it*. The application layer declares ``allow_intra_layer``, so the layer
rules alone would let the backtest engine import the optimiser, the ML layer or
the research orchestrator. That is the one import the engine must never make,
and a permissive table cannot express it.

**Import cycles.** Two modules that import each other, directly or through a
chain. Cycles make initialisation order significant, make modules impossible to
test in isolation, and are the usual first symptom of a missing abstraction.

**Undeclared packages.** A package on disk that ``architecture.yaml`` does not
declare. Adding a package must be a deliberate architectural act, not a
side effect of creating a directory.

**Missing packages.** A declared package with no directory. Usually a rename
that updated the code and not the contract.

Imports are read with :mod:`ast`, so nothing is executed and the checker cannot
be affected by import side effects. Imports guarded by ``if TYPE_CHECKING:``
still count for layering - a type dependency is a design dependency - but are
excluded from cycle detection, since they impose no runtime ordering constraint.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from aqrp.architecture.contract import ArchitectureContract, load_contract

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from pathlib import Path

__all__ = ["ImportEdge", "Violation", "check_architecture", "iter_imports"]


@dataclass(frozen=True, slots=True)
class ImportEdge:
    """One import of a platform module by another.

    Attributes:
        source_module: Fully qualified importing module.
        source_package: Its top-level package under ``aqrp``.
        target_module: Fully qualified imported module.
        target_package: Its top-level package under ``aqrp``.
        line: Line number of the import statement.
        type_checking_only: Whether the import is guarded by ``TYPE_CHECKING``.
    """

    source_module: str
    source_package: str
    target_module: str
    target_package: str
    line: int
    type_checking_only: bool


@dataclass(frozen=True, slots=True)
class Violation:
    """A breach of the architecture contract.

    Attributes:
        kind: ``layer``, ``boundary``, ``cycle``, ``undeclared_package`` or
            ``missing_package``.
        detail: Human-readable description, phrased so it can be pasted into a
            review comment without further explanation.
        location: ``file:line`` when the violation has one.
    """

    kind: str
    detail: str
    location: str = ""

    def __str__(self) -> str:
        """Render as ``kind: detail (location)``."""
        suffix = f" ({self.location})" if self.location else ""
        return f"{self.kind}: {self.detail}{suffix}"


@dataclass(frozen=True, slots=True)
class CheckReport:
    """The outcome of a full check.

    Attributes:
        violations: Every breach found, in discovery order.
        modules_scanned: How many modules were parsed.
        edges: Every intra-platform import edge found.
    """

    violations: tuple[Violation, ...]
    modules_scanned: int
    edges: tuple[ImportEdge, ...] = field(default=())

    @property
    def ok(self) -> bool:
        """Return whether the source tree satisfies the contract."""
        return not self.violations

    def summary(self) -> str:
        """Return a one-line summary for CLI and CI output.

        Returns:
            A sentence stating what was scanned and what was found.
        """
        if self.ok:
            return (
                f"architecture OK: {self.modules_scanned} modules, "
                f"{len(self.edges)} internal imports, 0 violations"
            )
        return (
            f"architecture FAILED: {len(self.violations)} violation(s) "
            f"across {self.modules_scanned} modules"
        )


def _package_of(module_name: str, import_root: str) -> str:
    """Return the top-level platform package a module belongs to.

    Args:
        module_name: Fully qualified module name.
        import_root: The platform's import root, normally ``aqrp``.

    Returns:
        The package name, or an empty string for modules outside the platform
        and for the platform's own top-level modules.
    """
    prefix = f"{import_root}."
    if not module_name.startswith(prefix):
        return ""
    return module_name[len(prefix) :].split(".", maxsplit=1)[0]


def _module_name(path: Path, package_root: Path, import_root: str) -> str:
    """Derive a module's dotted name from its path.

    Args:
        path: The source file.
        package_root: Directory holding the platform's packages.
        import_root: The platform's import root.

    Returns:
        The fully qualified module name.
    """
    relative = path.relative_to(package_root).with_suffix("")
    parts = list(relative.parts)
    if parts and parts[-1] == "__init__":
        parts.pop()
    return ".".join([import_root, *parts])


def iter_imports(path: Path, package_root: Path, import_root: str) -> Iterator[ImportEdge]:
    """Yield the platform imports made by one source file.

    Args:
        path: The source file to parse.
        package_root: Directory holding the platform's packages.
        import_root: The platform's import root.

    Yields:
        One edge per imported platform module. Imports of third-party and
        standard-library modules are ignored - the contract governs internal
        structure, and external dependencies are governed by the requirements
        files instead.
    """
    source_module = _module_name(path, package_root, import_root)
    source_package = _package_of(source_module, import_root)
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))

    for node, guarded in _walk_with_type_checking(tree):
        if isinstance(node, ast.Import):
            targets = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            # `level > 0` is a relative import, which the lint configuration
            # forbids outright; treating it as external here keeps the checker
            # from crediting it as an internal edge.
            targets = [node.module] if node.level == 0 and node.module else []
        else:
            continue

        for target in targets:
            if not target.startswith(f"{import_root}."):
                continue
            yield ImportEdge(
                source_module=source_module,
                source_package=source_package,
                target_module=target,
                target_package=_package_of(target, import_root),
                line=node.lineno,
                type_checking_only=guarded,
            )


def _walk_with_type_checking(tree: ast.AST) -> Iterator[tuple[ast.AST, bool]]:
    """Walk an AST, tracking whether each node is under ``if TYPE_CHECKING``.

    Args:
        tree: The parsed module.

    Yields:
        ``(node, type_checking_only)`` pairs.
    """

    def visit(node: ast.AST, *, guarded: bool) -> Iterator[tuple[ast.AST, bool]]:
        yield node, guarded
        for child in ast.iter_child_nodes(node):
            child_guarded = guarded or (
                isinstance(node, ast.If)
                and _is_type_checking_test(node.test)
                and child in node.body
            )
            yield from visit(child, guarded=child_guarded)

    yield from visit(tree, guarded=False)


def _is_type_checking_test(test: ast.expr) -> bool:
    """Return whether an ``if`` test is the ``TYPE_CHECKING`` guard.

    Args:
        test: The test expression.

    Returns:
        ``True`` for ``TYPE_CHECKING`` and ``typing.TYPE_CHECKING``.
    """
    if isinstance(test, ast.Name):
        return test.id == "TYPE_CHECKING"
    if isinstance(test, ast.Attribute):
        return test.attr == "TYPE_CHECKING"
    return False


def check_architecture(
    contract: ArchitectureContract | None = None,
    *,
    root: Path | str | None = None,
) -> CheckReport:
    """Verify the source tree against the architecture contract.

    Args:
        contract: A pre-loaded contract; loaded from disk when omitted.
        root: Project root, used when loading the contract.

    Returns:
        The report. Violations are returned rather than raised, so a caller can
        present all of them at once - fixing structural problems one error per
        run is intolerable.

    Raises:
        ArchitectureError: If the contract itself is missing or inconsistent.
    """
    resolved = contract if contract is not None else load_contract(root)
    violations: list[Violation] = []
    edges: list[ImportEdge] = []

    on_disk = _packages_on_disk(resolved)
    declared = resolved.declared_packages()

    violations.extend(
        Violation(
            kind="undeclared_package",
            detail=(
                f"package '{package}' exists on disk but is not declared in "
                "architecture.yaml; declare it in a layer and assign it to a "
                "roadmap module"
            ),
            location=str(resolved.package_root / package),
        )
        for package in sorted(on_disk - declared)
    )
    violations.extend(
        Violation(
            kind="missing_package",
            detail=(
                f"package '{package}' is declared in architecture.yaml but has "
                "no directory under the package root"
            ),
            location=str(resolved.package_root / package),
        )
        for package in sorted(declared - on_disk)
    )

    scanned = 0
    for path in sorted(resolved.package_root.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        scanned += 1
        for edge in iter_imports(path, resolved.package_root, resolved.import_root):
            edges.append(edge)
            violations.extend(_check_edge(edge, resolved, path))

    violations.extend(_detect_cycles(edges, resolved))

    return CheckReport(violations=tuple(violations), modules_scanned=scanned, edges=tuple(edges))


def _packages_on_disk(contract: ArchitectureContract) -> frozenset[str]:
    """Return the platform packages present in the source tree.

    Args:
        contract: The loaded contract.

    Returns:
        Directory names under the package root that are Python packages.
    """
    ignored = set(contract.options.get("ignored_package_names", ()))
    if not contract.package_root.is_dir():
        return frozenset()
    return frozenset(
        entry.name
        for entry in contract.package_root.iterdir()
        if entry.is_dir() and entry.name not in ignored and (entry / "__init__.py").is_file()
    )


def _check_edge(
    edge: ImportEdge,
    contract: ArchitectureContract,
    path: Path,
) -> list[Violation]:
    """Check one import against the layering rules and the boundaries.

    Args:
        edge: The import edge.
        contract: The loaded contract.
        path: The importing file, for the violation location.

    Returns:
        Any violations the edge produces. An import can breach both a layer and
        a boundary, and both are reported: they are different rules with
        different remedies.
    """
    if not edge.source_package or not edge.target_package:
        # Imports of `aqrp` itself are unconstrained: they carry no layer.
        return []
    if edge.source_package == edge.target_package:
        return []

    source_layer = contract.layer_of(edge.source_package)
    target_layer = contract.layer_of(edge.target_package)
    if source_layer is None or target_layer is None:
        # Either end is a top-level module such as `aqrp.__main__`, which
        # belongs to no package, or an undeclared package - which is already
        # reported once as `undeclared_package`. Reporting every one of its
        # imports as well would bury the single actionable finding.
        return []

    violations = _check_boundaries(edge, contract, path)

    if edge.target_package in contract.permitted_packages(edge.source_package):
        return violations

    source_name = source_layer.name
    target_name = target_layer.name
    violations.append(
        Violation(
            kind="layer",
            detail=(
                f"{edge.source_module} ({edge.source_package}/{source_name}) imports "
                f"{edge.target_module} ({edge.target_package}/{target_name}), which its "
                "layer does not permit"
            ),
            location=f"{path}:{edge.line}",
        )
    )
    return violations


def _check_boundaries(
    edge: ImportEdge,
    contract: ArchitectureContract,
    path: Path,
) -> list[Violation]:
    """Check one import against the declared boundaries.

    Unlike the layer check this runs on every edge, including edges the layer
    table permits: a boundary exists precisely to forbid something permitted.

    Args:
        edge: The import edge.
        contract: The loaded contract.
        path: The importing file, for the violation location.

    Returns:
        One violation per boundary the edge breaches, carrying the boundary's
        stated reason - a rule whose message does not say why it exists is a
        rule that gets suppressed rather than obeyed.
    """
    violations: list[Violation] = []
    for boundary in contract.boundaries_for(edge.source_package):
        forbidden = set(boundary.must_not_import)
        if boundary.forbid_later_modules:
            owner = contract.owning_module(edge.target_package)
            if owner is not None and owner.number > boundary.module:
                forbidden.add(edge.target_package)
        if edge.target_package not in forbidden or edge.target_package == edge.source_package:
            continue

        guarded = " (under TYPE_CHECKING)" if edge.type_checking_only else ""
        violations.append(
            Violation(
                kind="boundary",
                detail=(
                    f"{edge.source_module} imports {edge.target_module}{guarded}, which the "
                    f"'{boundary.name}' boundary forbids: {boundary.reason} "
                    f"See {boundary.adr}."
                ),
                location=f"{path}:{edge.line}",
            )
        )
    return violations


def _detect_cycles(
    edges: Sequence[ImportEdge],
    contract: ArchitectureContract,
) -> list[Violation]:
    """Find runtime import cycles between platform modules.

    Args:
        edges: Every internal import edge found.
        contract: The loaded contract, for the cycle-handling option.

    Returns:
        One violation per strongly connected component larger than a single
        module.
    """
    ignore_type_checking = bool(contract.options.get("cycles_ignore_type_checking", True))
    graph: dict[str, set[str]] = {}
    for edge in edges:
        if ignore_type_checking and edge.type_checking_only:
            continue
        graph.setdefault(edge.source_module, set()).add(edge.target_module)
        graph.setdefault(edge.target_module, set())

    return [
        Violation(kind="cycle", detail="import cycle: " + " -> ".join(sorted(component)))
        for component in _strongly_connected_components(graph)
        if len(component) > 1
    ]


def _strongly_connected_components(  # noqa: C901 - Tarjan's algorithm; splitting it hides it
    graph: dict[str, set[str]],
) -> list[set[str]]:
    """Return the strongly connected components of a directed graph.

    Implements Tarjan's algorithm iteratively. An iterative formulation is used
    deliberately: the platform's module graph is deep enough that a recursive
    one risks exhausting the interpreter's stack on a large codebase, which
    would turn the checker itself into a source of failures.

    Args:
        graph: Adjacency mapping.

    Returns:
        The components, each a set of node names.
    """
    index_of: dict[str, int] = {}
    low_link: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    components: list[set[str]] = []
    counter = 0

    for start in sorted(graph):
        if start in index_of:
            continue
        work: list[tuple[str, Iterator[str]]] = [(start, iter(sorted(graph[start])))]
        index_of[start] = low_link[start] = counter
        counter += 1
        stack.append(start)
        on_stack.add(start)

        while work:
            node, children = work[-1]
            advanced = False
            for child in children:
                if child not in index_of:
                    index_of[child] = low_link[child] = counter
                    counter += 1
                    stack.append(child)
                    on_stack.add(child)
                    work.append((child, iter(sorted(graph.get(child, set())))))
                    advanced = True
                    break
                if child in on_stack:
                    low_link[node] = min(low_link[node], index_of[child])
            if advanced:
                continue

            work.pop()
            if work:
                parent = work[-1][0]
                low_link[parent] = min(low_link[parent], low_link[node])
            if low_link[node] == index_of[node]:
                component: set[str] = set()
                while True:
                    member = stack.pop()
                    on_stack.discard(member)
                    component.add(member)
                    if member == node:
                        break
                components.append(component)

    return components
