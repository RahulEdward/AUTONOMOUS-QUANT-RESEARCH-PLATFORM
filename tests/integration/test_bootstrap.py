"""Integration tests for the composition root and the storage adapters."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from aqrp.bootstrap.application import create_application
from aqrp.config.models import PlatformConfig
from aqrp.config.profiles import Profile
from aqrp.core.clock import Clock
from aqrp.core.determinism import SeedScope
from aqrp.core.errors import ContainerError, NotFoundError, PluginError, ValidationError
from aqrp.core.events import EventBus
from aqrp.infrastructure.filesystem import FileBlobStore, JsonDocumentStore, Workspace
from aqrp.observability.metrics import MetricsRegistry
from aqrp.plugins.loader import PluginLoader
from aqrp.plugins.registry import PluginRegistry
from aqrp.ports.storage import BlobStore, DocumentStore
from tests.conftest import RecordingPlugin

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.integration


@pytest.fixture
def application(project_root: Path, tmp_path: Path):
    """Build a real application rooted in the repository but writing to tmp_path."""
    app = create_application(
        profile=Profile.TESTING,
        root=project_root,
        overrides={"paths.var_dir": str(tmp_path / "var")},
        setup_logging=False,
    )
    yield app
    app.stop()


class TestApplicationStartup:
    def test_the_platform_starts_and_stops(self, application):
        application.start()
        assert application.lifecycle.running
        application.stop()
        assert not application.lifecycle.running

    def test_the_testing_profile_is_applied(self, application):
        assert application.profile is Profile.TESTING
        assert application.config.database.backend == "memory"

    def test_runtime_directories_are_created(self, application, tmp_path: Path):
        assert (tmp_path / "var" / "logs").is_dir()
        assert (tmp_path / "var" / "experiments").is_dir()

    def test_a_run_identifier_is_minted(self, application):
        assert application.run_id.startswith("run-")

    def test_the_container_is_sealed_after_wiring(self, application):
        with pytest.raises(ContainerError):
            application.container.register_instance("late", object())

    def test_core_services_resolve(self, application):
        container = application.container
        assert isinstance(container.resolve(PlatformConfig), PlatformConfig)
        assert isinstance(container.resolve(SeedScope), SeedScope)
        assert isinstance(container.resolve(MetricsRegistry), MetricsRegistry)
        assert isinstance(container.resolve(EventBus), EventBus)
        assert container.resolve(Clock).now().isoformat().endswith("+00:00")

    def test_storage_resolves_through_its_port_not_its_implementation(self, application):
        # The whole point of the ports layer: callers ask for the contract.
        assert isinstance(application.container.resolve(DocumentStore), JsonDocumentStore)
        assert isinstance(application.container.resolve(BlobStore), FileBlobStore)

    def test_named_bindings_coexist_with_typed_ones(self, application):
        primary = application.container.resolve(DocumentStore)
        reports = application.container.resolve("document_store.reports")
        assert primary.root != reports.root

    def test_the_manifest_captures_everything_needed_to_reproduce(self, application):
        manifest = application.manifest()

        assert manifest["run_id"] == application.run_id
        assert manifest["profile"] == "testing"
        assert manifest["seed"] == application.config.research.seed
        assert manifest["configuration"]["fingerprint"]
        assert manifest["platform"]["version"]
        assert manifest["plugins"] == []

    def test_the_application_works_as_a_context_manager(self, project_root: Path, tmp_path: Path):
        with create_application(
            profile=Profile.TESTING,
            root=project_root,
            overrides={"paths.var_dir": str(tmp_path / "var")},
            setup_logging=False,
        ) as app:
            assert app.lifecycle.running

    def test_seeds_are_reproducible_across_instances(self, project_root: Path, tmp_path: Path):
        def draw() -> float:
            app = create_application(
                profile=Profile.TESTING,
                root=project_root,
                overrides={"paths.var_dir": str(tmp_path / "var")},
                setup_logging=False,
            )
            try:
                return app.seeds.generator("bootstrap").random()
            finally:
                app.stop()

        assert draw() == draw()


class TestWorkspace:
    def test_prepare_creates_every_runtime_directory(self, platform_config: PlatformConfig):
        created = Workspace(platform_config.paths).prepare()
        assert all(path.is_dir() for path in created)

    def test_run_directories_are_created_under_experiments(self, platform_config: PlatformConfig):
        workspace = Workspace(platform_config.paths)
        workspace.prepare()

        run_dir = workspace.run_directory("run-20260803t141530z-9f2c41ab")

        assert run_dir.is_dir()
        assert run_dir.parent == workspace.experiments

    def test_run_identifiers_cannot_escape_the_tree(self, platform_config: PlatformConfig):
        workspace = Workspace(platform_config.paths)
        workspace.prepare()
        with pytest.raises(ValidationError):
            workspace.run_directory("../escaped")

    def test_describe_reports_every_role(self, platform_config: PlatformConfig):
        described = Workspace(platform_config.paths).describe()
        assert set(described) >= {"root", "var", "logs", "experiments", "datasets"}


class TestDocumentStore:
    @pytest.fixture
    def store(self, tmp_path: Path) -> JsonDocumentStore:
        return JsonDocumentStore(tmp_path / "documents")

    def test_round_trip(self, store: JsonDocumentStore):
        store.put("experiments/exp-1/manifest", {"seed": 7})
        assert store.get("experiments/exp-1/manifest") == {"seed": 7}

    def test_put_replaces_rather_than_merges(self, store: JsonDocumentStore):
        store.put("doc", {"a": 1})
        store.put("doc", {"b": 2})
        assert store.get("doc") == {"b": 2}

    def test_missing_documents_raise_with_their_key(self, store: JsonDocumentStore):
        with pytest.raises(NotFoundError) as caught:
            store.get("absent")
        assert caught.value.context["key"] == "absent"

    def test_deleting_a_missing_document_is_not_an_error(self, store: JsonDocumentStore):
        # Clean-up paths run after partial failures and must be idempotent.
        assert store.delete("absent") is False

    def test_listing_is_prefix_filtered_and_sorted(self, store: JsonDocumentStore):
        for key in ("b/2", "a/1", "b/1"):
            store.put(key, {})

        assert list(store.list_keys()) == ["a/1", "b/1", "b/2"]
        assert list(store.list_keys("b/")) == ["b/1", "b/2"]

    @pytest.mark.parametrize("key", ["../escape", "/absolute", "", "a//b"])
    def test_malformed_keys_are_refused(self, store: JsonDocumentStore, key: str):
        with pytest.raises(ValidationError):
            store.put(key, {})

    def test_exists_agrees_with_get(self, store: JsonDocumentStore):
        store.put("doc", {})
        assert store.exists("doc")
        assert not store.exists("other")


class TestBlobStore:
    @pytest.fixture
    def store(self, tmp_path: Path) -> FileBlobStore:
        return FileBlobStore(tmp_path / "blobs")

    def test_round_trip_returns_a_fingerprint(self, store: FileBlobStore):
        digest = store.put_bytes("models/latest", b"payload")
        assert store.get_bytes("models/latest") == b"payload"
        assert digest == store.put_bytes("models/copy", b"payload")

    def test_missing_blobs_raise(self, store: FileBlobStore):
        with pytest.raises(NotFoundError):
            store.get_bytes("absent")

    def test_delete_reports_whether_anything_was_removed(self, store: FileBlobStore):
        store.put_bytes("blob", b"x")
        assert store.delete("blob") is True
        assert store.delete("blob") is False


class TestPluginLoading:
    def test_an_explicit_plugin_is_set_up_and_recorded(
        self, application, monkeypatch: pytest.MonkeyPatch
    ):
        registry = PluginRegistry()
        plugin = RecordingPlugin()
        loader = PluginLoader(application.config.plugins, registry)
        monkeypatch.setattr(loader, "_discover", lambda: [plugin])

        loaded = loader.load_all(application.container, application.config)

        assert [item.name for item in loaded] == ["recording"]
        assert registry.names() == ["recording"]
        assert plugin.setup_calls[0].config is application.config

    def test_dependencies_load_before_dependents(
        self, application, monkeypatch: pytest.MonkeyPatch
    ):
        registry = PluginRegistry()
        base = RecordingPlugin("base")
        dependent = RecordingPlugin("dependent", requires=("base",))
        loader = PluginLoader(application.config.plugins, registry)
        monkeypatch.setattr(loader, "_discover", lambda: [dependent, base])

        loaded = loader.load_all(application.container, application.config)

        assert [item.name for item in loaded] == ["base", "dependent"]

    def test_a_missing_dependency_is_reported(self, application, monkeypatch: pytest.MonkeyPatch):
        loader = PluginLoader(application.config.plugins, PluginRegistry())
        monkeypatch.setattr(
            loader, "_discover", lambda: [RecordingPlugin("dependent", requires=("absent",))]
        )

        with pytest.raises(PluginError) as caught:
            loader.load_all(application.container, application.config)

        assert caught.value.context["missing"] == "absent"

    def test_a_dependency_cycle_is_reported(self, application, monkeypatch: pytest.MonkeyPatch):
        first = RecordingPlugin("first", requires=("second",))
        second = RecordingPlugin("second", requires=("first",))
        loader = PluginLoader(application.config.plugins, PluginRegistry())
        monkeypatch.setattr(loader, "_discover", lambda: [first, second])

        with pytest.raises(PluginError, match="circular"):
            loader.load_all(application.container, application.config)

    def test_duplicate_plugin_names_are_refused_by_the_registry(self):
        registry = PluginRegistry()
        registry.record(RecordingPlugin("dup"))
        with pytest.raises(Exception, match="duplicate"):
            registry.record(RecordingPlugin("dup"))

    def test_the_registry_manifest_is_json_ready(self):
        registry = PluginRegistry()
        registry.record(RecordingPlugin("one"))
        manifest = registry.manifest()
        assert manifest[0]["name"] == "one"
        assert manifest[0]["api_version"] == "1.0"
