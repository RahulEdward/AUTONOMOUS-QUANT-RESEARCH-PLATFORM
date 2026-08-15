"""Plugin discovery and loading.

Plugins arrive from two places:

* **entry points** - any installed distribution advertising the
  ``aqrp.plugins`` group. This is how a separately released, separately
  versioned extension is installed with ``pip`` and picked up with no
  configuration at all;
* **explicit modules** - names listed in ``plugins.modules``. This is how an
  in-repo plugin is loaded, and how load order is pinned when it matters.

Loading is ordered, validated and recorded:

1. discovery produces candidates, with denied names removed;
2. each candidate's declared API version is checked against the platform's;
3. dependencies between plugins are resolved into a load order, and a cycle is
   an error rather than an arbitrary choice;
4. ``setup`` is called on each in that order;
5. the loaded set is recorded, so a run manifest states exactly which code was
   present.

``plugins.fail_fast`` decides what happens when one fails. It defaults to true,
because a run whose plugin set silently differs from the recorded one is not
the run it claims to be.
"""

from __future__ import annotations

from importlib.metadata import entry_points
from typing import TYPE_CHECKING

from aqrp.core.errors import PluginError
from aqrp.observability.logging.adapters import get_logger
from aqrp.plugins.spec import API_VERSION, Plugin, PluginContext, PluginMetadata
from aqrp.utils.imports import import_module

if TYPE_CHECKING:
    from collections.abc import Sequence

    from aqrp.config.models import PlatformConfig, PluginConfig
    from aqrp.core.container import Container
    from aqrp.plugins.registry import PluginRegistry

__all__ = ["PluginLoader", "discover_entry_point_plugins", "load_module_plugin"]

_LOGGER = get_logger("aqrp.plugins")

#: Attribute a plugin module must expose: either a Plugin instance or a
#: zero-argument callable returning one. Two forms are accepted because a
#: module-level instance is simplest, while a factory allows the plugin to
#: defer its own imports until it is actually selected.
_PLUGIN_ATTRIBUTE = "PLUGIN"


def _coerce_plugin(candidate: object, origin: str) -> Plugin:
    """Turn a discovered object into a plugin instance.

    Args:
        candidate: The object found at the discovery point.
        origin: Where it came from, for error context.

    Returns:
        The plugin instance.

    Raises:
        PluginError: If the object is neither a plugin nor a factory producing
            one.
    """
    if isinstance(candidate, type):
        # A class was advertised: it is the plugin's factory, not the plugin.
        # This case must be tested before the Protocol check, because a class
        # object also carries the attributes the Protocol looks for.
        resolved: object = candidate()
    elif isinstance(candidate, Plugin):
        resolved = candidate
    elif callable(candidate):
        resolved = candidate()
    else:
        resolved = candidate

    if not isinstance(resolved, Plugin):
        message = "object does not satisfy the plugin contract"
        raise PluginError(
            message,
            context={
                "origin": origin,
                "type": type(resolved).__name__,
                "required": ["metadata", "setup"],
            },
        )
    return resolved


def load_module_plugin(module_name: str) -> Plugin:
    """Load a plugin from an explicitly named module.

    Args:
        module_name: Fully qualified module name. The module must expose a
            ``PLUGIN`` attribute holding a plugin instance or a factory.

    Returns:
        The plugin.

    Raises:
        PluginError: If the module cannot be imported or does not expose a
            valid plugin.
    """
    try:
        module = import_module(module_name)
    except Exception as exc:
        message = "plugin module could not be imported"
        raise PluginError(
            message, context={"module": module_name, "reason": str(exc)}, cause=exc
        ) from exc

    candidate = getattr(module, _PLUGIN_ATTRIBUTE, None)
    if candidate is None:
        message = f"plugin module does not define {_PLUGIN_ATTRIBUTE}"
        raise PluginError(message, context={"module": module_name})
    return _coerce_plugin(candidate, origin=module_name)


def discover_entry_point_plugins(group: str = "aqrp.plugins") -> list[Plugin]:
    """Discover plugins advertised by installed distributions.

    Args:
        group: Entry-point group to query.

    Returns:
        The discovered plugins, ordered by entry-point name so that discovery
        is deterministic regardless of installation order.

    Raises:
        PluginError: If an advertised entry point cannot be loaded.
    """
    discovered: list[Plugin] = []
    for entry in sorted(entry_points(group=group), key=lambda item: item.name):
        try:
            candidate = entry.load()
        except Exception as exc:
            message = "advertised plugin failed to load"
            raise PluginError(
                message,
                context={"entry_point": entry.name, "value": entry.value, "reason": str(exc)},
                cause=exc,
            ) from exc
        discovered.append(_coerce_plugin(candidate, origin=f"entry-point:{entry.name}"))
    return discovered


class PluginLoader:
    """Discovers, orders and initialises plugins."""

    def __init__(self, config: PluginConfig, registry: PluginRegistry) -> None:
        """Initialise the loader.

        Args:
            config: The validated plugin section.
            registry: Registry recording what was loaded.
        """
        self._config = config
        self._registry = registry

    def load_all(
        self,
        container: Container,
        platform_config: PlatformConfig,
    ) -> tuple[PluginMetadata, ...]:
        """Discover and initialise every enabled plugin.

        Args:
            container: The container plugins register into.
            platform_config: The validated platform configuration, passed
                through to each plugin's context.

        Returns:
            Metadata for every plugin that was set up, in load order. Recorded
            in the run manifest.

        Raises:
            PluginError: If a plugin fails and ``fail_fast`` is enabled, or if
                the declared dependencies contain a cycle.
        """
        if not self._config.enabled:
            _LOGGER.debug("plugin system disabled by configuration")
            return ()

        candidates = self._discover()
        ordered = self._order(candidates)
        loaded: list[PluginMetadata] = []

        for plugin in ordered:
            metadata = plugin.metadata
            try:
                self._check_api_version(metadata)
                context = PluginContext(container=container, config=platform_config, settings={})
                plugin.setup(context)
            except Exception as exc:
                if self._config.fail_fast:
                    message = "plugin setup failed"
                    raise PluginError(
                        message,
                        context={"plugin": metadata.name, "reason": str(exc)},
                        cause=exc,
                    ) from exc
                _LOGGER.warning(
                    "plugin setup failed; continuing because fail_fast is disabled",
                    extra={"plugin": metadata.name, "reason": str(exc)},
                )
                continue

            self._registry.record(plugin)
            loaded.append(metadata)
            _LOGGER.info(
                "plugin loaded",
                extra={"plugin": metadata.name, "version": metadata.version},
            )

        return tuple(loaded)

    def _discover(self) -> list[Plugin]:
        """Collect candidate plugins from every enabled source.

        Returns:
            The candidates, with denied names removed and duplicates dropped
            (an explicitly listed module wins over the same plugin discovered
            through an entry point).
        """
        candidates: list[Plugin] = []
        seen: set[str] = set()

        for module_name in self._config.modules:
            plugin = load_module_plugin(module_name)
            if plugin.metadata.name not in seen:
                seen.add(plugin.metadata.name)
                candidates.append(plugin)

        if self._config.load_entry_points:
            for plugin in discover_entry_point_plugins():
                if plugin.metadata.name not in seen:
                    seen.add(plugin.metadata.name)
                    candidates.append(plugin)

        denied = set(self._config.denied)
        return [plugin for plugin in candidates if plugin.metadata.name not in denied]

    def _check_api_version(self, metadata: PluginMetadata) -> None:
        """Verify a plugin targets a compatible API version.

        Args:
            metadata: The plugin's declaration.

        Raises:
            PluginError: If the major version differs from the platform's. A
                minor difference is accepted, since the contract only ever
                gains optional capability within a major version.
        """
        declared_major = metadata.api_version.split(".", maxsplit=1)[0]
        platform_major = API_VERSION.split(".", maxsplit=1)[0]
        if declared_major != platform_major:
            message = "plugin targets an incompatible API version"
            raise PluginError(
                message,
                context={
                    "plugin": metadata.name,
                    "plugin_api": metadata.api_version,
                    "platform_api": API_VERSION,
                },
            )

    @staticmethod
    def _order(plugins: Sequence[Plugin]) -> list[Plugin]:
        """Order plugins so that dependencies load first.

        Args:
            plugins: The discovered candidates.

        Returns:
            The plugins in dependency order. Independent plugins keep their
            discovery order, which is already deterministic.

        Raises:
            PluginError: If a declared dependency is missing, or if the
                dependencies form a cycle.
        """
        by_name = {plugin.metadata.name: plugin for plugin in plugins}
        ordered: list[Plugin] = []
        state: dict[str, str] = {}

        def visit(name: str, path: tuple[str, ...]) -> None:
            marker = state.get(name)
            if marker == "done":
                return
            if marker == "visiting":
                message = "circular plugin dependency"
                raise PluginError(message, context={"cycle": [*path, name]})

            plugin = by_name.get(name)
            if plugin is None:
                message = "plugin dependency is not available"
                raise PluginError(
                    message,
                    context={"required_by": path[-1] if path else "", "missing": name},
                )

            state[name] = "visiting"
            for requirement in plugin.metadata.requires:
                visit(requirement, (*path, name))
            state[name] = "done"
            ordered.append(plugin)

        for plugin in plugins:
            visit(plugin.metadata.name, ())
        return ordered
