"""Authenticate to the dedicated Lightwell proxy using its standard kubelogin configuration."""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime, timedelta

from requests import PreparedRequest
from requests.auth import AuthBase

from import_orchestrator.clusters import KFLUX_LW_P01_PROXY, KFLUX_LW_P01_UI

_GET_TOKEN = ["oidc-login", "get-token"]
_FLAGS = [
    f"--oidc-issuer-url={KFLUX_LW_P01_UI}/idp/",
    "--oidc-client-id=cli",
    "--oidc-extra-scope=email",
    "--oidc-extra-scope=profile",
    "--oidc-extra-scope=groups",
    "--oidc-extra-scope=offline_access",
]


def uses_lw_oidc(server: str, entry: object) -> bool:
    """Recognize the standard entry. Only built-in commands and arguments are executed."""
    if server.rstrip("/") != KFLUX_LW_P01_PROXY.api or not isinstance(entry, dict):
        return False
    args = entry.get("args")
    return (
        entry.get("command") == "kubectl"
        and not entry.get("env")
        and isinstance(args, list)
        and args[:2] == _GET_TOKEN
        and all(isinstance(arg, str) for arg in args)
        and sorted(args[2:]) == sorted(_FLAGS)
    )


class LightwellOIDC(AuthBase):
    """Attach the plugin's bearer token, refreshing it before expiration."""

    def __init__(self):
        self._token = ""
        self._expires: datetime | None = None

    def __call__(self, request: PreparedRequest) -> PreparedRequest:
        if self._expires is None or datetime.now(UTC) + timedelta(seconds=30) >= self._expires:
            self._refresh()
        request.headers["Authorization"] = f"Bearer {self._token}"
        return request

    def _refresh(self) -> None:
        try:
            result = subprocess.run(
                ["kubectl", *_GET_TOKEN, *_FLAGS],
                capture_output=True,
                check=True,
                timeout=180,
            )
        except (OSError, subprocess.SubprocessError):
            raise RuntimeError(
                "Lightwell OIDC login failed. Check 'kubectl oidc-login' and authenticate with "
                "'kubectl --context=proxy-kflux-lw-p01 auth whoami', or set $KONFLUX_TOKEN."
            ) from None
        try:
            status = json.loads(result.stdout)["status"]
            token = status["token"]
            if not isinstance(token, str) or not token:
                raise ValueError
            expiration = status.get("expirationTimestamp")
            expires = datetime.fromisoformat(expiration) if expiration is not None else None
            if expires is not None and (expires.tzinfo is None or expires <= datetime.now(UTC)):
                raise ValueError
        except (KeyError, ValueError, TypeError):
            raise RuntimeError("kubectl oidc-login returned invalid or expired credentials.") from None
        self._token = token
        self._expires = expires
