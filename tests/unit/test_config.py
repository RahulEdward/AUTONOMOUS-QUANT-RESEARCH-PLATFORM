"""Tests for configuration resolution, validation and secrets."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError as PydanticValidationError

from aqrp.config.loader import ConfigLoader
from aqrp.config.models import ApiConfig, DatabaseConfig, PlatformConfig
from aqrp.config.profiles import Profile, resolve_profile
from aqrp.config.secrets import assert_no_literal_secrets, is_secret_reference, resolve_secret
from aqrp.config.sources import EnvironmentSource, MappingSource, YamlFileSource, parse_scalar
from aqrp.core.errors import ConfigurationError

pytestmark = pytest.mark.unit


class TestProfiles:
    def test_explicit_choice_wins(self):
        assert resolve_profile("production") is Profile.PRODUCTION

    def test_environment_is_consulted_when_nothing_is_explicit(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setenv("AQRP_PROFILE", "testing")
        assert resolve_profile() is Profile.TESTING

    def test_default_is_development(self):
        assert resolve_profile() is Profile.DEVELOPMENT

    def test_unknown_profiles_list_the_valid_ones(self):
        with pytest.raises(ConfigurationError) as caught:
            resolve_profile("prd")
        assert "production" in caught.value.context["valid"]


class TestScalarParsing:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("true", True),
            ("FALSE", False),
            ("null", None),
            ("8080", 8080),
            ("1.5", 1.5),
            ('["a","b"]', ["a", "b"]),
            ("1h", "1h"),
            ("DEBUG", "DEBUG"),
        ],
    )
    def test_environment_values_are_typed(self, raw: str, expected: object):
        assert parse_scalar(raw) == expected


class TestSources:
    def test_mapping_source_expands_dotted_keys(self):
        source = MappingSource({"logging.level": "DEBUG"})
        assert source.load() == {"logging": {"level": "DEBUG"}}

    def test_absent_optional_file_yields_an_empty_layer(self, tmp_path: Path):
        assert YamlFileSource(tmp_path / "absent.yaml").load() == {}

    def test_absent_required_file_is_an_error(self, tmp_path: Path):
        with pytest.raises(ConfigurationError):
            YamlFileSource(tmp_path / "absent.yaml", required=True).load()

    def test_non_mapping_documents_are_rejected(self, tmp_path: Path):
        target = tmp_path / "list.yaml"
        target.write_text("- a\n- b\n", encoding="utf-8")
        with pytest.raises(ConfigurationError) as caught:
            YamlFileSource(target).load()
        assert caught.value.context["found"] == "list"

    def test_environment_variables_map_onto_the_nested_tree(self):
        source = EnvironmentSource(
            environ={"AQRP_LOGGING__CONSOLE__LEVEL": "DEBUG", "OTHER": "ignored"}
        )
        assert source.load() == {"logging": {"console": {"level": "DEBUG"}}}

    def test_control_variables_are_not_mapped_onto_the_tree(self):
        # AQRP_ROOT_DIR controls *how* the platform starts; it is not a field.
        source = EnvironmentSource(environ={"AQRP_ROOT_DIR": "/tmp/x"})
        assert source.load() == {}


class TestLoader:
    def test_layers_are_applied_in_precedence_order(self, config_tree: Path):
        loaded = ConfigLoader(root=config_tree.parent, profile=Profile.TESTING, environ={}).load()
        assert loaded.config.app.name == "aqrp-test"  # from base
        assert loaded.config.app.instance == "testing"  # from the profile overlay

    def test_environment_beats_files(self, config_tree: Path):
        loaded = ConfigLoader(
            root=config_tree.parent,
            profile=Profile.TESTING,
            environ={"AQRP_APP__INSTANCE": "from-env"},
        ).load()
        assert loaded.config.app.instance == "from-env"

    def test_runtime_overrides_beat_everything(self, config_tree: Path):
        loaded = ConfigLoader(
            root=config_tree.parent,
            profile=Profile.TESTING,
            environ={"AQRP_APP__INSTANCE": "from-env"},
            overrides={"app.instance": "from-cli"},
        ).load()
        assert loaded.config.app.instance == "from-cli"

    def test_relative_paths_resolve_against_the_project_root(self, config_tree: Path):
        loaded = ConfigLoader(root=config_tree.parent, profile=Profile.TESTING, environ={}).load()
        assert loaded.config.paths.var_dir.is_absolute()
        assert loaded.config.paths.var_dir.parent == config_tree.parent.resolve()

    def test_provenance_records_every_layer(self, config_tree: Path):
        loaded = ConfigLoader(root=config_tree.parent, profile=Profile.TESTING, environ={}).load()
        assert any("base.yaml" in layer for layer in loaded.layers)
        assert any("(absent)" in layer for layer in loaded.layers)

    def test_fingerprint_is_stable_across_loads(self, config_tree: Path):
        first = ConfigLoader(root=config_tree.parent, profile=Profile.TESTING, environ={}).load()
        second = ConfigLoader(root=config_tree.parent, profile=Profile.TESTING, environ={}).load()
        assert first.fingerprint == second.fingerprint

    def test_fingerprint_ignores_paths(self, config_tree: Path, tmp_path: Path):
        # Two machines running the same study differ in their absolute paths but
        # are running the same experiment.
        baseline = ConfigLoader(root=config_tree.parent, profile=Profile.TESTING, environ={}).load()
        relocated = ConfigLoader(
            root=config_tree.parent,
            profile=Profile.TESTING,
            environ={},
            overrides={"paths.var_dir": str(tmp_path / "elsewhere")},
        ).load()
        assert baseline.fingerprint == relocated.fingerprint

    def test_fingerprint_changes_with_a_meaningful_setting(self, config_tree: Path):
        baseline = ConfigLoader(root=config_tree.parent, profile=Profile.TESTING, environ={}).load()
        changed = ConfigLoader(
            root=config_tree.parent,
            profile=Profile.TESTING,
            environ={},
            overrides={"research.seed": 999},
        ).load()
        assert baseline.fingerprint != changed.fingerprint

    def test_unknown_keys_are_rejected_with_their_path(self, config_tree: Path):
        (config_tree / "base.yaml").write_text("research:\n  max_workres: 4\n", encoding="utf-8")
        with pytest.raises(ConfigurationError) as caught:
            ConfigLoader(root=config_tree.parent, profile=Profile.TESTING, environ={}).load()
        assert any("max_workres" in line for line in caught.value.context["errors"])

    def test_missing_config_directory_is_reported(self, tmp_path: Path):
        (tmp_path / "pyproject.toml").write_text("# marker\n", encoding="utf-8")
        with pytest.raises(ConfigurationError):
            ConfigLoader(root=tmp_path, environ={}).load()


class TestModelValidation:
    def test_wildcard_cors_origins_are_refused(self):
        with pytest.raises(PydanticValidationError):
            ApiConfig(cors_origins=("*",))

    def test_postgresql_requires_a_dsn(self):
        with pytest.raises(PydanticValidationError):
            DatabaseConfig(backend="postgresql")

    def test_production_requires_an_explicit_worker_count(self):
        with pytest.raises(PydanticValidationError) as caught:
            PlatformConfig(profile=Profile.PRODUCTION, research={"max_workers": 0})
        assert "max_workers" in str(caught.value)

    def test_production_refuses_sql_echo(self):
        with pytest.raises(PydanticValidationError):
            PlatformConfig(
                profile=Profile.PRODUCTION,
                research={"max_workers": 4},
                database={"echo_sql": True},
            )

    def test_development_tolerates_what_production_refuses(self):
        config = PlatformConfig(profile=Profile.DEVELOPMENT, database={"echo_sql": True})
        assert config.database.echo_sql is True

    def test_configuration_is_immutable(self, platform_config: PlatformConfig):
        with pytest.raises(PydanticValidationError):
            platform_config.research.seed = 1  # type: ignore[misc]

    def test_runtime_directories_are_derived_from_one_root(self, platform_config: PlatformConfig):
        paths = platform_config.paths
        assert paths.logs_dir.parent == paths.var_dir
        assert paths.reports_dir.parent == paths.var_dir
        assert len(paths.runtime_directories) == 7

    def test_redacted_dump_is_json_ready(self, platform_config: PlatformConfig):
        dumped = platform_config.redacted_dump()
        assert dumped["profile"] == "testing"
        assert isinstance(dumped["paths"]["var_dir"], str)


class TestSecrets:
    def test_reference_detection(self):
        assert is_secret_reference("env:DATABASE_URL")
        assert not is_secret_reference("hunter2")

    def test_literal_scheme_resolves_inline(self):
        assert resolve_secret("literal:hunter2").get_secret_value() == "hunter2"

    def test_environment_scheme_reads_the_variable(self):
        assert resolve_secret("env:TOKEN", environ={"TOKEN": "abc"}).get_secret_value() == "abc"

    def test_missing_environment_variable_is_reported(self):
        with pytest.raises(ConfigurationError) as caught:
            resolve_secret("env:ABSENT", environ={})
        assert caught.value.context["variable"] == "ABSENT"

    def test_file_scheme_strips_the_trailing_newline(self, tmp_path: Path):
        target = tmp_path / "secret"
        target.write_text("value\n", encoding="utf-8")
        assert resolve_secret(f"file:{target}").get_secret_value() == "value"

    def test_missing_secret_file_is_reported(self, tmp_path: Path):
        with pytest.raises(ConfigurationError):
            resolve_secret(f"file:{tmp_path / 'absent'}")

    def test_empty_secrets_are_refused(self):
        with pytest.raises(ConfigurationError):
            resolve_secret("env:BLANK", environ={"BLANK": ""})

    def test_error_messages_never_disclose_a_literal(self):
        with pytest.raises(ConfigurationError) as caught:
            resolve_secret("")
        assert "<literal>" in str(caught.value)

    def test_production_refuses_inline_secrets(self):
        with pytest.raises(ConfigurationError) as caught:
            assert_no_literal_secrets({"database.dsn": "postgres://u:p@h/db"})
        assert caught.value.context["settings"] == ["database.dsn"]

    def test_production_accepts_indirect_references(self):
        assert_no_literal_secrets({"database.dsn": "env:AQRP_DATABASE_DSN"})

    def test_resolved_secrets_are_masked_in_repr(self):
        secret = resolve_secret("literal:hunter2")
        assert "hunter2" not in repr(secret)
