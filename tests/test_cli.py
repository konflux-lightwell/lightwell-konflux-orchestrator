"""
Copyright (C) 2026 Lightwell

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

         http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
"""

from pathlib import Path
from unittest.mock import patch

import pytest

from import_orchestrator.cli import main, make_parser
from import_orchestrator.clients.kube_api import KubeAuth
from import_orchestrator.constants import (
    DEFAULT_MAX_PARALLEL,
    DEFAULT_MAX_RETRIES,
    DEFAULT_POLL_INTERVAL,
)
from import_orchestrator.database import WorkflowDatabase
from import_orchestrator.ecosystems.java import config as java_config


class TestParserEcosystem:
    def test_java_orchestrate_flags(self):
        parser = make_parser()
        args = parser.parse_args(["java", "orchestrate", "--max-parallel", "10"])
        assert args.max_parallel == 10

    def test_top_level_db_override_before_ecosystem(self):
        parser = make_parser()
        args = parser.parse_args(["--db", "/tmp/x.db", "java", "import-file", "refs.txt"])
        assert args.db == Path("/tmp/x.db")

    def test_reset_flag_before_ecosystem(self):
        parser = make_parser()
        args = parser.parse_args(["--reset", "java", "orchestrate"])
        assert args.reset is True

    def test_db_defaults_to_none(self):
        parser = make_parser()
        args = parser.parse_args(["java", "orchestrate"])
        assert args.db is None

    def test_unknown_ecosystem_rejected(self):
        parser = make_parser()
        with pytest.raises(SystemExit):
            parser.parse_args(["ruby", "fetch"])

    def test_ecosystem_object_is_shared_instance(self):
        parser = make_parser()
        args = parser.parse_args(["java", "import-file", "mock-file.txt"])
        assert args.ecosystem.default_db_path == java_config.JAVA_DEFAULT_DB_PATH


class TestParserOrchestrate:
    def test_default_values(self, monkeypatch):
        monkeypatch.delenv("LIGHTWELL_ARTIFACT_TYPE", raising=False)
        parser = make_parser()
        args = parser.parse_args(["java", "orchestrate"])
        assert args.max_parallel == DEFAULT_MAX_PARALLEL
        assert args.poll_interval == DEFAULT_POLL_INTERVAL
        assert args.max_retries == DEFAULT_MAX_RETRIES
        assert args.artifact_type == "STAGE"
        assert args.reset is False

    def test_all_flags_combined(self):
        parser = make_parser()
        args = parser.parse_args(
            [
                "--db",
                "/tmp/test.db",
                "java",
                "orchestrate",
                "--max-parallel",
                "8",
                "--poll-interval",
                "15",
                "--max-retries",
                "2",
            ]
        )
        assert args.db == Path("/tmp/test.db")
        assert args.max_parallel == 8
        assert args.poll_interval == 15
        assert args.max_retries == 2

    def test_artifact_type_flag(self, monkeypatch):
        monkeypatch.delenv("LIGHTWELL_ARTIFACT_TYPE", raising=False)
        parser = make_parser()
        args = parser.parse_args(["java", "orchestrate", "--artifact-type", "VALIDATED"])
        assert args.artifact_type == "VALIDATED"

    def test_artifact_type_from_env_var(self, monkeypatch):
        monkeypatch.setenv("LIGHTWELL_ARTIFACT_TYPE", "REMEDIATED")
        parser = make_parser()
        args = parser.parse_args(["java", "orchestrate"])
        assert args.artifact_type == "REMEDIATED"

    def test_invalid_artifact_type_rejected(self):
        parser = make_parser()
        with pytest.raises(SystemExit):
            parser.parse_args(["java", "orchestrate", "--artifact-type", "INVALID"])


class TestParserImportFile:
    def test_parses_file_argument(self):
        parser = make_parser()
        args = parser.parse_args(["java", "import-file", "/tmp/refs.txt"])
        assert args.file == Path("/tmp/refs.txt")
        assert args.command == "import-file"

    def test_has_func_attribute(self):
        parser = make_parser()
        args = parser.parse_args(["java", "import-file", "refs.txt"])
        assert hasattr(args, "func")
        assert callable(args.func)


class TestMain:
    def test_no_args_returns_2(self, monkeypatch):
        monkeypatch.setattr("sys.argv", ["prog"])
        assert main() == 2

    def test_ecosystem_without_command_returns_2(self, monkeypatch, capsys):
        monkeypatch.setattr("sys.argv", ["prog", "java"])
        assert main() == 2


class TestMainOrchestrate:
    @pytest.fixture(autouse=True)
    def _mock_kube_auth(self):
        with patch("import_orchestrator.clients.kube.resolve_auth") as mock:
            mock.return_value = KubeAuth(server="https://api.example.com:6443", token="fake", ca_cert=None)
            yield

    def test_reset_deletes_existing_db(self, monkeypatch, tmp_path: Path):
        db_path = tmp_path / "test.db"
        with WorkflowDatabase(db_path):
            pass

        monkeypatch.setattr(
            "sys.argv",
            ["prog", "--db", str(db_path), "--reset", "java", "orchestrate"],
        )

        with patch.object(
            __import__("import_orchestrator.engine.orchestrator", fromlist=["ImportOrchestrator"]).ImportOrchestrator,
            "run_until_complete",
            return_value=0,
        ):
            main()

        assert db_path.exists()

    def test_empty_database_prints_warning(self, monkeypatch, tmp_path: Path, capsys):
        monkeypatch.setattr(
            "sys.argv",
            ["prog", "--db", str(tmp_path / "test.db"), "java", "orchestrate"],
        )

        with patch.object(
            __import__("import_orchestrator.engine.orchestrator", fromlist=["ImportOrchestrator"]).ImportOrchestrator,
            "run_until_complete",
            return_value=0,
        ):
            exit_code = main()

        assert exit_code == 0
        captured = capsys.readouterr()
        assert "WARNING: No OCI references in database. Run 'import-orchestrator fetch' first." in captured.err


class TestMainImportFile:
    def test_missing_file_returns_2(self, monkeypatch, tmp_path: Path):
        monkeypatch.setattr(
            "sys.argv",
            ["prog", "--db", str(tmp_path / "test.db"), "java", "import-file", "/nonexistent/refs.txt"],
        )
        exit_code = main()
        assert exit_code == 2

    def test_imports_refs_from_file(self, monkeypatch, tmp_path: Path):
        refs_file = tmp_path / "refs.txt"
        refs_file.write_text("quay.io/repo:tag1@sha256:aaa\nquay.io/repo:tag2@sha256:bbb\n")

        db_path = tmp_path / "test.db"
        monkeypatch.setattr(
            "sys.argv",
            ["prog", "--db", str(db_path), "java", "import-file", str(refs_file)],
        )

        exit_code = main()
        assert exit_code == 0

        with WorkflowDatabase(db_path) as db:
            requests = db.list_requests()
            assert len(requests) == 2
            artifacts = {r.artifact for r in requests}
            assert artifacts == {"quay.io/repo:tag1@sha256:aaa", "quay.io/repo:tag2@sha256:bbb"}

    def test_works_with_reset_flag(self, monkeypatch, tmp_path: Path):
        db_path = tmp_path / "test.db"
        with WorkflowDatabase(db_path) as db:
            db.get_or_create_request(
                namespace="ns",
                application="app",
                component="comp",
                pipeline="import-pnc",
                release_plan="rp",
                artifact="quay.io/repo:old@sha256:old",
                target="stage",
            )

        refs_file = tmp_path / "refs.txt"
        refs_file.write_text("quay.io/repo:new@sha256:new\n")

        monkeypatch.setattr(
            "sys.argv",
            ["prog", "--db", str(db_path), "--reset", "java", "import-file", str(refs_file)],
        )

        exit_code = main()
        assert exit_code == 0

        with WorkflowDatabase(db_path) as db:
            requests = db.list_requests()
            assert len(requests) == 1
            assert requests[0].artifact == "quay.io/repo:new@sha256:new"


@pytest.mark.parametrize(
    ("cluster", "ecosystem", "target", "application"),
    [
        ("kflux-lw-p01", "python", "REMEDIATED", "python-remediated"),
        ("stone-prod-p01", "python", "REMEDIATED", "remediated-build"),
        ("kflux-lw-p01", "python-sdist", "MIRROR-STAGE", "python-sdist-mirror"),
    ],
)
def test_cluster_selects_target(monkeypatch, cluster, ecosystem, target, application):
    def check(args):
        assert args.cluster == cluster
        assert args.db == Path(args.ecosystem.default_db_path)
        assert args.ecosystem.request_identity("demo==1.0", args)["application"] == application
        return 0

    module = ecosystem.replace("-", "_")
    monkeypatch.setattr(f"import_orchestrator.ecosystems.{module}.commands.trigger.run", check)
    argv = ["prog", "--cluster", cluster, ecosystem, "trigger", "demo==1.0", "--target", target]
    monkeypatch.setattr("sys.argv", argv)
    assert main() == 0


def test_parser_uses_cluster_from_explicit_argv():
    parser = make_parser()
    args = parser.parse_args(["--cluster", "kflux-lw-p01", "java", "orchestrate"])
    assert args.ecosystem.namespace == "lightwell-java-tenant"
    assert args.artifact_type == "VALIDATED"
    assert parser.parse_args(["java", "orchestrate"]).ecosystem.namespace == "lightwell-poc-tenant"


def test_lw_rejects_javascript_before_dispatch(monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["prog", "--cluster", "kflux-lw-p01", "javascript", "orchestrate"])
    with pytest.raises(SystemExit):
        main()
    assert "invalid choice: 'javascript'" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("target", "override", "expected"),
    [
        ("REMEDIATED-STAGE", [], "python-remediated-to-stage"),
        ("REMEDIATED", [], None),
        ("VALIDATED", ["--release-plan", "python-validated-to-stage"], "python-validated-to-stage"),
        ("VALIDATED-STAGE", ["--release-plan", "custom-plan"], "custom-plan"),
        ("REMEDIATED", ["--release-plan", "python-remediated"], "python-remediated"),
    ],
)
def test_lw_release_plan(monkeypatch, target, override, expected):
    def check(args):
        assert args.release_plan == expected
        assert args.preserve_snapshot
        return 0

    monkeypatch.setattr("import_orchestrator.ecosystems.python.commands.run.run", check)
    argv = ["prog", "--cluster", "kflux-lw-p01", "python", "run", "demo==1.0", "--target", target, *override]
    monkeypatch.setattr("sys.argv", argv)
    assert main() == 0


def test_lw_preview_fails_before_checkout(monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["prog", "--cluster", "kflux-lw-p01", "python", "orchestrate", "--print-resources"])
    with pytest.raises(SystemExit):
        main()
    assert "--print-resources currently supports only stone-prod-p01" in capsys.readouterr().err
