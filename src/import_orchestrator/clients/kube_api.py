"""Thin HTTP transport for Kubernetes API calls using requests."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests
import yaml

from import_orchestrator.clients.oidc import LightwellOIDC, uses_lw_oidc


@dataclass(frozen=True)
class KubeAuth:
    """Resolved cluster credentials."""

    server: str
    token: str
    ca_cert: str | None
    oidc: LightwellOIDC | None = None


def _entries(config: dict, kind: str, path: Path) -> dict[str, dict[str, Any]]:
    """Index kubeconfig entries by their names."""
    entries = config.get(f"{kind}s")
    if not isinstance(entries, list):
        raise RuntimeError(f"No '{kind}s' list found in kubeconfig '{path}'.")
    return {
        entry["name"]: entry[kind]
        for entry in entries
        if isinstance(entry, dict) and isinstance(entry.get("name"), str) and isinstance(entry.get(kind), dict)
    }


def _select_context(config: dict, cluster_api: str, path: Path) -> tuple[str, dict, dict]:
    """Prefer a matching current context, otherwise require a unique match."""
    clusters = _entries(config, "cluster", path)
    contexts = _entries(config, "context", path)
    matching = {}
    for name, context in contexts.items():
        cluster_name = context.get("cluster")
        if not isinstance(cluster_name, str):
            continue
        cluster = clusters.get(cluster_name, {})
        server = cluster.get("server")
        if isinstance(server, str) and server.rstrip("/") == cluster_api.rstrip("/"):
            matching[name] = (name, context, cluster)

    current = config.get("current-context")
    if isinstance(current, str) and current in matching:
        return matching[current]
    if len(matching) == 1:
        return next(iter(matching.values()))
    if matching:
        names = ", ".join(matching)
        raise RuntimeError(f"Multiple kubeconfig contexts match {cluster_api} in '{path}'. Select one of {names}.")
    raise RuntimeError(f"No kubeconfig context matches {cluster_api} in '{path}'. Configure one or set $KONFLUX_TOKEN.")


def resolve_auth(cluster_api: str) -> KubeAuth:
    """Resolve auth credentials from env vars or kubeconfig.

    Priority:
      1. KONFLUX_TOKEN env var + cluster_api arg  (CI mode)
      2. KUBECONFIG / ~/.kube/config              (local dev, static token or LW OIDC)
    """
    if token := os.getenv("KONFLUX_TOKEN"):
        return KubeAuth(server=cluster_api, token=token, ca_cert=None)

    raw_path = os.getenv("KUBECONFIG") or "~/.kube/config"
    kubeconfig_path = Path(raw_path).expanduser()
    if not kubeconfig_path.is_file():
        raise RuntimeError(
            f"Kubeconfig file not found at '{kubeconfig_path}'. Configure this cluster or set $KONFLUX_TOKEN."
        )

    try:
        with open(kubeconfig_path, encoding="utf-8") as f:
            config = yaml.safe_load(f)
    except OSError as e:
        raise RuntimeError(f"Cannot read kubeconfig at '{kubeconfig_path}': {e}") from e
    except yaml.YAMLError as e:
        raise RuntimeError(f"Failed to parse kubeconfig YAML from '{kubeconfig_path}': {e}") from e

    if not isinstance(config, dict):
        raise RuntimeError(f"Kubeconfig at '{kubeconfig_path}' is empty or invalid.")

    ctx_name, ctx, cluster = _select_context(config, cluster_api, kubeconfig_path)
    user_name = ctx.get("user")
    if not user_name or not isinstance(user_name, str):
        raise RuntimeError(f"Context '{ctx_name}' in '{kubeconfig_path}' does not specify a 'user'.")

    users = _entries(config, "user", kubeconfig_path)
    if user_name not in users:
        raise RuntimeError(f"User '{user_name}' not found in kubeconfig '{kubeconfig_path}'.")
    user = users[user_name]

    token = user.get("token", "")
    oidc = None
    if not token and uses_lw_oidc(cluster_api, user.get("exec")):
        oidc = LightwellOIDC()
        token = ""
    elif not token or not isinstance(token, str):
        if not token and "exec" in user:
            raise RuntimeError(
                f"Kubeconfig user '{user_name}' has an unsupported 'exec' configuration in '{kubeconfig_path}'. "
                "For the Lightwell proxy, use the standard 'kubectl oidc-login get-token' command with the "
                "downloaded arguments and no custom environment variables, or set $KONFLUX_TOKEN "
                "for the selected cluster."
            )
        raise RuntimeError(
            f"Kubeconfig user '{user_name}' has no 'token' field in '{kubeconfig_path}'. "
            "Use the standard Lightwell OIDC login configuration or set $KONFLUX_TOKEN for the selected cluster."
        )

    ca_cert = cluster.get("certificate-authority")
    if ca_cert and isinstance(ca_cert, str):
        ca_path = Path(ca_cert)
        if not ca_path.is_absolute():
            ca_cert = str((kubeconfig_path.parent / ca_path).resolve())

    return KubeAuth(
        server=cluster_api.rstrip("/"),
        token=token,
        ca_cert=ca_cert,
        oidc=oidc,
    )


class KubeAPI:
    """Low-level HTTP client for Kubernetes API calls."""

    _DEFAULT_TIMEOUT = 30

    def __init__(self, auth: KubeAuth, timeout: int = _DEFAULT_TIMEOUT):
        self._auth = auth
        self._timeout = timeout
        self._session = requests.Session()
        if auth.oidc is not None:
            self._session.auth = auth.oidc
        else:
            self._session.headers["Authorization"] = f"Bearer {auth.token}"
        self._session.headers["Accept"] = "application/json"
        if auth.ca_cert:
            self._session.verify = auth.ca_cert

    def _url(self, api_path: str) -> str:
        return f"{self._auth.server}{api_path}"

    def get(self, api_path: str) -> dict:
        resp = self._session.get(self._url(api_path), timeout=self._timeout)
        resp.raise_for_status()
        return resp.json()

    def get_text(self, api_path: str, **params) -> str:
        """GET an endpoint that returns a plain-text body (e.g. pod logs)."""
        resp = self._session.get(self._url(api_path), params=params, timeout=self._timeout)
        resp.raise_for_status()
        return resp.text

    def list(self, api_path: str, **params) -> dict:
        resp = self._session.get(self._url(api_path), params=params, timeout=self._timeout)
        resp.raise_for_status()
        return resp.json()

    def create(self, api_path: str, body: dict) -> dict:
        resp = self._session.post(self._url(api_path), json=body, timeout=self._timeout)
        resp.raise_for_status()
        return resp.json()

    def delete(self, api_path: str) -> None:
        """DELETE a single object by its resource path.

        The response body (a Kubernetes ``Status``) is not parsed: callers only
        care that the delete was accepted, and a non-JSON body would otherwise
        raise ``JSONDecodeError``.
        """
        resp = self._session.delete(self._url(api_path), timeout=self._timeout)
        resp.raise_for_status()
