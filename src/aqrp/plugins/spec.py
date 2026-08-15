"""The plugin contract.

A plugin extends the platform without modifying it: a proprietary indicator
library, an in-house data vendor adapter, a firm-specific report template. The
contract is deliberately small, because every method a plugin must implement is
a method that constrains what a plugin can be.

A plugin provides:

* **identity** - a name, a version and a declaration of which platform API
  version it was written against;
* **setup** - one call, receiving the container and the configuration, in which
  it registers whatever it contributes.

That is all. In particular a plugin does not get a start-up hook, an event loop
or a chance to patch anything. If it needs to run for the lifetime of the
process it registers a component with the lifecycle manager, which puts it
under the same ordered start-up and shutdown as first-party code.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

if TYPE_CHECKING:
    from aqrp.config.models import PlatformConfig
    from aqrp.core.container import Container

__all__ = ["API_VERSION", "Plugin", "PluginContext", "PluginMetadata"]

#: The plugin API version. Incremented when the contract changes in a way that
#: existing plugins cannot survive. A plugin declares the version it targets,
#: and the loader refuses one built against a different major version rather
#: than letting it fail obscurely halfway through setup.
API_VERSION = "1.0"


@dataclass(frozen=True, slots=True)
class PluginMetadata:
    """Identity and compatibility declaration of a plugin.

    Attributes:
        name: Unique plugin name; also the key used to deny or pin it.
        version: The plugin's own version.
        api_version: Platform plugin API version it was written against.
        description: One line shown by ``aqrp plugins list``.
        author: Responsible party, recorded in the run manifest so a result can
            be traced back to every piece of code that shaped it.
        requires: Names of other plugins that must load first.
    """

    name: str
    version: str
    api_version: str = API_VERSION
    description: str = ""
    author: str = ""
    requires: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        """Return the mapping recorded in run manifests and CLI output.

        Returns:
            A JSON-ready mapping of the plugin's identity.
        """
        return {
            "name": self.name,
            "version": self.version,
            "api_version": self.api_version,
            "description": self.description,
            "author": self.author,
            "requires": list(self.requires),
        }


@dataclass(frozen=True, slots=True)
class PluginContext:
    """Everything a plugin is given at setup time.

    Passing a context object rather than a long argument list means the
    contract can gain a capability in a later API version without breaking
    every existing plugin's signature.

    Attributes:
        container: The dependency-injection container, for registering services
            and resolving the ones the platform already provides.
        config: The validated platform configuration.
        settings: This plugin's own configuration subtree, if it declared one.
    """

    container: Container
    config: PlatformConfig
    settings: dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class Plugin(Protocol):
    """What a plugin must provide.

    Example:
        >>> class ExamplePlugin:
        ...     metadata = PluginMetadata(name="example", version="1.0.0")
        ...
        ...     def setup(self, context: PluginContext) -> None:
        ...         return None
        >>> isinstance(ExamplePlugin(), Plugin)
        True
    """

    @property
    def metadata(self) -> PluginMetadata:
        """Return the plugin's identity and compatibility declaration."""
        ...

    def setup(self, context: PluginContext) -> None:
        """Register everything this plugin contributes.

        Called exactly once, during start-up, before the container is sealed.

        Args:
            context: The container, configuration and plugin settings.

        Raises:
            PluginError: If the plugin cannot operate in this environment. A
                plugin must fail here rather than degrade silently: a run whose
                plugin set is not what the manifest records is not reproducible.
        """
        ...
