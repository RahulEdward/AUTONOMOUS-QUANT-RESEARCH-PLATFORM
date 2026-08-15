"""Tests for the Module 003 configuration engine.

Covers the pieces Module 003 added on top of the Module 001 loader: profiles,
environment detection, caching, semantic validation, the section registry,
schema versioning, secret providers and the encryption seam.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel, Field

from aqrp.config.cache import CacheKey, ConfigCache
from aqrp.config.encryption import (
    ENCRYPTED_PREFIX,
    NullCipher,
    decrypt_value,
    is_encrypted,
)
from aqrp.config.environment import EnvironmentInfo, detect_environment
from aqrp.config.loader import ConfigLoader, LoadedConfig
from aqrp.config.manager import ConfigManager
from aqrp.config.models import PathsConfig, PlatformConfig
from aqrp.config.profiles import Profile, resolve_profile
from aqrp.config.providers import (
    CompositeProvider,
    EnvironmentProvider,
    FileSecretProvider,
    SecretProvider,
)
from aqrp.config.registry import ConfigSectionRegistry, SectionError
from aqrp.config.validator import ConfigValidator, Severity
from aqrp.config.versioning import CONFIG_SCHEMA_VERSION, migrate, read_version
from aqrp.core.errors import (
    ConfigurationError,
    DuplicateRegistrationError,
    LifecycleError,
    NotFoundError,
)

pytestmark = pytest.mark.unit


def absolute_config(**overrides: Any) -> PlatformConfig:
    """Build a configuration whose paths are absolute, as the loader produces."""
    fields: dict[str, Any] = {"paths": PathsConfig(root=Path.cwd())}
    fields.update(overrides)
    return PlatformConfig(**fields)


class TestProfiles:
    def test_the_set_is_five(self):
        assert [profile.value for profile in Profile] == [
            "development",
            "testing",
            "research",
            "benchmark",
            "production",
        ]

    def test_the_module_001_profiles_are_unchanged(self):
        # Backward compatibility: the three original values must still resolve.
        for name in ("development", "testing", "production"):
            assert resolve_profile(name).value == name

    @pytest.mark.parametrize(
        ("profile", "deterministic"),
        [
            (Profile.TESTING, True),
            (Profile.BENCHMARK, True),
            (Profile.RESEARCH, False),
            (Profile.PRODUCTION, False),
        ],
    )
    def test_determinism_is_declared_by_the_profile(self, profile: Profile, deterministic: bool):
        assert profile.is_deterministic is deterministic

    def test_output_retention_is_declared_by_the_profile(self):
        assert Profile.RESEARCH.keeps_output
        assert not Profile.BENCHMARK.keeps_output

    def test_only_production_carries_production_guarantees(self):
        assert Profile.PRODUCTION.is_production
        assert not Profile.RESEARCH.is_production

    def test_overlay_filenames(self):
        assert Profile.BENCHMARK.config_filename == "benchmark.yaml"


class TestEnvironmentDetection:
    def test_ci_is_detected_and_recorded(self):
        info = detect_environment(environ={"GITHUB_ACTIONS": "true"}, check_filesystem=False)
        assert info.in_ci
        assert "env:GITHUB_ACTIONS" in info.markers

    def test_ci_suggests_the_testing_profile(self):
        info = detect_environment(environ={"CI": "1"}, check_filesystem=False)
        assert info.suggested_profile is Profile.TESTING

    def test_detection_never_suggests_production(self):
        # A guess must not be able to promote a process to the profile with the
        # strictest consequences.
        for environ in ({}, {"CI": "1"}, {"KUBERNETES_SERVICE_HOST": "x"}):
            info = detect_environment(environ=environ, check_filesystem=False)
            assert info.suggested_profile is not Profile.PRODUCTION

    def test_kubernetes_implies_a_container(self):
        info = detect_environment(
            environ={"KUBERNETES_SERVICE_HOST": "10.0.0.1"}, check_filesystem=False
        )
        assert info.in_container

    def test_colour_is_suppressed_under_ci(self):
        info = EnvironmentInfo(is_tty=True, in_ci=True)
        assert not info.supports_colour
        assert EnvironmentInfo(is_tty=True).supports_colour

    def test_the_description_is_json_ready(self):
        described = detect_environment(environ={}, check_filesystem=False).describe()
        assert set(described) >= {"hostname", "platform", "python_version", "cpu_count"}

    def test_an_unknown_environment_is_neutral(self):
        assert EnvironmentInfo.unknown().suggested_profile is Profile.DEVELOPMENT


class TestVersioning:
    def test_a_mapping_without_a_version_is_treated_as_current(self):
        assert read_version({}) == CONFIG_SCHEMA_VERSION

    def test_a_declared_version_is_read(self):
        assert read_version({"schema_version": 1}) == 1

    def test_a_non_integer_version_is_refused(self):
        with pytest.raises(ConfigurationError, match="not an integer"):
            read_version({"schema_version": "one"})

    def test_a_non_positive_version_is_refused(self):
        with pytest.raises(ConfigurationError, match="positive"):
            read_version({"schema_version": 0})

    def test_a_newer_file_is_refused_rather_than_partly_read(self):
        with pytest.raises(ConfigurationError, match="newer schema version"):
            migrate({"schema_version": CONFIG_SCHEMA_VERSION + 1})

    def test_migration_stamps_the_current_version(self):
        assert migrate({"app": {}})["schema_version"] == CONFIG_SCHEMA_VERSION

    def test_migration_does_not_modify_its_input(self):
        payload = {"app": {}}
        migrate(payload)
        assert "schema_version" not in payload


class TestCache:
    def test_a_key_changes_when_a_file_changes(self, tmp_path: Path):
        target = tmp_path / "base.yaml"
        target.write_text("a: 1\n", encoding="utf-8")
        first = CacheKey.build(profile="testing", config_dir=tmp_path, overrides={}, files=[target])
        target.write_text("a: 2\nb: 3\n", encoding="utf-8")
        second = CacheKey.build(
            profile="testing", config_dir=tmp_path, overrides={}, files=[target]
        )
        assert first != second

    def test_a_key_changes_when_an_absent_file_appears(self, tmp_path: Path):
        # "Absent" is part of the answer: a profile overlay that has just been
        # created must invalidate an entry computed without it.
        target = tmp_path / "local.yaml"
        before = CacheKey.build(
            profile="testing", config_dir=tmp_path, overrides={}, files=[target]
        )
        target.write_text("a: 1\n", encoding="utf-8")
        after = CacheKey.build(profile="testing", config_dir=tmp_path, overrides={}, files=[target])
        assert before != after

    def test_a_key_changes_with_the_overrides(self, tmp_path: Path):
        first = CacheKey.build(profile="testing", config_dir=tmp_path, overrides={}, files=[])
        second = CacheKey.build(
            profile="testing", config_dir=tmp_path, overrides={"a": 1}, files=[]
        )
        assert first != second

    def test_hits_and_misses_are_counted(self, tmp_path: Path):
        cache = ConfigCache()
        key = CacheKey.build(profile="testing", config_dir=tmp_path, overrides={}, files=[])
        loaded = LoadedConfig(config=absolute_config(), profile=Profile.TESTING)

        assert cache.get(key) is None
        cache.put(key, loaded)
        assert cache.get(key) is loaded

        statistics = cache.statistics()
        assert (statistics.hits, statistics.misses) == (1, 1)
        assert statistics.hit_rate == pytest.approx(0.5)

    def test_a_disabled_cache_always_misses(self, tmp_path: Path):
        cache = ConfigCache(enabled=False)
        key = CacheKey.build(profile="testing", config_dir=tmp_path, overrides={}, files=[])
        cache.put(key, LoadedConfig(config=absolute_config(), profile=Profile.TESTING))
        assert cache.get(key) is None

    def test_the_oldest_entry_is_evicted(self, tmp_path: Path):
        cache = ConfigCache(max_entries=2)
        keys = [
            CacheKey.build(profile=name, config_dir=tmp_path, overrides={}, files=[])
            for name in ("a", "b", "c")
        ]
        for key in keys:
            cache.put(key, LoadedConfig(config=absolute_config(), profile=Profile.TESTING))
        assert cache.get(keys[0]) is None
        assert cache.get(keys[2]) is not None

    def test_clear_discards_everything(self, tmp_path: Path):
        cache = ConfigCache()
        key = CacheKey.build(profile="testing", config_dir=tmp_path, overrides={}, files=[])
        cache.put(key, LoadedConfig(config=absolute_config(), profile=Profile.TESTING))
        cache.clear()
        assert len(cache) == 0


class TestSemanticValidation:
    def test_a_sound_configuration_passes(self):
        assert ConfigValidator().validate(absolute_config()).ok

    def test_a_deterministic_profile_refuses_parallelism(self):
        report = ConfigValidator().validate(
            absolute_config(profile=Profile.BENCHMARK, research={"max_workers": 4})
        )
        assert not report.ok
        assert any(issue.setting == "research.max_workers" for issue in report.errors)

    def test_a_deterministic_profile_refuses_caching(self):
        report = ConfigValidator().validate(
            absolute_config(
                profile=Profile.TESTING, research={"max_workers": 1, "cache_enabled": True}
            )
        )
        assert any(issue.setting == "research.cache_enabled" for issue in report.errors)

    def test_a_run_with_no_logging_sink_is_refused(self):
        disabled = {"enabled": False}
        report = ConfigValidator().validate(
            absolute_config(
                logging={
                    "console": disabled,
                    "application_file": disabled,
                    "error_file": disabled,
                    "research_file": disabled,
                    "experiment_file": disabled,
                    "performance_file": disabled,
                }
            )
        )
        assert any(issue.setting == "logging" for issue in report.errors)

    def test_oversubscription_warns_rather_than_refuses(self):
        report = ConfigValidator(environment=EnvironmentInfo(cpu_count=2)).validate(
            absolute_config(research={"max_workers": 64})
        )
        assert report.ok
        assert any(issue.setting == "research.max_workers" for issue in report.warnings)

    def test_the_benchmark_profile_requires_metrics(self):
        report = ConfigValidator().validate(
            absolute_config(
                profile=Profile.BENCHMARK,
                research={"max_workers": 1, "cache_enabled": False},
                telemetry={"metrics_enabled": False, "performance_logging": False},
            )
        )
        assert any(issue.setting == "telemetry.metrics_enabled" for issue in report.errors)

    def test_datasets_may_not_share_the_disposable_output_tree(self):
        shared = Path.cwd() / "var"
        report = ConfigValidator().validate(
            absolute_config(paths=PathsConfig(root=Path.cwd(), var_dir=shared, datasets_dir=shared))
        )
        assert any(issue.setting == "paths.datasets_dir" for issue in report.errors)

    def test_every_error_and_warning_carries_a_remedy(self):
        # A finding an operator cannot act on is noise.
        report = ConfigValidator().validate(
            absolute_config(profile=Profile.BENCHMARK, research={"max_workers": 8})
        )
        for issue in (*report.errors, *report.warnings):
            assert issue.remedy, f"{issue.setting} has no remedy"

    def test_the_report_raises_with_every_error_at_once(self):
        report = ConfigValidator().validate(
            absolute_config(
                profile=Profile.BENCHMARK,
                research={"max_workers": 4, "cache_enabled": True},
            )
        )
        with pytest.raises(ConfigurationError) as caught:
            report.raise_if_invalid()
        assert len(caught.value.context["errors"]) >= 2

    def test_severity_ordering_is_explicit(self):
        assert Severity.ERROR != Severity.WARNING
        assert Severity.INFO == "info"


class DataSection(BaseModel):
    """A module section used by the registry tests."""

    provider: str = "csv"
    batch_size: int = Field(default=1000, ge=1)


class TestSectionRegistry:
    def test_a_registered_section_validates(self):
        registry = ConfigSectionRegistry()
        registry.register("data", DataSection, owner="module-004")
        section = registry.validate("data", {"provider": "parquet"})
        assert section.provider == "parquet"
        assert section.batch_size == 1000

    def test_duplicate_registration_is_refused(self):
        registry = ConfigSectionRegistry()
        registry.register("data", DataSection)
        with pytest.raises(DuplicateRegistrationError):
            registry.register("data", DataSection)

    def test_an_empty_name_is_refused(self):
        with pytest.raises(ConfigurationError):
            ConfigSectionRegistry().register("  ", DataSection)

    def test_an_unregistered_section_lists_what_is_registered(self):
        registry = ConfigSectionRegistry()
        registry.register("data", DataSection)
        with pytest.raises(NotFoundError) as caught:
            registry.model_for("absent")
        assert caught.value.context["registered"] == ["data"]

    def test_an_invalid_section_reports_every_field(self):
        registry = ConfigSectionRegistry()
        registry.register("data", DataSection)
        with pytest.raises(SectionError) as caught:
            registry.validate("data", {"batch_size": 0})
        assert any("batch_size" in line for line in caught.value.context["errors"])

    def test_validate_all_applies_defaults_for_absent_sections(self):
        registry = ConfigSectionRegistry()
        registry.register("data", DataSection)
        sections = registry.validate_all(absolute_config())
        assert sections["data"].provider == "csv"

    def test_an_unclaimed_section_is_refused(self):
        # Almost always a misspelling; ignoring it would leave the intended
        # settings silently unapplied.
        registry = ConfigSectionRegistry()
        with pytest.raises(SectionError, match="nothing registered"):
            registry.validate_all(absolute_config(modules={"dta": {"provider": "x"}}))

    def test_names_are_case_insensitive(self):
        registry = ConfigSectionRegistry()
        registry.register("Data", DataSection)
        assert "data" in registry
        assert registry.model_for("DATA") is DataSection

    def test_the_description_records_ownership(self):
        registry = ConfigSectionRegistry()
        registry.register("data", DataSection, owner="module-004")
        assert registry.describe() == [
            {"section": "data", "model": "DataSection", "owner": "module-004"}
        ]

    def test_registration_is_thread_safe(self):
        registry = ConfigSectionRegistry()
        errors: list[Exception] = []

        def register(index: int) -> None:
            try:
                registry.register(f"section_{index}", DataSection)
            except Exception as exc:  # noqa: BLE001 - collected and asserted below
                errors.append(exc)

        threads = [threading.Thread(target=register, args=(i,)) for i in range(20)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        assert errors == []
        assert len(registry) == 20


class TestSecretProviders:
    def test_the_environment_provider_reads_a_variable(self):
        provider = EnvironmentProvider(environ={"TOKEN": "abc"})
        assert provider.get("TOKEN").get_secret_value() == "abc"

    def test_an_unset_variable_is_reported_as_missing(self):
        with pytest.raises(NotFoundError):
            EnvironmentProvider(environ={}).get("TOKEN")

    def test_an_empty_secret_is_refused(self):
        # It comes from an unset variable, never from a deliberate choice.
        with pytest.raises(ConfigurationError, match="empty"):
            EnvironmentProvider(environ={"TOKEN": ""}).get("TOKEN")

    def test_a_prefix_namespaces_lookups(self):
        provider = EnvironmentProvider(prefix="AQRP_", environ={"AQRP_TOKEN": "abc"})
        assert provider.get("TOKEN").get_secret_value() == "abc"

    def test_the_file_provider_strips_the_trailing_newline(self, tmp_path: Path):
        (tmp_path / "token").write_text("abc\n", encoding="utf-8")
        assert FileSecretProvider(tmp_path).get("token").get_secret_value() == "abc"

    def test_a_missing_secret_file_is_reported(self, tmp_path: Path):
        with pytest.raises(NotFoundError):
            FileSecretProvider(tmp_path).get("absent")

    def test_a_traversing_secret_name_is_refused(self, tmp_path: Path):
        # Secret names can arrive from configuration.
        with pytest.raises(ConfigurationError):
            FileSecretProvider(tmp_path).get("../../etc/passwd")

    def test_a_traversing_name_probes_false_rather_than_raising(self, tmp_path: Path):
        assert FileSecretProvider(tmp_path).has("../escape") is False

    def test_the_composite_returns_the_first_hit(self):
        composite = CompositeProvider(
            (EnvironmentProvider(environ={}), EnvironmentProvider(environ={"T": "abc"}))
        )
        assert composite.get("T").get_secret_value() == "abc"

    def test_the_composite_lists_what_it_consulted(self):
        composite = CompositeProvider((EnvironmentProvider(environ={}),))
        with pytest.raises(NotFoundError) as caught:
            composite.get("T")
        assert caught.value.context["consulted"] == ["environment"]

    def test_an_empty_composite_is_refused(self):
        # It would answer "not found" to everything, indistinguishable from a
        # correctly configured store with no secrets in it.
        with pytest.raises(ConfigurationError):
            CompositeProvider(())

    def test_implementations_satisfy_the_protocol(self):
        assert isinstance(EnvironmentProvider(), SecretProvider)
        assert isinstance(FileSecretProvider("."), SecretProvider)

    def test_secrets_are_masked_in_their_repr(self):
        secret = EnvironmentProvider(environ={"T": "hunter2"}).get("T")
        assert "hunter2" not in repr(secret)


class TestEncryptionSeam:
    def test_the_marker_is_recognised(self):
        assert is_encrypted(f"{ENCRYPTED_PREFIX}payload")
        assert not is_encrypted("plain")

    def test_a_plain_value_passes_through(self):
        assert decrypt_value("plain", NullCipher()) == "plain"

    def test_the_null_cipher_reports_that_it_protects_nothing(self):
        assert NullCipher().encrypts is False

    def test_an_encrypted_value_is_refused_without_a_real_cipher(self):
        # "We configured encryption" must not be able to mean "we configured
        # nothing".
        with pytest.raises(ConfigurationError, match="no cipher is installed"):
            decrypt_value(f"{ENCRYPTED_PREFIX}payload", NullCipher())

    def test_an_installed_cipher_is_used(self):
        class ReversingCipher:
            name = "reversing"
            encrypts = True

            def encrypt(self, plaintext: str) -> str:
                return plaintext[::-1]

            def decrypt(self, payload: str) -> str:
                return payload[::-1]

        cipher = ReversingCipher()
        assert decrypt_value(f"{ENCRYPTED_PREFIX}cba", cipher) == "abc"

    def test_a_failing_cipher_is_reported_with_its_name(self):
        class BrokenCipher:
            name = "broken"
            encrypts = True

            def encrypt(self, plaintext: str) -> str:
                return plaintext

            def decrypt(self, payload: str) -> str:
                message = "wrong key"
                raise RuntimeError(message)

        with pytest.raises(ConfigurationError) as caught:
            decrypt_value(f"{ENCRYPTED_PREFIX}x", BrokenCipher())
        assert caught.value.context["cipher"] == "broken"


class TestConfigManager:
    def test_configuration_is_resolved_on_first_access(self, project_root: Path):
        manager = ConfigManager.create(profile=Profile.TESTING, root=project_root, environ={})
        assert not manager.is_loaded
        assert manager.config.profile is Profile.TESTING
        assert manager.is_loaded

    def test_a_second_resolution_is_served_from_the_cache(self, project_root: Path):
        manager = ConfigManager.create(profile=Profile.TESTING, root=project_root, environ={})
        manager.current()
        result = manager.reload()
        assert result.served_from_cache
        assert not result.changed

    def test_a_forced_reload_bypasses_the_cache(self, project_root: Path):
        manager = ConfigManager.create(profile=Profile.TESTING, root=project_root, environ={})
        manager.current()
        assert not manager.reload(force=True).served_from_cache

    def test_subscribers_are_notified_only_on_a_real_change(self, project_root: Path):
        manager = ConfigManager.create(profile=Profile.TESTING, root=project_root, environ={})
        seen: list[str] = []
        manager.subscribe("listener", lambda _previous, current: seen.append(current.fingerprint))

        manager.current()
        manager.reload()

        assert seen == []

    def test_a_failing_subscriber_is_reported_not_raised(self, project_root: Path):
        manager = ConfigManager.create(profile=Profile.TESTING, root=project_root, environ={})

        def broken(_previous: Any, _current: Any) -> None:
            message = "listener failed"
            raise RuntimeError(message)

        manager.subscribe("broken", broken)
        result = manager.reload()  # first load: previous is None, so it counts as a change

        assert result.changed
        assert result.had_listener_failures
        assert "listener failed" in result.listener_failures["broken"]

    def test_duplicate_subscriber_names_are_refused(self, project_root: Path):
        manager = ConfigManager.create(profile=Profile.TESTING, root=project_root, environ={})
        manager.subscribe("a", lambda _p, _c: None)
        with pytest.raises(ConfigurationError):
            manager.subscribe("a", lambda _p, _c: None)

    def test_unsubscribing_an_absent_listener_is_not_an_error(self, project_root: Path):
        manager = ConfigManager.create(profile=Profile.TESTING, root=project_root, environ={})
        assert manager.unsubscribe("absent") is False

    def test_a_cipher_may_not_be_installed_after_loading(self, project_root: Path):
        manager = ConfigManager.create(profile=Profile.TESTING, root=project_root, environ={})
        manager.current()
        with pytest.raises(LifecycleError, match="before configuration is loaded"):
            manager.install_cipher(NullCipher())

    def test_adopting_twice_is_refused(self):
        manager = ConfigManager.from_config(absolute_config())
        with pytest.raises(LifecycleError, match="already loaded"):
            manager.adopt(LoadedConfig(config=absolute_config(), profile=Profile.DEVELOPMENT))

    def test_strict_validation_escalates_warnings(self, project_root: Path):
        manager = ConfigManager(
            ConfigLoader(
                root=project_root,
                profile=Profile.DEVELOPMENT,
                overrides={"research.max_workers": 512},
                environ={},
            ),
            environment=EnvironmentInfo(cpu_count=2),
        )
        assert manager.validate().warnings
        with pytest.raises(ConfigurationError, match="strict"):
            manager.validate(strict=True)

    def test_describe_reports_the_whole_engine_state(self, project_root: Path):
        manager = ConfigManager.create(profile=Profile.TESTING, root=project_root, environ={})
        manager.current()
        described = manager.describe()
        assert described["loaded"] is True
        assert described["cipher"] == {"name": "null", "encrypts": False}
        assert "hit_rate" in described["cache"]
        assert "hostname" in described["environment"]

    def test_module_sections_validate_through_the_manager(self, project_root: Path):
        manager = ConfigManager.create(profile=Profile.TESTING, root=project_root, environ={})
        manager.registry.register("data", DataSection, owner="module-004")
        sections = manager.validate_sections()
        assert sections["data"].provider == "csv"


class TestLoaderIntegration:
    def test_every_profile_resolves_from_the_repository(self, project_root: Path):
        for profile in Profile:
            loaded = ConfigLoader(root=project_root, profile=profile, environ={}).load()
            assert loaded.profile is profile

    def test_profiles_are_distinguishable_by_fingerprint(self, project_root: Path):
        fingerprints = {
            profile: ConfigLoader(root=project_root, profile=profile, environ={}).load().fingerprint
            for profile in Profile
        }
        assert len(set(fingerprints.values())) == len(Profile)

    def test_source_files_include_absent_ones(self, project_root: Path):
        loader = ConfigLoader(root=project_root, profile=Profile.TESTING, environ={})
        names = {path.name for path in loader.source_files()}
        assert {"base.yaml", "testing.yaml", "local.yaml", ".env"} <= names

    def test_the_new_profiles_carry_their_intended_settings(self, project_root: Path):
        benchmark = (
            ConfigLoader(root=project_root, profile=Profile.BENCHMARK, environ={}).load().config
        )
        research = (
            ConfigLoader(root=project_root, profile=Profile.RESEARCH, environ={}).load().config
        )

        assert benchmark.research.cache_enabled is False
        assert benchmark.research.max_workers == 1
        assert research.research.cache_enabled is True
        assert research.logging.research_file.enabled is True

    def test_module_sections_survive_the_load(self, project_root: Path):
        loaded = ConfigLoader(
            root=project_root,
            profile=Profile.TESTING,
            environ={},
            overrides={"modules.data.provider": "parquet"},
        ).load()
        assert loaded.config.section("data") == {"provider": "parquet"}
        assert loaded.config.has_section("data")

    def test_an_absent_section_is_an_empty_mapping(self):
        assert absolute_config().section("nothing") == {}
