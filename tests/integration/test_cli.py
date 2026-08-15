"""Integration tests for the ``aqrp`` command-line interface.

Every command is exercised through Typer's runner, in both human and ``--json``
modes, because the JSON contract is what schedulers and scripts depend on - and
a CLI whose machine-readable output is untested will break it silently.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest
from typer.testing import CliRunner

from aqrp.interfaces.cli.main import build_app

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.integration


@pytest.fixture
def runner() -> CliRunner:
    """Return a Typer runner."""
    return CliRunner()


@pytest.fixture
def invoke(runner: CliRunner, project_root: Path, tmp_path: Path):
    """Return a helper that runs the CLI against the real repository."""

    def _invoke(*args: str, expect_success: bool = True):
        result = runner.invoke(
            build_app(),
            [
                "--root",
                str(project_root),
                "--profile",
                "testing",
                "--no-colour",
                "--set",
                f"paths.var_dir={tmp_path / 'var'}",
                *args,
            ],
        )
        if expect_success and result.exit_code != 0:
            pytest.fail(
                f"command failed ({result.exit_code}):\n{result.output}\n{result.exception}"
            )
        return result

    return _invoke


def parse(output: str) -> Any:
    """Parse JSON emitted by the CLI, tolerating rich's pretty printing."""
    return json.loads(output)


def _write_bars(path: Path, count: int) -> Path:
    """Write a clean hourly OHLCV CSV and return its path.

    Args:
        path: Where to write. Its stem is read back as the symbol and
            timeframe, so name it like a vendor would.
        count: How many bars.

    Returns:
        The path written.
    """
    start = datetime(2015, 1, 20, tzinfo=UTC)
    lines = ["Date,Open,High,Low,Close,Volume"]
    for index in range(count):
        moment = start + timedelta(hours=index)
        price = 1.1000 + index / 100_000
        lines.append(
            f"{moment:%Y-%m-%d %H:%M:%S},{price:.5f},{price + 0.0002:.5f},"
            f"{price - 0.0002:.5f},{price + 0.0001:.5f},{1000 + index}"
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


class TestVersion:
    def test_human_output_names_the_platform(self, invoke):
        assert "aqrp" in invoke("version").output

    def test_json_output_carries_the_version_and_interpreter(self, invoke):
        payload = parse(invoke("--json", "version").output)
        assert payload["distribution"] == "aqrp"
        assert payload["python"].startswith("3.")


class TestConfigCommands:
    def test_validate_reports_success(self, invoke):
        payload = parse(invoke("--json", "config", "validate").output)
        assert payload["valid"] is True
        assert payload["profile"] == "testing"
        assert payload["fingerprint"]

    def test_validate_fails_on_a_bad_override(self, invoke):
        result = invoke("--set", "logging.level=LOUD", "config", "validate", expect_success=False)
        assert result.exit_code == 1
        assert "invalid" in result.output

    def test_show_prints_the_effective_tree(self, invoke):
        payload = parse(invoke("--json", "config", "show").output)
        assert payload["profile"] == "testing"
        assert payload["database"]["backend"] == "memory"

    def test_show_can_focus_on_a_subtree(self, invoke):
        payload = parse(invoke("--json", "config", "show", "logging.console").output)
        assert "level" in payload

    def test_show_rejects_an_unknown_path(self, invoke):
        result = invoke("config", "show", "nope.nothing", expect_success=False)
        assert result.exit_code == 1

    def test_sources_lists_every_layer_in_order(self, invoke):
        payload = parse(invoke("--json", "config", "sources").output)
        layers = payload["layers"]
        assert any("base.yaml" in layer for layer in layers)
        assert any("testing.yaml" in layer for layer in layers)
        assert "environment" in layers[-2] or "environment" in layers[-1]

    def test_schema_documents_every_field(self, invoke):
        payload = parse(invoke("--json", "config", "schema").output)
        paths = {field["path"] for field in payload["fields"]}
        assert "research.seed" in paths
        assert "logging.console.level" in paths
        assert all(field["description"] for field in payload["fields"])


class TestSystemCommands:
    def test_paths_reports_the_workspace(self, invoke, tmp_path: Path):
        payload = parse(invoke("--json", "paths").output)
        assert payload["var"] == str(tmp_path / "var")

    def test_doctor_passes_on_a_healthy_deployment(self, invoke):
        payload = parse(invoke("--json", "doctor").output)
        statuses = {check["check"]: check["status"] for check in payload["checks"]}
        assert statuses["configuration"] == "ok"
        assert all(status != "fail" for status in statuses.values())

    def test_doctor_checks_every_runtime_directory(self, invoke):
        payload = parse(invoke("--json", "doctor").output)
        directories = [c for c in payload["checks"] if c["check"].startswith("directory:")]
        assert len(directories) == 7


@pytest.fixture
def invoke_db(runner: CliRunner, project_root: Path, tmp_path: Path):
    """Run the CLI against a file-backed database.

    The testing profile pins `backend: memory`, and an in-memory database lives
    only as long as a connection is open to it - so state would not survive
    between two CLI invocations, which is exactly what these tests are about.
    """

    def _invoke(*args: str, expect_success: bool = True):
        result = runner.invoke(
            build_app(),
            [
                "--root",
                str(project_root),
                "--profile",
                "testing",
                "--no-colour",
                "--set",
                f"paths.var_dir={tmp_path / 'var'}",
                "--set",
                "database.backend=sqlite",
                *args,
            ],
        )
        if expect_success and result.exit_code != 0:
            pytest.fail(
                f"command failed ({result.exit_code}):\n{result.output}\n{result.exception}"
            )
        return result

    return _invoke


class TestDatabaseCommands:
    def test_status_reports_before_the_schema_exists(self, invoke_db):
        payload = parse(invoke_db("--json", "db", "status").output)
        assert payload["healthy"] is True
        # Not yet migrated, which is the normal state of a fresh deployment.
        assert payload["schema_version"] is None
        assert payload["pending_migrations"] == [1]

    def test_a_dry_run_applies_nothing(self, invoke_db):
        payload = parse(invoke_db("--json", "db", "migrate", "--dry-run").output)
        assert payload["current"] == 0
        assert [entry["version"] for entry in payload["pending"]] == [1]
        assert parse(invoke_db("--json", "db", "status").output)["schema_version"] is None

    def test_migrate_creates_the_schema_and_is_idempotent(self, invoke_db):
        first = parse(invoke_db("--json", "db", "migrate").output)
        assert first["applied"] == [1]
        assert first["to_version"] == 1

        second = parse(invoke_db("--json", "db", "migrate").output)
        assert second["applied"] == []

    def test_status_lists_every_table_after_migrating(self, invoke_db):
        invoke_db("--json", "db", "migrate")
        payload = parse(invoke_db("--json", "db", "status").output)
        assert payload["schema_version"] == 1
        assert payload["pending_migrations"] == []
        names = {entry["name"] for entry in payload["tables"]}
        assert {"experiments", "trades", "metrics", "knowledge_entries"} <= names

    def test_history_records_what_was_applied(self, invoke_db):
        invoke_db("--json", "db", "migrate")
        payload = parse(invoke_db("--json", "db", "history").output)
        assert [entry["version"] for entry in payload["migrations"]] == [1]
        assert payload["migrations"][0]["checksum"]

    def test_check_passes_on_a_fresh_database(self, invoke_db):
        invoke_db("--json", "db", "migrate")
        payload = parse(invoke_db("--json", "db", "check").output)
        assert payload["sound"] is True
        assert payload["missing_tables"] == []

    def test_doctor_warns_until_the_schema_is_created(self, invoke_db):
        payload = parse(invoke_db("--json", "doctor").output)
        database = next(c for c in payload["checks"] if c["check"] == "database")
        # A warning, not a failure: a fresh deployment has not gone wrong, and
        # the detail names the command that fixes it.
        assert database["status"] == "warn"
        assert "db migrate" in database["detail"]

    def test_doctor_reports_a_migrated_database_as_healthy(self, invoke_db):
        invoke_db("--json", "db", "migrate")
        payload = parse(invoke_db("--json", "doctor").output)
        database = next(c for c in payload["checks"] if c["check"] == "database")
        assert database["status"] == "ok"
        assert "schema v1" in database["detail"]

    def test_the_human_rendering_names_the_backend(self, invoke_db):
        invoke_db("db", "migrate")
        output = invoke_db("db", "status").output
        assert "sqlite" in output or "memory" in output


class TestArchitectureCommands:
    def test_check_passes_on_the_real_tree(self, invoke):
        payload = parse(invoke("--json", "architecture", "check").output)
        assert payload["ok"] is True
        assert payload["violations"] == []
        assert payload["modules_scanned"] > 50

    def test_layers_are_reported_inner_first(self, invoke):
        payload = parse(invoke("--json", "architecture", "layers").output)
        indices = [layer["index"] for layer in payload["layers"]]
        assert indices == sorted(indices)
        assert payload["layers"][0]["name"] == "kernel"
        assert payload["layers"][0]["may_import"] == []

    def test_modules_report_the_roadmap(self, invoke):
        payload = parse(invoke("--json", "architecture", "modules").output)
        first = payload["modules"][0]
        assert first["number"] == 1
        assert first["status"] == "complete"
        assert any(module["status"] == "planned" for module in payload["modules"])


class TestPluginCommands:
    def test_list_reports_an_empty_set_cleanly(self, invoke):
        payload = parse(invoke("--json", "plugins", "list").output)
        assert payload["plugins"] == []

    def test_discover_runs_without_loading(self, invoke):
        payload = parse(invoke("--json", "plugins", "discover").output)
        assert "advertised" in payload


class TestGlobalOptions:
    def test_overrides_reach_the_configuration(self, invoke):
        payload = parse(invoke("--json", "--set", "research.seed=999", "config", "show").output)
        assert payload["research"]["seed"] == 999

    def test_overrides_are_typed_like_environment_variables(self, invoke):
        payload = parse(
            invoke("--json", "--set", "research.cache_enabled=false", "config", "show").output
        )
        assert payload["research"]["cache_enabled"] is False

    def test_a_malformed_override_is_rejected(self, runner: CliRunner, project_root: Path):
        result = runner.invoke(
            build_app(), ["--root", str(project_root), "--set", "no-equals-sign", "version"]
        )
        assert result.exit_code != 0

    def test_no_arguments_prints_help(self, runner: CliRunner):
        result = runner.invoke(build_app(), [])
        assert "Usage" in result.output


class TestDataCommands:
    """The ``aqrp data`` group: inspect, load, check and convert."""

    @pytest.fixture
    def sample(self, tmp_path: Path) -> Path:
        """Write a clean hourly CSV and return its path."""
        return _write_bars(tmp_path / "EURUSD_H1.csv", 400)

    @pytest.fixture
    def flawed(self, tmp_path: Path) -> Path:
        """Write a CSV whose series carries a fatal duplicate timestamp."""
        path = tmp_path / "GBPUSD_H1.csv"
        _write_bars(path, 400)
        lines = path.read_text(encoding="utf-8").splitlines()
        lines.insert(200, lines[199])  # a repeated bar - fatal, and repairable
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    def test_inspect_reports_the_dialect_without_loading(self, invoke, sample: Path):
        payload = parse(invoke("--json", "data", "inspect", str(sample)).output)
        assert payload["dialect"]["format"] == "csv"
        assert payload["dialect"]["delimiter"] == ","
        assert payload["confident"] is True
        assert payload["symbol"] == "EURUSD"

    def test_inspect_names_every_column_role(self, invoke, sample: Path):
        payload = parse(invoke("--json", "data", "inspect", str(sample)).output)
        roles = payload["mapping"]["roles"]
        assert {"timestamp", "open", "high", "low", "close", "volume"} <= set(roles)

    def test_inspect_explains_every_decision(self, invoke, sample: Path):
        # An operator who disagrees with a sniffed dialect needs to see what
        # the sniffer saw, not just what it concluded.
        payload = parse(invoke("--json", "data", "inspect", str(sample)).output)
        assert payload["dialect"]["evidence"]["delimiter"]
        assert payload["timestamp"]["evidence"]["format"]

    def test_inspect_renders_a_human_table(self, invoke, sample: Path):
        output = invoke("data", "inspect", str(sample)).output
        assert "EURUSD_H1.csv" in output
        assert "delimiter" in output

    def test_inspect_fails_cleanly_on_a_missing_file(self, invoke, tmp_path: Path):
        result = invoke("data", "inspect", str(tmp_path / "absent.csv"), expect_success=False)
        assert result.exit_code == 1

    def test_load_reports_what_it_read(self, invoke, sample: Path):
        payload = parse(invoke("--json", "data", "load", str(sample)).output)
        assert payload["rows"] == 400
        assert payload["rejections"]["rejected"] == 0
        assert payload["profile"]["rows"] == 400

    def test_load_honours_a_row_limit(self, invoke, sample: Path):
        payload = parse(invoke("--json", "data", "load", str(sample), "--limit", "50").output)
        assert payload["rows"] == 50

    def test_check_scores_a_clean_series(self, invoke, sample: Path):
        payload = parse(invoke("--json", "data", "check", str(sample)).output)
        assert payload["score"]["value"] == 100.0
        assert payload["quality"]["usable"] is True

    def test_check_exits_non_zero_below_the_threshold(self, invoke, flawed: Path):
        # The behaviour a scheduled ingestion depends on: a bad file must fail
        # the step rather than print a warning nobody reads.
        result = invoke("data", "check", str(flawed), expect_success=False)
        assert result.exit_code == 1
        assert "duplicate_timestamp" in result.output

    def test_check_passes_when_the_threshold_is_lowered(self, invoke, sample: Path):
        payload = parse(
            invoke("--json", "data", "check", str(sample), "--minimum-score", "0").output
        )
        assert payload["score"]["usable"] is True

    def test_check_lists_the_rules_it_did_not_run(self, invoke, sample: Path):
        # "No spread problems" and "spread was never checked" are different
        # statements, and only one of them is reassuring.
        payload = parse(invoke("--json", "data", "check", str(sample)).output)
        assert "spread" in payload["quality"]["skipped"]

    def test_convert_writes_parquet(self, invoke, sample: Path, tmp_path: Path):
        destination = tmp_path / "converted.parquet"
        payload = parse(invoke("--json", "data", "convert", str(sample), str(destination)).output)
        assert payload["rows"] == 400
        assert destination.exists()
        assert payload["bytes"] > 0

    def test_convert_writes_feather(self, invoke, sample: Path, tmp_path: Path):
        destination = tmp_path / "converted.feather"
        payload = parse(
            invoke(
                "--json", "data", "convert", str(sample), str(destination), "--format", "feather"
            ).output
        )
        assert payload["format"] == "feather"
        assert destination.exists()

    def test_a_converted_file_can_be_loaded_back(self, invoke, sample: Path, tmp_path: Path):
        destination = tmp_path / "roundtrip.parquet"
        invoke("--json", "data", "convert", str(sample), str(destination))
        payload = parse(invoke("--json", "data", "load", str(destination)).output)
        assert payload["rows"] == 400

    def test_convert_can_clean_on_the_way_through(self, invoke, flawed: Path, tmp_path: Path):
        destination = tmp_path / "cleaned.parquet"
        payload = parse(
            invoke("--json", "data", "convert", str(flawed), str(destination), "--clean").output
        )
        assert payload["rows"] == 400  # the duplicate was dropped
        assert payload["cleaning"]["audit"]["rows_removed"] == 1

    def test_cleaning_on_convert_reports_every_correction(
        self, invoke, flawed: Path, tmp_path: Path
    ):
        # Nothing is silently modified: the audit is part of the output, not a
        # log line somebody might see.
        output = invoke(
            "data", "convert", str(flawed), str(tmp_path / "c.parquet"), "--clean"
        ).output
        assert "removed" in output.lower()

    def test_convert_fails_cleanly_on_an_unknown_format(self, invoke, sample: Path, tmp_path: Path):
        result = invoke(
            "data",
            "convert",
            str(sample),
            str(tmp_path / "out.xyz"),
            "--format",
            "xyz",
            expect_success=False,
        )
        assert result.exit_code == 1
