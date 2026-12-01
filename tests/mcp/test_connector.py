"""Exercise hosted MCP discovery and calls across the Timebox credential boundary."""

import os
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs

import httpx
from starlette.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "plugins/timebox"))
from server import create_server

PUBLIC = "https://mcp.example.test/mcp"
ISSUER = "https://identity.example.test/realm"


class HostedConnectorTests(unittest.TestCase):
    def setUp(self):
        environment = {
            "TIMEBOX_MCP_PUBLIC_URL": PUBLIC,
            "TIMEBOX_OAUTH_ISSUER": ISSUER,
            "TIMEBOX_OAUTH_INTROSPECTION_URL": ISSUER + "/introspect",
            "TIMEBOX_OAUTH_CLIENT_ID": "resource-server",
            "TIMEBOX_OAUTH_CLIENT_SECRET": "resource-credential",
            "TIMEBOX_OAUTH_OWNER_SUB": "owner-1",
            "TIMEBOX_API_URL": "https://api.example.test",
            "TIMEBOX_API_KEY": "backend-credential",
        }
        self.enterContext(patch.dict(os.environ, environment))
        self.claims = {
            "active": True,
            "token_type": "Bearer",
            "client_id": "connector",
            "scope": "timebox",
            "aud": [PUBLIC],
            "iss": ISSUER,
            "sub": "owner-1",
            "exp": int(time.time()) + 600,
        }
        self.backend_calls = []
        transport = httpx.MockTransport(self.handle_upstream)
        client = httpx.AsyncClient
        self.enterContext(
            patch("server.httpx.AsyncClient", side_effect=lambda **kw: client(transport=transport, **kw))
        )
        self.http = self.enterContext(
            TestClient(create_server(hosted=True).streamable_http_app(), base_url="https://mcp.example.test")
        )
        self.headers = {
            "Accept": "application/json, text/event-stream",
            "Authorization": "Bearer owner-token",
        }

    def handle_upstream(self, request):
        if request.url.host == "identity.example.test":
            self.assertEqual(str(request.url), ISSUER + "/introspect")
            self.assertTrue(request.headers["authorization"].startswith("Basic "))
            self.assertNotIn("x-api-key", request.headers)
            self.assertEqual(
                parse_qs(request.content.decode()),
                {"token": ["owner-token"], "token_type_hint": ["access_token"]},
            )
            return httpx.Response(200, json=self.claims)
        self.backend_calls.append(request)
        self.assertEqual(request.url.host, "api.example.test")
        self.assertEqual(request.headers["x-api-key"], "backend-credential")
        self.assertEqual(request.headers["x-timebox-protocol"], "activity-online-v1")
        self.assertNotIn("authorization", request.headers)
        return httpx.Response(200, json=[{"id": 4, "name": "Launch"}])

    def rpc(self, method, params, headers=None):
        return self.http.post(
            "/mcp",
            headers=self.headers if headers is None else headers,
            json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
        )

    def test_discovery_and_owner_tool_call(self):
        challenge = self.rpc("tools/list", {}, headers={})
        self.assertEqual(challenge.status_code, 401)
        metadata = "https://mcp.example.test/.well-known/oauth-protected-resource/mcp"
        self.assertIn(metadata, challenge.headers["www-authenticate"])
        resource = self.http.get(metadata).json()
        self.assertEqual(resource["resource"], PUBLIC)
        self.assertEqual(resource["authorization_servers"], [ISSUER])
        self.assertIn("timebox", resource["scopes_supported"])
        listing = self.rpc("tools/list", {}).json()["result"]["tools"]
        writes = [tool["name"] for tool in listing if not tool["annotations"]["readOnlyHint"]]
        self.assertEqual(writes, ["create_planned_block"])
        result = self.rpc("tools/call", {"name": "list_projects", "arguments": {}}).json()["result"]
        self.assertFalse(result["isError"])
        self.assertEqual(result["structuredContent"], {"projects": [{"id": 4, "name": "Launch"}]})

    def test_denied_tokens_never_reach_timebox(self):
        for claim, value, expected in (
            ("active", False, 401),
            ("sub", "another-owner", 401),
            ("iss", "different-issuer", 401),
            ("aud", "unrelated-api", 401),
            ("scope", "profile", 403),
            ("exp", 0, 401),
            ("token_type", "Refresh", 401),
        ):
            with self.subTest(claim=claim), patch.dict(self.claims, {claim: value}):
                response = self.rpc("tools/call", {"name": "list_projects", "arguments": {}})
                self.assertEqual(response.status_code, expected)
        self.assertEqual(self.backend_calls, [])
