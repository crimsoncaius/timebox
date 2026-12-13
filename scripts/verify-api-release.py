"""Read-only release gate. Only legacy mode reads API_KEY."""

import argparse
import getpass
import json
import os
import sys
import urllib.error
import urllib.request
import warnings
from urllib.parse import urlsplit


def check_activity(body):
    if (
        body.get("protocol") != "activity-online-v1"
        or not body.get("reporting_timezone")
        or not isinstance(body.get("records"), list)
    ):
        raise RuntimeError("Activity snapshot is incompatible with this release")


def verify_accounts(base_url, *, discovery_only=False):
    import httpx

    origin = base_url.removesuffix("/")
    parsed = urlsplit(origin)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or origin != f"https://{parsed.netloc}"
    ):
        raise ValueError("Expected the HTTPS origin of the combined API and MCP host")
    with httpx.Client(base_url=origin, timeout=20, follow_redirects=False) as client:

        def request(path, *, expected=200, headers=None, method="GET"):
            try:
                response = client.request(method, path, headers=headers)
            except httpx.HTTPError:
                raise RuntimeError(f"{path}: connection failed") from None
            if response.status_code != expected:
                raise RuntimeError(
                    f"{path}: expected HTTP {expected}, got {response.status_code}"
                )
            if expected == 200:
                body = response.json()
                if not isinstance(body, dict):
                    raise RuntimeError(f"{path}: expected JSON object")
                return body

        for path in ("/health", "/ready"):
            if request(path).get("status") != "ok":
                raise RuntimeError(f"{path}: account server not ready")
        metadata = request("/.well-known/oauth-authorization-server")
        resource = request("/.well-known/oauth-protected-resource/mcp")
        if (
            metadata.get("issuer") != origin
            or metadata.get("authorization_endpoint") != origin + "/oauth/authorize"
            or metadata.get("token_endpoint") != origin + "/oauth/token"
            or metadata.get("code_challenge_methods_supported") != ["S256"]
            or resource.get("resource") != origin + "/mcp"
            or resource.get("authorization_servers") not in ([origin], [origin + "/"])
        ):
            raise RuntimeError("OAuth discovery does not match the combined host")
        request("/account", expected=401)
        request(
            "/activity", expected=401, headers={"X-API-Key": "invalid-release-probe"}
        )
        request("/mcp", expected=401, method="POST")
        print(
            "Account API ready; OAuth discovery and unauthenticated rejections verified"
        )
        if discovery_only:
            return

        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            try:
                token = getpass.getpass("Owner Google session access token: ").strip()
            except getpass.GetPassWarning:
                raise RuntimeError(
                    "Use a private interactive terminal for the session token"
                ) from None
        if not token or not token.isascii() or not token.isprintable():
            raise ValueError("Expected a session access token")
        headers = {
            "Authorization": "Bearer " + token,
            "X-Timebox-Protocol": "activity-online-v1",
        }
        account = request("/account", headers=headers)
        if account.get("admin") is not True or account.get("status") != "active":
            raise RuntimeError("Expected the active administrator")
        activity = request("/activity", headers=headers)
        check_activity(activity)
        if activity["reporting_timezone"] != account.get("timezone"):
            raise RuntimeError("Account and activity reporting zones differ")
        print("Active administrator and Activity snapshot verified")


def verify(base_url):
    headers = {"X-Timebox-Protocol": "activity-online-v1"}
    if os.environ.get("API_KEY"):
        headers["X-API-Key"] = os.environ["API_KEY"]
    for path in ("/health", "/ready", "/activity"):
        request = urllib.request.Request(base_url.rstrip("/") + path, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                body = json.load(response)
        except urllib.error.HTTPError as error:
            try:
                detail = json.load(error).get("detail", "Request rejected")
            except (ValueError, AttributeError):
                detail = "Request rejected"
            raise RuntimeError(f"{path}: HTTP {error.code}: {detail}") from None
        if path == "/health" and body.get("status") != "ok":
            raise RuntimeError("Health check failed")
        if path == "/ready" and body.get("status") != "ready":
            raise RuntimeError("Database readiness check failed")
        if path == "/activity":
            check_activity(body)
        print(f"{path}: ready")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base_url")
    parser.add_argument(
        "--mode", choices=("legacy", "discovery", "accounts"), default="legacy"
    )
    args = parser.parse_args()
    try:
        if args.mode == "legacy":
            verify(args.base_url)
        else:
            verify_accounts(args.base_url, discovery_only=args.mode == "discovery")
    except (RuntimeError, urllib.error.URLError, ValueError, EOFError) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
