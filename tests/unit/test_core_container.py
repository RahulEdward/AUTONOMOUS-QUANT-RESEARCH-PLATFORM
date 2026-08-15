"""Tests for the dependency-injection container and the lifecycle manager."""

from __future__ import annotations

import pytest

from aqrp.core.container import Container, Lifetime
from aqrp.core.errors import ContainerError, DependencyResolutionError, LifecycleError
from aqrp.core.lifecycle import ComponentState, HealthReport, HealthStatus, LifecycleManager

pytestmark = pytest.mark.unit


class Repository:
    """Stand-in service with no dependencies."""


class Service:
    """Stand-in service depending on :class:`Repository`."""

    def __init__(self, repository: Repository) -> None:
        self.repository = repository


class TestRegistration:
    def test_instance_binding_returns_the_same_object(self, container: Container):
        repository = Repository()
        container.register_instance(Repository, repository)
        assert container.resolve(Repository) is repository

    def test_factory_receives_the_resolving_container(self, container: Container):
        container.register_instance(Repository, Repository())
        container.register_factory(Service, lambda c: Service(c.resolve(Repository)))

        assert container.resolve(Service).repository is container.resolve(Repository)

    def test_duplicate_registration_is_refused(self, container: Container):
        container.register_instance(Repository, Repository())
        with pytest.raises(ContainerError):
            container.register_instance(Repository, Repository())

    def test_override_is_the_explicit_way_to_replace(self, container: Container):
        first, second = Repository(), Repository()
        container.register_instance(Repository, first)
        container.override(Repository, lambda _: second)

        assert container.resolve(Repository) is second

    def test_sealing_blocks_further_registration(self, container: Container):
        container.seal()
        with pytest.raises(ContainerError):
            container.register_instance(Repository, Repository())

    def test_string_keys_allow_several_instances_of_one_type(self, container: Container):
        container.register_instance("primary", Repository())
        container.register_instance("secondary", Repository())

        assert container.resolve("primary") is not container.resolve("secondary")


class TestLifetimes:
    def test_singleton_is_built_once(self, container: Container):
        builds: list[int] = []

        def factory(_: Container) -> Repository:
            builds.append(1)
            return Repository()

        container.register_factory(Repository, factory)
        container.resolve(Repository)
        container.resolve(Repository)

        assert len(builds) == 1

    def test_transient_is_built_every_time(self, container: Container):
        container.register_factory(Repository, lambda _: Repository(), lifetime=Lifetime.TRANSIENT)
        assert container.resolve(Repository) is not container.resolve(Repository)

    def test_scoped_differs_per_scope_but_is_stable_within_one(self, container: Container):
        container.register_factory(Repository, lambda _: Repository(), lifetime=Lifetime.SCOPED)

        first = container.create_scope("run-1")
        second = container.create_scope("run-2")

        assert first.resolve(Repository) is first.resolve(Repository)
        assert first.resolve(Repository) is not second.resolve(Repository)

    def test_singletons_are_shared_with_child_scopes(self, container: Container):
        container.register_factory(Repository, lambda _: Repository())
        scope = container.create_scope("run-1")

        assert scope.resolve(Repository) is container.resolve(Repository)


class TestResolutionFailures:
    def test_unbound_key_names_what_is_available(self, container: Container):
        container.register_instance(Repository, Repository())
        with pytest.raises(DependencyResolutionError) as caught:
            container.resolve(Service)

        assert "Repository" in " ".join(caught.value.context["available"])

    def test_cycle_is_reported_with_its_path(self, container: Container):
        container.register_factory(Repository, lambda c: c.resolve(Service))
        container.register_factory(Service, lambda c: c.resolve(Repository))

        with pytest.raises(DependencyResolutionError) as caught:
            container.resolve(Repository)

        assert caught.value.code == "DEPENDENCY_RESOLUTION"
        assert len(caught.value.context["path"]) >= 2

    def test_factory_failure_is_wrapped_with_the_key(self, container: Container):
        def broken(_: Container) -> Repository:
            message = "cannot connect"
            raise RuntimeError(message)

        container.register_factory(Repository, broken)
        with pytest.raises(DependencyResolutionError) as caught:
            container.resolve(Repository)

        assert "cannot connect" in caught.value.context["reason"]

    def test_try_resolve_returns_the_default(self, container: Container):
        assert container.try_resolve(Repository) is None

    def test_has_and_contains_agree(self, container: Container):
        container.register_instance(Repository, Repository())
        assert container.has(Repository)
        assert Repository in container


class Feed:
    """Lifecycle component recording its transitions."""

    def __init__(
        self, name: str, *, fail_on_start: bool = False, fail_on_stop: bool = False
    ) -> None:
        self.name = name
        self.events: list[str] = []
        self._fail_on_start = fail_on_start
        self._fail_on_stop = fail_on_stop

    def start(self) -> None:
        if self._fail_on_start:
            message = f"{self.name} cannot start"
            raise RuntimeError(message)
        self.events.append("start")

    def stop(self) -> None:
        if self._fail_on_stop:
            message = f"{self.name} cannot stop"
            raise RuntimeError(message)
        self.events.append("stop")


class TestLifecycleManager:
    def test_components_start_in_registration_order(self):
        manager = LifecycleManager()
        order: list[str] = []

        class Recorder(Feed):
            def start(self) -> None:
                order.append(self.name)

            def stop(self) -> None:
                order.append(f"-{self.name}")

        manager.register(Recorder("a"))
        manager.register(Recorder("b"))
        manager.start()

        assert order == ["a", "b"]

    def test_components_stop_in_reverse_order(self):
        manager = LifecycleManager()
        order: list[str] = []

        class Recorder(Feed):
            def start(self) -> None:
                pass

            def stop(self) -> None:
                order.append(self.name)

        manager.register(Recorder("a"))
        manager.register(Recorder("b"))
        manager.start()
        manager.stop()

        assert order == ["b", "a"]

    def test_failed_start_rolls_back_what_already_started(self):
        manager = LifecycleManager()
        good = manager.register(Feed("good"))
        manager.register(Feed("bad", fail_on_start=True))

        with pytest.raises(LifecycleError):
            manager.start()

        assert good.events == ["start", "stop"]
        assert manager.state_of("good") is ComponentState.STOPPED
        assert manager.state_of("bad") is ComponentState.FAILED

    def test_every_component_gets_a_chance_to_stop(self):
        manager = LifecycleManager()
        first = manager.register(Feed("first"))
        manager.register(Feed("second", fail_on_stop=True))
        manager.start()

        with pytest.raises(LifecycleError) as caught:
            manager.stop()

        assert "second" in caught.value.context["failures"]
        assert first.events == ["start", "stop"]

    def test_duplicate_component_names_are_refused(self):
        manager = LifecycleManager()
        manager.register(Feed("a"))
        with pytest.raises(LifecycleError):
            manager.register(Feed("a"))

    def test_registration_is_refused_while_running(self):
        manager = LifecycleManager()
        manager.start()
        with pytest.raises(LifecycleError):
            manager.register(Feed("late"))

    def test_start_is_idempotent(self):
        manager = LifecycleManager()
        component = manager.register(Feed("a"))
        manager.start()
        manager.start()
        assert component.events == ["start"]

    def test_health_falls_back_to_lifecycle_state(self):
        manager = LifecycleManager()
        manager.register(Feed("a"))
        manager.start()

        reports = manager.health()

        assert [report.status for report in reports] == [HealthStatus.HEALTHY]

    def test_health_uses_a_components_own_probe(self):
        class Probed(Feed):
            def health(self) -> HealthReport:
                return HealthReport(
                    component=self.name, status=HealthStatus.DEGRADED, detail="fallback in use"
                )

        manager = LifecycleManager()
        manager.register(Probed("a"))
        manager.start()

        assert manager.health()[0].status is HealthStatus.DEGRADED

    def test_unknown_component_state_is_an_error(self):
        with pytest.raises(LifecycleError):
            LifecycleManager().state_of("absent")
