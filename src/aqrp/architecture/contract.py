"""Parsing of the architecture contract.

``architecture.yaml`` is the declaration; this module is its reader. Keeping the
declaration in data rather than in code means the architecture can be reviewed
by someone who does not read Python, diffed in a pull request, and rendered into
documentation - while still being executable, because
:mod:`aqrp.architecture.checker` enforces it.

The contract itself is validated on load: a layer may only permit imports from
layers below it, every package must be owned by exactly one layer and by
exactly one roadmap module, and module dependencies must be acyclic. A contract
that is internally inconsistent would silently permit whatever it failed to
forbid.

Layers are permissive and boundaries are prohibitive. A layer states what a
package *may* import; a :class:`Boundary` states what a package must *not*
import even when its layer permits it. Both are needed, because a layer that
declares ``allow_intra_layer`` cannot express a rule that separates two of its
own members - which is exactly the rule the backtest engine needs
(``docs/adr/0017-the-backtest-engine-evaluates-and-does-not-search.md``).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from aqrp.core.errors import ArchitectureError
from aqrp.utils.paths import find_project_root
from aqrp.utils.serialization import read_yaml

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["ArchitectureContract", "Boundary", "Layer", "ModuleSpec", "load_contract"]

#: Filename of the contract, at the project root.
CONTRACT_FILENAME = "architecture.yaml"


@dataclass(frozen=True, slots=True)
class Layer:
    """One horizontal layer of the platform.

    Attributes:
        index: Position in the stack; 0 is the dependency-free kernel.
        name: Layer name, used in ``may_import`` declarations.
        summary: Why the layer exists.
        packages: Top-level packages under ``src/aqrp`` that belong to it.
        may_import: Names of layers this one may import from.
        allow_intra_layer: Whether packages in this layer may import each other.
    """

    index: int
    name: str
    summary: str
    packages: tuple[str, ...]
    may_import: tuple[str, ...]
    allow_intra_layer: bool


@dataclass(frozen=True, slots=True)
class ModuleSpec:
    """One roadmap module.

    Attributes:
        number: Module number, matching ``docs/ROADMAP.md``.
        name: Module name.
        status: ``complete``, ``in_progress`` or ``planned``.
        complexity: Relative size, ``S``/``M``/``L``/``XL``.
        packages: Packages this module owns.
        depends_on: Numbers of modules that must be complete first.
    """

    number: int
    name: str
    status: str
    complexity: str
    packages: tuple[str, ...]
    depends_on: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class Boundary:
    """A prohibition that overrides what a layer would otherwise permit.

    The layer table is permissive: it enumerates what a package *may* import.
    That is the wrong instrument for separating two members of the same layer,
    because a layer declaring ``allow_intra_layer`` permits every pairing inside
    it. A boundary is the prohibitive counterpart, and it is checked even when
    the layering rules are satisfied.

    Attributes:
        name: Stable identifier, used in violation messages.
        module: The roadmap module the boundary protects.
        packages: The packages the prohibition applies to.
        must_not_import: Packages those may never import.
        forbid_later_modules: Whether to additionally forbid every package owned
            by a module numbered after ``module``. This is what keeps the rule
            true for research modules that do not exist yet.
        reason: Why the boundary exists, in prose, for the violation message.
        adr: Path to the decision record, relative to the project root.
    """

    name: str
    module: int
    packages: tuple[str, ...]
    must_not_import: tuple[str, ...]
    forbid_later_modules: bool
    reason: str
    adr: str


@dataclass(frozen=True, slots=True)
class ArchitectureContract:
    """The parsed, self-consistent architecture contract.

    Attributes:
        root: Project root the contract was loaded from.
        package_root: Directory holding the platform's packages.
        import_root: Top-level import name of the platform.
        layers: Layers ordered by index.
        modules: Roadmap modules ordered by number.
        options: Checker options from the contract file.
        boundaries: Prohibitions that override what a layer permits.
    """

    root: Path
    package_root: Path
    import_root: str
    layers: tuple[Layer, ...]
    modules: tuple[ModuleSpec, ...]
    options: Mapping[str, Any] = field(default_factory=dict)
    boundaries: tuple[Boundary, ...] = ()

    def layer_of(self, package: str) -> Layer | None:
        """Return the layer owning a package.

        Args:
            package: Top-level package name, for example ``config``.

        Returns:
            The owning layer, or ``None`` when the package is not declared.
        """
        for layer in self.layers:
            if package in layer.packages:
                return layer
        return None

    def declared_packages(self) -> frozenset[str]:
        """Return every package named by the contract.

        Returns:
            The declared package names.
        """
        return frozenset(package for layer in self.layers for package in layer.packages)

    def permitted_packages(self, package: str) -> frozenset[str]:
        """Return the packages ``package`` is allowed to import.

        Args:
            package: The importing package.

        Returns:
            Every package reachable under the contract, including the package
            itself and - when the layer permits it - its siblings.

        Raises:
            ArchitectureError: If the package is not declared.
        """
        layer = self.layer_of(package)
        if layer is None:
            message = "package is not declared in the architecture contract"
            raise ArchitectureError(message, context={"package": package})

        permitted: set[str] = {package}
        if layer.allow_intra_layer:
            permitted |= set(layer.packages)
        allowed_layers = {other.name for other in self.layers if other.name in layer.may_import}
        for other in self.layers:
            if other.name in allowed_layers:
                permitted |= set(other.packages)
        return frozenset(permitted)

    def owning_module(self, package: str) -> ModuleSpec | None:
        """Return the roadmap module that owns a package.

        Args:
            package: Top-level package name.

        Returns:
            The owning module, or ``None`` when unowned.
        """
        for module in self.modules:
            if package in module.packages:
                return module
        return None

    def boundaries_for(self, package: str) -> tuple[Boundary, ...]:
        """Return the boundaries that constrain a package.

        Args:
            package: Top-level package name.

        Returns:
            Every boundary naming the package, in declaration order.
        """
        return tuple(boundary for boundary in self.boundaries if package in boundary.packages)

    def forbidden_packages(self, package: str) -> frozenset[str]:
        """Return the packages a boundary forbids ``package`` from importing.

        This is the complement of :meth:`permitted_packages`: that method
        answers what the layer table allows, this one answers what a boundary
        removes from it regardless. A package named by neither is unconstrained
        beyond its layer.

        Args:
            package: The importing package.

        Returns:
            Every package the importing package may not import, expanded from
            both ``must_not_import`` and ``forbid_later_modules``.
        """
        forbidden: set[str] = set()
        for boundary in self.boundaries_for(package):
            forbidden |= set(boundary.must_not_import)
            if boundary.forbid_later_modules:
                forbidden |= {
                    owned
                    for module in self.modules
                    if module.number > boundary.module
                    for owned in module.packages
                }
        return frozenset(forbidden - {package})


def load_contract(root: Path | str | None = None) -> ArchitectureContract:
    """Load and validate ``architecture.yaml``.

    Args:
        root: Project root; defaults to auto-detection.

    Returns:
        The parsed contract.

    Raises:
        ArchitectureError: If the file is missing, malformed, or internally
            inconsistent.
    """
    project_root = Path(root).resolve() if root is not None else find_project_root()
    path = project_root / CONTRACT_FILENAME
    if not path.is_file():
        message = "architecture contract not found"
        raise ArchitectureError(message, context={"path": str(path)})

    document = read_yaml(path)
    if not isinstance(document, dict):
        message = "architecture contract must contain a mapping"
        raise ArchitectureError(message, context={"path": str(path)})

    project = document.get("project", {})
    layers = tuple(_parse_layer(entry) for entry in document.get("layers", []))
    modules = tuple(_parse_module(entry) for entry in document.get("modules", []))
    boundaries = tuple(_parse_boundary(entry) for entry in document.get("boundaries", []))

    contract = ArchitectureContract(
        root=project_root,
        package_root=project_root / str(project.get("package_root", "src/aqrp")),
        import_root=str(project.get("import_root", "aqrp")),
        layers=tuple(sorted(layers, key=lambda item: item.index)),
        modules=tuple(sorted(modules, key=lambda item: item.number)),
        options=dict(document.get("options", {})),
        boundaries=boundaries,
    )
    _validate_contract(contract)
    return contract


def _parse_layer(entry: Mapping[str, Any]) -> Layer:
    """Build a :class:`Layer` from its mapping.

    Args:
        entry: The layer mapping from the contract file.

    Returns:
        The parsed layer.

    Raises:
        ArchitectureError: If a required key is missing.
    """
    try:
        return Layer(
            index=int(entry["index"]),
            name=str(entry["name"]),
            summary=str(entry.get("summary", "")).strip(),
            packages=tuple(str(item) for item in entry.get("packages", ())),
            may_import=tuple(str(item) for item in entry.get("may_import", ())),
            allow_intra_layer=bool(entry.get("allow_intra_layer", False)),
        )
    except KeyError as exc:
        message = "layer entry is missing a required key"
        raise ArchitectureError(message, context={"key": str(exc), "entry": dict(entry)}) from exc


def _parse_module(entry: Mapping[str, Any]) -> ModuleSpec:
    """Build a :class:`ModuleSpec` from its mapping.

    Args:
        entry: The module mapping from the contract file.

    Returns:
        The parsed module.

    Raises:
        ArchitectureError: If a required key is missing.
    """
    try:
        return ModuleSpec(
            number=int(entry["number"]),
            name=str(entry["name"]),
            status=str(entry["status"]),
            complexity=str(entry.get("complexity", "M")),
            packages=tuple(str(item) for item in entry.get("packages", ())),
            depends_on=tuple(int(item) for item in entry.get("depends_on", ())),
        )
    except KeyError as exc:
        message = "module entry is missing a required key"
        raise ArchitectureError(message, context={"key": str(exc), "entry": dict(entry)}) from exc


def _parse_boundary(entry: Mapping[str, Any]) -> Boundary:
    """Build a :class:`Boundary` from its mapping.

    Args:
        entry: The boundary mapping from the contract file.

    Returns:
        The parsed boundary.

    Raises:
        ArchitectureError: If a required key is missing.
    """
    try:
        return Boundary(
            name=str(entry["name"]),
            module=int(entry["module"]),
            packages=tuple(str(item) for item in entry["packages"]),
            must_not_import=tuple(str(item) for item in entry.get("must_not_import", ())),
            forbid_later_modules=bool(entry.get("forbid_later_modules", False)),
            reason=str(entry.get("reason", "")).strip(),
            adr=str(entry.get("adr", "")),
        )
    except KeyError as exc:
        message = "boundary entry is missing a required key"
        raise ArchitectureError(message, context={"key": str(exc), "entry": dict(entry)}) from exc


def _validate_contract(contract: ArchitectureContract) -> None:
    """Verify that the contract is internally consistent.

    Args:
        contract: The parsed contract.

    Raises:
        ArchitectureError: On any inconsistency, with every problem reported at
            once rather than one per run.
    """
    problems: list[str] = []
    by_name = {layer.name: layer for layer in contract.layers}

    seen_packages: dict[str, str] = {}
    for layer in contract.layers:
        for package in layer.packages:
            if package in seen_packages:
                problems.append(
                    f"package '{package}' is claimed by layers "
                    f"'{seen_packages[package]}' and '{layer.name}'"
                )
            seen_packages[package] = layer.name

        for permitted in layer.may_import:
            target = by_name.get(permitted)
            if target is None:
                problems.append(f"layer '{layer.name}' may_import unknown layer '{permitted}'")
            elif target.index >= layer.index:
                problems.append(
                    f"layer '{layer.name}' (index {layer.index}) may_import "
                    f"'{permitted}' (index {target.index}); dependencies must point downward"
                )

    _validate_modules(contract, seen_packages, problems)
    _validate_boundaries(contract, seen_packages, problems)

    if problems:
        message = "architecture contract is internally inconsistent"
        raise ArchitectureError(message, context={"problems": problems})


def _validate_modules(
    contract: ArchitectureContract,
    package_layers: Mapping[str, str],
    problems: list[str],
) -> None:
    """Check module ownership and dependency ordering.

    Args:
        contract: The parsed contract.
        package_layers: Mapping of package to owning layer name.
        problems: Accumulator for problem descriptions.
    """
    numbers = {module.number for module in contract.modules}
    owned: dict[str, int] = {}

    for module in contract.modules:
        for package in module.packages:
            if package not in package_layers:
                problems.append(
                    f"module {module.number} owns package '{package}', which no layer declares"
                )
            if package in owned:
                problems.append(
                    f"package '{package}' is owned by both module {owned[package]} "
                    f"and module {module.number}"
                )
            owned[package] = module.number

        for dependency in module.depends_on:
            if dependency not in numbers:
                problems.append(f"module {module.number} depends on unknown module {dependency}")
            elif dependency >= module.number:
                problems.append(
                    f"module {module.number} depends on module {dependency}; "
                    "roadmap dependencies must point at earlier modules"
                )

    problems.extend(
        f"package '{package}' is not owned by any roadmap module"
        for package in package_layers
        if package not in owned
    )


def _validate_boundaries(
    contract: ArchitectureContract,
    package_layers: Mapping[str, str],
    problems: list[str],
) -> None:
    """Check that every declared boundary is well formed.

    A boundary is a prohibition, and a prohibition naming a package that does
    not exist forbids nothing while appearing to forbid something - the worst
    possible failure mode for a rule whose entire purpose is to be relied on.

    Args:
        contract: The parsed contract.
        package_layers: Mapping of package to owning layer name.
        problems: Accumulator for problem descriptions.
    """
    numbers = {module.number for module in contract.modules}
    seen: set[str] = set()

    for boundary in contract.boundaries:
        if boundary.name in seen:
            problems.append(f"boundary '{boundary.name}' is declared twice")
        seen.add(boundary.name)

        if boundary.module not in numbers:
            problems.append(f"boundary '{boundary.name}' protects unknown module {boundary.module}")
        if not boundary.packages:
            problems.append(f"boundary '{boundary.name}' names no packages")
        if not boundary.reason:
            problems.append(
                f"boundary '{boundary.name}' states no reason; a prohibition "
                "nobody can read is a prohibition somebody will delete"
            )

        _validate_boundary_packages(contract, boundary, package_layers, problems)

        # A boundary is an architectural decision, so it carries one. Requiring
        # the record to exist is what stops the rule from outliving its reason.
        if not boundary.adr:
            problems.append(f"boundary '{boundary.name}' cites no decision record")
        elif not (contract.root / boundary.adr).is_file():
            problems.append(
                f"boundary '{boundary.name}' cites '{boundary.adr}', which does not exist"
            )


def _validate_boundary_packages(
    contract: ArchitectureContract,
    boundary: Boundary,
    package_layers: Mapping[str, str],
    problems: list[str],
) -> None:
    """Check the packages one boundary names on either side of the prohibition.

    Args:
        contract: The parsed contract.
        boundary: The boundary being validated.
        package_layers: Mapping of package to owning layer name.
        problems: Accumulator for problem descriptions.
    """
    for package in boundary.packages:
        if package not in package_layers:
            problems.append(
                f"boundary '{boundary.name}' constrains package '{package}', "
                "which no layer declares"
            )
            continue
        owner = contract.owning_module(package)
        if owner is not None and owner.number != boundary.module:
            problems.append(
                f"boundary '{boundary.name}' protects module {boundary.module} but "
                f"constrains package '{package}', which module {owner.number} owns"
            )

    problems.extend(
        f"boundary '{boundary.name}' forbids importing '{package}', which no layer declares"
        for package in boundary.must_not_import
        if package not in package_layers
    )
    problems.extend(
        f"boundary '{boundary.name}' both constrains and forbids package '{package}'"
        for package in boundary.must_not_import
        if package in boundary.packages
    )
