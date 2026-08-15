"""Module-specific and plugin configuration.

:class:`PlatformConfig` declares the settings the foundation owns. It must not
grow a section every time a module is added - a configuration model that every
module edits becomes a merge conflict and a place where one module's typo breaks
another module's start-up.

Instead, a module or plugin registers its own typed section here:

    registry.register("data", DataConfig)

and the raw ``modules.data`` subtree from configuration is validated against
that model on demand or, preferably, eagerly at start-up by
:meth:`ConfigSectionRegistry.validate_all`. That eagerness is the point: a
misconfigured module should fail while the platform is starting, not two hours
into the sweep that first touches it.
"""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Any, TypeVar

from pydantic import BaseModel, ValidationError as PydanticValidationError

from aqrp.core.errors import ConfigurationError, DuplicateRegistrationError, NotFoundError

if TYPE_CHECKING:
    from collections.abc import Mapping

    from aqrp.config.models import PlatformConfig

__all__ = ["ConfigSectionRegistry", "SectionError"]

_Section = TypeVar("_Section", bound=BaseModel)


class SectionError(ConfigurationError):
    """A module or plugin configuration section failed to validate."""


class ConfigSectionRegistry:
    """Maps section names to the typed models that validate them.

    Thread-safe: plugins register during start-up, and a scheduled deployment
    may build more than one application concurrently.

    Example:
        >>> from pydantic import BaseModel
        >>> class DataConfig(BaseModel):
        ...     provider: str = "csv"
        ...     batch_size: int = 1000
        >>> registry = ConfigSectionRegistry()
        >>> registry.register("data", DataConfig)
        >>> section = registry.validate("data", {"provider": "parquet"})
        >>> section.provider, section.batch_size
        ('parquet', 1000)
    """

    def __init__(self) -> None:
        """Create an empty registry."""
        self._models: dict[str, type[BaseModel]] = {}
        self._owners: dict[str, str] = {}
        self._lock = threading.RLock()

    def register(self, name: str, model: type[BaseModel], *, owner: str = "") -> None:
        """Register a typed section.

        Args:
            name: Section name, matching the key under ``modules`` in
                configuration.
            model: The pydantic model that validates it.
            owner: Which module or plugin registered it, for diagnostics.

        Raises:
            DuplicateRegistrationError: If the name is taken. Two modules
                claiming one section would let whichever registered last decide
                what the other one's settings mean.
            ConfigurationError: If the name is empty.
        """
        key = name.strip().lower()
        if not key:
            message = "configuration section name must not be empty"
            raise ConfigurationError(message, context={"model": model.__name__})
        with self._lock:
            if key in self._models:
                message = "configuration section is already registered"
                raise DuplicateRegistrationError(
                    message,
                    context={
                        "section": key,
                        "existing_model": self._models[key].__name__,
                        "existing_owner": self._owners.get(key, ""),
                        "new_model": model.__name__,
                    },
                )
            self._models[key] = model
            self._owners[key] = owner

    def model_for(self, name: str) -> type[BaseModel]:
        """Return the model registered for a section.

        Args:
            name: Section name.

        Returns:
            The registered model.

        Raises:
            NotFoundError: If no model is registered, listing what is - which
                turns a typo into a one-line fix.
        """
        key = name.strip().lower()
        with self._lock:
            model = self._models.get(key)
        if model is None:
            message = "no configuration section is registered under this name"
            raise NotFoundError(message, context={"section": key, "registered": self.names()})
        return model

    def validate(self, name: str, payload: Mapping[str, Any]) -> BaseModel:
        """Validate a raw section against its registered model.

        Args:
            name: Section name.
            payload: The raw subtree from configuration.

        Returns:
            The validated section.

        Raises:
            NotFoundError: If nothing is registered under that name.
            SectionError: If the payload fails validation. Every offending
                field is reported at once, with its dotted path.
        """
        model = self.model_for(name)
        try:
            return model.model_validate(dict(payload))
        except PydanticValidationError as exc:
            message = "module configuration section failed validation"
            raise SectionError(
                message,
                context={
                    "section": name,
                    "model": model.__name__,
                    "errors": [
                        f"{'.'.join(str(part) for part in error['loc']) or '<root>'}: "
                        f"{error['msg']}"
                        for error in exc.errors()
                    ],
                },
                cause=exc,
            ) from exc

    def validate_all(self, config: PlatformConfig) -> dict[str, BaseModel]:
        """Validate every registered section against a loaded configuration.

        Called at start-up. Validating eagerly is what makes a misconfigured
        module fail while the platform is starting rather than hours later, and
        it is why registration exists at all.

        Args:
            config: The loaded platform configuration.

        Returns:
            The validated sections, keyed by name. A registered section absent
            from configuration is validated against an empty mapping, so its
            defaults apply and its *required* fields still fail loudly.

        Raises:
            SectionError: If any section fails validation, or if configuration
                carries a ``modules`` subtree that nothing has registered - an
                unclaimed section is almost always a misspelling, and ignoring
                it would leave the intended settings silently unapplied.
        """
        with self._lock:
            names = sorted(self._models)

        unclaimed = sorted(set(config.modules) - set(names))
        if unclaimed:
            message = "configuration declares module sections that nothing registered"
            raise SectionError(message, context={"unclaimed": unclaimed, "registered": names})

        return {name: self.validate(name, config.modules.get(name, {})) for name in names}

    def names(self) -> list[str]:
        """Return the registered section names in sorted order."""
        with self._lock:
            return sorted(self._models)

    def owner_of(self, name: str) -> str:
        """Return which module or plugin registered a section.

        Args:
            name: Section name.

        Returns:
            The owner, or an empty string when none was recorded.
        """
        with self._lock:
            return self._owners.get(name.strip().lower(), "")

    def describe(self) -> list[dict[str, str]]:
        """Describe every registered section, for ``aqrp config schema``.

        Returns:
            One mapping per section, in name order.
        """
        with self._lock:
            return [
                {
                    "section": name,
                    "model": self._models[name].__name__,
                    "owner": self._owners.get(name, ""),
                }
                for name in sorted(self._models)
            ]

    def __contains__(self, name: object) -> bool:
        """Return whether a section is registered."""
        if not isinstance(name, str):
            return False
        with self._lock:
            return name.strip().lower() in self._models

    def __len__(self) -> int:
        """Return the number of registered sections."""
        with self._lock:
            return len(self._models)

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging."""
        return f"ConfigSectionRegistry(sections={self.names()})"
