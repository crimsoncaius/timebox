import getpass
import io
import json
import runpy
import urllib.error
import urllib.request
import warnings
from pathlib import Path

import httpx
import pytest

release = runpy.run_path(str(Path(__file__).parents[2] / "scripts" / "verify-api-release.py"))
verify = release["verify"]
verify_accounts = release["verify_accounts"]


@pytest.mark.parametrize("enabled", [False, True])
def test_release_check_requires_activity_even_when_health_and_schema_pass(monkeypatch, enabled):
    paths = []

    def open_request(request, timeout):
        path = request.full_url.rsplit("/", 1)[-1]
        paths.append(path)
        if path == "activity" and not enabled:
            raise urllib.error.HTTPError(
                request.full_url,
                404,
                "Not Found",
                {},
                io.BytesIO(b'{"detail":"Activity Tracking requires database upgrade"}'),
            )
        body = {
            "health": {"status": "ok"},
            "ready": {"status": "ready"},
            "activity": {
                "protocol": "activity-online-v1",
                "records": [],
                "reporting_timezone": "Asia/Singapore",
            },
        }[path]
        return io.BytesIO(json.dumps(body).encode())

    monkeypatch.setattr(urllib.request, "urlopen", open_request)
    if enabled:
        verify("https://example.test")
    else:
        with pytest.raises(RuntimeError, match="requires database upgrade"):
            verify("https://example.test")
    assert paths == ["health", "ready", "activity"]


@pytest.mark.parametrize(
    "origin", ["http://example.test", "https://user@example.test", "https://example.test/path"]
)
def test_account_check_requires_https_origin(origin):
    with pytest.raises(ValueError, match="HTTPS origin"):
        verify_accounts(origin)


@pytest.mark.parametrize(
    ("case", "failure"),
    [
        ("discovery", None),
        ("owner", None),
        ("legacy", "expected HTTP 401"),
        ("issuer", "OAuth discovery"),
        ("redirect", "got 307"),
        ("echo", "private interactive terminal"),
        ("guest", "active administrator"),
        ("zone", "zones differ"),
        ("incompatible", "incompatible"),
    ],
)
def test_account_release_check(monkeypatch, capsys, case, failure):
    origin = "https://example.test"
    private_paths = []

    def respond(request):
        assert request.url.host == "example.test"
        assert request.headers.get("X-API-Key") != "real-key"
        path = request.url.path
        if "Authorization" in request.headers:
            assert request.headers["Authorization"] == "Bearer private-token"
            assert "X-API-Key" not in request.headers
            private_paths.append(path)
            if case == "redirect":
                return httpx.Response(307, headers={"Location": "https://other.test"})
            if path == "/account":
                return httpx.Response(
                    200, json={"admin": case != "guest", "status": "active", "timezone": "UTC"}
                )
            assert path == "/activity"
            return httpx.Response(
                200,
                json={
                    "protocol": "old" if case == "incompatible" else "activity-online-v1",
                    "records": ["private-record"],
                    "reporting_timezone": "Asia/Singapore" if case == "zone" else "UTC",
                },
            )
        if path in ("/health", "/ready"):
            return httpx.Response(200, json={"status": "ok"})
        if path == "/.well-known/oauth-authorization-server":
            return httpx.Response(
                200,
                json={
                    "issuer": "https://other.test" if case == "issuer" else origin,
                    "authorization_endpoint": origin + "/oauth/authorize",
                    "token_endpoint": origin + "/oauth/token",
                    "code_challenge_methods_supported": ["S256"],
                },
            )
        if path == "/.well-known/oauth-protected-resource/mcp":
            return httpx.Response(
                200, json={"resource": origin + "/mcp", "authorization_servers": [origin + "/"]}
            )
        if path == "/activity":
            assert request.headers["X-API-Key"] == "invalid-release-probe"
            if case == "legacy":
                return httpx.Response(200)
        if path == "/mcp":
            assert request.method == "POST"
        return httpx.Response(401, json={"detail": "private-error"})

    client = httpx.Client
    monkeypatch.setattr(
        httpx, "Client", lambda **options: client(transport=httpx.MockTransport(respond), **options)
    )
    monkeypatch.setenv("API_KEY", "real-key")
    if case in ("discovery", "legacy", "issuer"):
        monkeypatch.setattr(getpass, "getpass", lambda prompt: pytest.fail("Unexpected token prompt"))
    elif case == "echo":

        def unsafe_prompt(prompt):
            warnings.warn("Echo enabled", getpass.GetPassWarning, stacklevel=2)
            pytest.fail("Must not read a token with echo enabled")

        monkeypatch.setattr(getpass, "getpass", unsafe_prompt)
    else:
        monkeypatch.setattr(getpass, "getpass", lambda prompt: "private-token")
    if failure:
        with pytest.raises(RuntimeError, match=failure):
            verify_accounts(origin)
    else:
        verify_accounts(origin + "/", discovery_only=case == "discovery")
        assert private_paths == ([] if case == "discovery" else ["/account", "/activity"])
    captured = capsys.readouterr()
    assert "private-" not in captured.out + captured.err
