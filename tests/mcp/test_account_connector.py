"""Account boundary tests with synthetic OAuth and planner responses."""

import base64
import hashlib
import json
import os
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import httpx
from starlette.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "plugins/timebox"))
from server import create_server

PUBLIC = "https://mcp.example.test/mcp"
API = "https://api.example.test"
ENV = {"TIMEBOX_MCP_PUBLIC_URL": PUBLIC, "TIMEBOX_API_URL": API, "TIMEBOX_API_KEY": "retired"}


def claims(owner):
    return {
        "iss": API,
        "aud": PUBLIC,
        "token": "tbm_" + owner,
        "client_id": "example",
        "sub": owner,
        "scope": "timebox" if owner == "alice" else "timebox timebox.write",
        "exp": int(time.time()) + 600,
    }


def upstream(handler):
    transport = httpx.MockTransport(handler)
    client = httpx.AsyncClient
    return patch(
        "server.httpx.AsyncClient", side_effect=lambda **kwargs: client(**(kwargs | {"transport": transport}))
    )


class AccountConnectorTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, ENV, clear=True))
        self.enterContext(upstream(self.respond))
        self.planner = []
        self.active = {"Bearer tba_alice": claims("alice"), "Bearer tba_bob": claims("bob")}
        self.http = self.enterContext(
            TestClient(create_server(hosted=True).streamable_http_app(), base_url="https://mcp.example.test")
        )

    def respond(self, request):
        self.assertNotIn("x-api-key", request.headers)
        self.assertEqual(request.url.host, "api.example.test")
        auth = request.headers["authorization"]
        if request.url.path == "/oauth/mcp/exchange":
            return httpx.Response(200, json=self.active[auth]) if auth in self.active else httpx.Response(401)
        self.assertEqual(request.headers["x-timebox-source"], "mcp")
        self.assertEqual(request.url.path, "/projects")
        self.planner.append((request.method, auth))
        project = {"id": 1, "name": auth.removeprefix("Bearer tbm_")}
        return httpx.Response(200, json=[project] if request.method == "GET" else project)

    def call(self, token, tool="list_projects", **arguments):
        return self.http.post(
            "/mcp",
            headers={"Accept": "application/json, text/event-stream", "Authorization": "Bearer " + token},
            json={
                "jsonrpc": "2.0",
                "method": "tools/call",
                "id": 1,
                "params": {"name": tool, "arguments": arguments},
            },
        )

    def test_account_and_scope_are_per_request(self):
        for owner in ("bob", "alice"):
            result = self.call("tba_" + owner).json()["result"]
            self.assertEqual(result["structuredContent"]["projects"][0]["name"], owner)
        denied = self.call("tba_alice", "create_project", name="Not allowed").json()["result"]
        self.assertTrue(denied["isError"])
        self.assertIn("Read-only", denied["content"][0]["text"])
        self.assertFalse(self.call("tba_bob", "create_project", name="Allowed").json()["result"]["isError"])
        self.assertEqual(
            self.planner, [("GET", "Bearer tbm_bob"), ("GET", "Bearer tbm_alice"), ("POST", "Bearer tbm_bob")]
        )
        del self.active["Bearer tba_bob"]
        self.assertEqual(self.call("tba_bob").status_code, 401)
        self.assertEqual(self.call("tba_alice").status_code, 200)

    def test_wrong_resource_or_credential_never_reaches_planner(self):
        for token in ("tbm_alice", "interactive", "retired"):
            self.assertEqual(self.call(token).status_code, 401)
        for key, value in (("aud", API), ("iss", PUBLIC), ("exp", 0), ("token", "interactive")):
            self.active["Bearer tba_alice"] = claims("alice") | {key: value}
            self.assertEqual(self.call("tba_alice").status_code, 401)
        self.assertEqual(self.planner, [])

    def test_local_http_also_challenges_and_discloses_the_issuer(self):
        origin = "http://127.0.0.1:8765"
        with TestClient(create_server(local_http=True).streamable_http_app(), base_url=origin) as http:
            challenge = http.post("/mcp")
            self.assertEqual(challenge.status_code, 401)
            metadata = origin + "/.well-known/oauth-protected-resource/mcp"
            self.assertIn(metadata, challenge.headers["www-authenticate"])
            doc = http.get(metadata).json()
            self.assertEqual(doc["resource"], origin + "/mcp")
            self.assertEqual([url.rstrip("/") for url in doc["authorization_servers"]], [API])

    def test_benchmark_is_explicit_and_loopback_only(self):
        os.environ.update(TIMEBOX_MCP_MODE="benchmark", TIMEBOX_MCP_BENCHMARK_TOKEN="synthetic")
        with self.assertRaises(ValueError):
            create_server(local_http=True)
        os.environ["TIMEBOX_API_URL"] = "http://127.0.0.1:8000"
        with self.assertRaises(ValueError):
            create_server(hosted=True)
        with self.assertRaises(ValueError):
            create_server()


class StdioTests(unittest.IsolatedAsyncioTestCase):
    async def test_first_call_uses_browser_pkce_not_a_key(self):
        self.enterContext(patch.dict(os.environ, ENV, clear=True))
        params = {}

        def browser(url):
            self.assertTrue(url.startswith(API + "/oauth/authorize?"))
            params.update(parse_qs(urlsplit(url).query))
            self.assertEqual(params["code_challenge_method"], ["S256"])
            self.assertEqual(params["scope"], ["timebox"])
            self.assertEqual(params["resource"], [PUBLIC])
            with httpx.Client(trust_env=False) as client:
                for state, status in (("wrong", 400), (params["state"][0], 200)):
                    response = client.get(
                        params["redirect_uri"][0], params={"code": "approved", "state": state}
                    )
                    self.assertEqual(response.status_code, status)
            return True

        def respond(request):
            self.assertNotIn("x-api-key", request.headers)
            if request.url.path == "/oauth/register":
                self.assertTrue(
                    json.loads(request.content)["redirect_uris"][0].startswith("http://127.0.0.1:")
                )
                return httpx.Response(201, json={"client_id": "example"})
            if request.url.path == "/oauth/token":
                form = parse_qs(request.content.decode())
                digest = hashlib.sha256(form["code_verifier"][0].encode()).digest()
                self.assertEqual(
                    params["code_challenge"], [base64.urlsafe_b64encode(digest).decode().rstrip("=")]
                )
                self.assertEqual(form["redirect_uri"], params["redirect_uri"])
                self.assertEqual(form["code"], ["approved"])
                self.assertEqual(form["resource"], [PUBLIC])
                return httpx.Response(200, json={"access_token": "tba_alice", "refresh_token": "tbr_alice"})
            if request.url.path == "/oauth/mcp/exchange":
                self.assertEqual(request.headers["authorization"], "Bearer tba_alice")
                return httpx.Response(200, json=claims("alice"))
            self.assertEqual(request.url.path, "/projects")
            self.assertEqual(request.headers["authorization"], "Bearer tbm_alice")
            return httpx.Response(200, json=[])

        self.enterContext(upstream(respond))
        opened = self.enterContext(patch("account_oauth.webbrowser.open", side_effect=browser))
        server = create_server()
        for _ in range(2):
            _, result = await server.call_tool("list_projects", {})
            self.assertEqual(result, {"projects": []})
        opened.assert_called_once()
