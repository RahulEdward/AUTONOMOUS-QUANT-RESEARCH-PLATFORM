"""Layer 8 - the plugin system.

The platform is extended, not forked. A firm's proprietary indicators, its
in-house data vendor adapter and its house report template are plugins:
separately versioned, separately released, loaded by configuration.

The contract is small on purpose (see :mod:`aqrp.plugins.spec`): identity plus
one ``setup`` call receiving the container and the configuration. A plugin
registers what it contributes and returns. It gets no start-up hook, no event
loop and no opportunity to patch platform internals - anything long-lived is
registered as a lifecycle component and is then governed by the same ordered
start-up and shutdown as first-party code.

Everything the loader does serves one goal: a run manifest that states exactly
which code was present. Discovery is deterministic, versions are checked, load
order is derived from declared dependencies, and by default a plugin failure
stops start-up rather than quietly producing a run that differs from its record.
"""

from __future__ import annotations

from aqrp.plugins.loader import PluginLoader, discover_entry_point_plugins, load_module_plugin
from aqrp.plugins.registry import PluginRegistry
from aqrp.plugins.spec import API_VERSION, Plugin, PluginContext, PluginMetadata

__all__ = [
    "API_VERSION",
    "Plugin",
    "PluginContext",
    "PluginLoader",
    "PluginMetadata",
    "PluginRegistry",
    "discover_entry_point_plugins",
    "load_module_plugin",
]
