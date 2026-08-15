"""Record of loaded plugins.

The registry answers one question, and it is a reproducibility question: *which
extension code was present when this result was produced?* A run manifest that
records the platform version but not the plugin set describes only part of the
program that ran.

It is also the backing store for ``aqrp plugins list``, so an operator can see
what a deployment actually loaded rather than what its configuration suggests
it should have loaded.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from aqrp.core.errors import DuplicateRegistrationError, NotFoundError

if TYPE_CHECKING:
    from collections.abc import Iterator

    from aqrp.plugins.spec import Plugin, PluginMetadata

__all__ = ["PluginRegistry"]


class PluginRegistry:
    """The set of plugins successfully loaded by this instance."""

    def __init__(self) -> None:
        """Create an empty registry."""
        self._plugins: dict[str, Plugin] = {}

    def record(self, plugin: Plugin) -> None:
        """Record a plugin that completed setup.

        Args:
            plugin: The loaded plugin.

        Raises:
            DuplicateRegistrationError: If a plugin with that name is already
                recorded. Two plugins answering to one name would make the
                manifest ambiguous about which code ran.
        """
        name = plugin.metadata.name
        if name in self._plugins:
            message = "duplicate plugin name"
            raise DuplicateRegistrationError(
                message,
                context={"plugin": name, "existing_version": self._plugins[name].metadata.version},
            )
        self._plugins[name] = plugin

    def get(self, name: str) -> Plugin:
        """Return a loaded plugin by name.

        Args:
            name: The plugin name.

        Returns:
            The plugin.

        Raises:
            NotFoundError: If no plugin with that name is loaded.
        """
        try:
            return self._plugins[name]
        except KeyError as exc:
            message = "plugin not loaded"
            raise NotFoundError(
                message, context={"plugin": name, "loaded": self.names()}, cause=exc
            ) from exc

    def names(self) -> list[str]:
        """Return the loaded plugin names.

        Returns:
            Names in sorted order, so CLI output and manifests are stable.
        """
        return sorted(self._plugins)

    def metadata(self) -> list[PluginMetadata]:
        """Return metadata for every loaded plugin.

        Returns:
            Metadata in name order.
        """
        return [self._plugins[name].metadata for name in self.names()]

    def manifest(self) -> list[dict[str, Any]]:
        """Return the block recorded in run manifests.

        Returns:
            One JSON-ready mapping per loaded plugin, in name order.
        """
        return [item.as_dict() for item in self.metadata()]

    def __contains__(self, name: object) -> bool:
        """Return whether a plugin with that name is loaded."""
        return name in self._plugins

    def __iter__(self) -> Iterator[str]:
        """Iterate loaded plugin names in sorted order."""
        return iter(self.names())

    def __len__(self) -> int:
        """Return the number of loaded plugins."""
        return len(self._plugins)

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"PluginRegistry(loaded={self.names()})"
