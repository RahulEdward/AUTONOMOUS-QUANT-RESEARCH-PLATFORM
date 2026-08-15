"""Dynamic import helpers.

Configuration names implementations as strings - ``"aqrp.infrastructure.
filesystem.json_store:JsonDocumentStore"`` - so that a deployment can swap an
adapter without a code change. Resolving those strings needs to happen in
exactly one place, with errors that say what was being loaded and why it
failed, because "ModuleNotFoundError: no module named x" in the middle of
start-up is not a diagnosis.

The platform also enumerates its own subpackages: the architecture checker
walks them, and the plugin loader discovers extension modules.
"""

from __future__ import annotations

import importlib
import importlib.util
import pkgutil
from typing import TYPE_CHECKING, Any

from aqrp.core.errors import ConfigurationError

if TYPE_CHECKING:
    from types import ModuleType

__all__ = ["import_module", "import_object", "iter_submodules", "module_exists"]


def import_module(name: str) -> ModuleType:
    """Import a module by name.

    Args:
        name: Fully qualified module name.

    Returns:
        The imported module.

    Raises:
        ConfigurationError: If the module cannot be imported. The underlying
            exception is attached as the cause so the original traceback -
            which may point at a syntax error deep inside the target - is not
            lost.
    """
    try:
        return importlib.import_module(name)
    except ImportError as exc:
        message = "cannot import module"
        raise ConfigurationError(
            message,
            context={"module": name, "reason": str(exc)},
            cause=exc,
        ) from exc


def import_object(reference: str) -> Any:
    """Resolve a ``module:attribute`` or ``module.attribute`` reference.

    Both spellings are accepted because both appear in the wild; the colon form
    is preferred in platform configuration since it is unambiguous when the
    attribute name happens to match a submodule name.

    Args:
        reference: The reference to resolve, for example
            ``aqrp.core.clock:SystemClock``.

    Returns:
        The referenced object.

    Raises:
        ConfigurationError: If the reference is malformed, the module cannot be
            imported, or the attribute does not exist.
    """
    if ":" in reference:
        module_name, _, attribute = reference.partition(":")
    elif "." in reference:
        module_name, _, attribute = reference.rpartition(".")
    else:
        message = "object reference must name a module and an attribute"
        raise ConfigurationError(
            message,
            context={"reference": reference, "expected": "package.module:Attribute"},
        )

    if not module_name or not attribute:
        message = "object reference must name a module and an attribute"
        raise ConfigurationError(message, context={"reference": reference})

    module = import_module(module_name)
    try:
        return getattr(module, attribute)
    except AttributeError as exc:
        message = "module has no such attribute"
        raise ConfigurationError(
            message,
            context={"module": module_name, "attribute": attribute},
            cause=exc,
        ) from exc


def module_exists(name: str) -> bool:
    """Return whether a module can be imported without importing it.

    Args:
        name: Fully qualified module name.

    Returns:
        ``True`` when a spec for the module can be found. Import errors raised
        by a *findable but broken* module are treated as "does not exist" here;
        callers that need the distinction should call :func:`import_module` and
        handle the error.
    """
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def iter_submodules(package: str | ModuleType, *, recursive: bool = True) -> list[str]:
    """List the submodules of a package.

    Args:
        package: The package, or its fully qualified name.
        recursive: Descend into subpackages.

    Returns:
        Fully qualified module names in sorted order. Sorting makes downstream
        output - the architecture report, generated documentation - independent
        of filesystem ordering.

    Raises:
        ConfigurationError: If the package cannot be imported or is not a
            package.
    """
    module = import_module(package) if isinstance(package, str) else package
    search_paths = getattr(module, "__path__", None)
    if search_paths is None:
        message = "not a package"
        raise ConfigurationError(message, context={"module": module.__name__})

    walker = pkgutil.walk_packages if recursive else pkgutil.iter_modules
    return sorted(info.name for info in walker(list(search_paths), prefix=f"{module.__name__}."))
