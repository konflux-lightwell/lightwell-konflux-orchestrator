import json
import subprocess
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
import requests
import yaml

from import_orchestrator.clients.kube import KubeClient
from import_orchestrator.clients.kube_api import KubeAPI, resolve_auth
from import_orchestrator.clusters import CLUSTERS, KFLUX_LW_P01_PROXY, KFLUX_LW_P01_UI


@pytest.fixture
def lw_config(tmp_path, monkeypatch):
    entry = {
        "command": "kubectl",
        "args": [
            "oidc-login",
            "get-token",
            f"--oidc-issuer-url={KFLUX_LW_P01_UI}/idp/",
            "--oidc-client-id=cli",
            "--oidc-extra-scope=email",
            "--oidc-extra-scope=profile",
            "--oidc-extra-scope=groups",
            "--oidc-extra-scope=offline_access",
        ],
    }
    path = tmp_path / "config"

    def configure(server=KFLUX_LW_P01_PROXY.api):
        config = {
            "current-context": "lw",
            "contexts": [{"name": "lw", "context": {"cluster": "cluster", "user": "user"}}],
            "clusters": [{"name": "cluster", "cluster": {"server": server}}],
            "users": [{"name": "user", "user": {"exec": entry}}],
        }
        path.write_text(yaml.safe_dump(config))
        return KubeAPI(resolve_auth(server))

    monkeypatch.delenv("KONFLUX_TOKEN", raising=False)
    monkeypatch.setenv("KUBECONFIG", str(path))
    return entry, configure


def test_oidc_reuses_and_renews_tokens(lw_config):
    entry, configure = lw_config
    api = configure()

    def result(token, seconds):
        expires = (datetime.now(UTC) + timedelta(seconds=seconds)).isoformat()
        return subprocess.CompletedProcess(
            [], 0, json.dumps({"status": {"token": token, "expirationTimestamp": expires}})
        )

    with patch(
        "import_orchestrator.clients.oidc.subprocess.run", side_effect=[result("first", 10), result("next", 300)]
    ) as run:
        request = requests.Request("GET", api._url("/apis"))
        assert api._session.prepare_request(request).headers["Authorization"] == "Bearer first"
        assert api._session.prepare_request(request).headers["Authorization"] == "Bearer next"
        assert api._session.prepare_request(request).headers["Authorization"] == "Bearer next"
        assert run.call_count == 2
        assert run.call_args.args[0] == ["kubectl", *entry["args"]]


@pytest.mark.parametrize("change", ["command", "flag", "server", "environment"])
def test_rejects_unrecognized_exec_configuration(lw_config, change):
    entry, configure = lw_config
    server = KFLUX_LW_P01_PROXY.api
    if change == "command":
        entry["command"] = "/another/program"
    elif change == "flag":
        entry["args"].append("--other-flag")
    elif change == "environment":
        entry["env"] = [{"name": "PATH", "value": "/somewhere"}]
    else:
        server = CLUSTERS["stone-prod-p01"].api
    with patch("import_orchestrator.clients.oidc.subprocess.run") as run:
        with pytest.raises(RuntimeError, match=r"unsupported 'exec' configuration.*set \$KONFLUX_TOKEN"):
            configure(server)
        run.assert_not_called()


@pytest.mark.parametrize(
    "result",
    [
        subprocess.CalledProcessError(1, [], stderr=b"sensitive detail"),
        subprocess.CompletedProcess([], 0, b"sensitive detail"),
        subprocess.CompletedProcess([], 0, b'{"status":{"token":"","expirationTimestamp":null}}'),
        subprocess.CompletedProcess(
            [], 0, b'{"status":{"token":"sensitive detail","expirationTimestamp":"2000-01-01"}}'
        ),
    ],
)
def test_plugin_failure_has_actionable_error_without_output(lw_config, result):
    _, configure = lw_config
    api = configure()
    with patch("import_orchestrator.clients.oidc.subprocess.run", side_effect=[result]):
        with pytest.raises(RuntimeError, match="OIDC login failed|invalid or expired") as exc:
            api._session.prepare_request(requests.Request("GET", api._url("/apis")))
    assert "sensitive detail" not in str(exc.value)


def test_archive_plugin_uses_same_refreshable_oidc_auth(lw_config):
    _, configure = lw_config
    configure()
    client = KubeClient(
        "tenant", KFLUX_LW_P01_PROXY.api, KFLUX_LW_P01_PROXY.archive_api, ui_ns_base=KFLUX_LW_P01_PROXY.ui_ns_base
    )
    assert client._ka_api is not None
    assert client._api._session.auth is not None
    assert client._ka_api._session.auth is client._api._session.auth
