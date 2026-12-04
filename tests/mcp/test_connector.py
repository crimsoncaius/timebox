"""Exercise hosted MCP discovery and calls across the Timebox credential boundary."""

import json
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
        self.backend_response = httpx.Response(200, json=[{"id": 4, "name": "Launch"}])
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
        return self.backend_response(request) if callable(self.backend_response) else self.backend_response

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
        catalog = {tool["name"]: tool for tool in listing}
        for name in (
            "get_trends",
            "get_chronicle",
            "get_habits",
            "get_time_goals",
            "preview_task_type_merge",
            "preview_recurrence",
        ):
            self.assertTrue(catalog[name]["annotations"]["readOnlyHint"], name)
        for name in (
            "create_planned_block",
            "complete_task",
            "change_tracking",
            "record_habit",
            "delete_project",
        ):
            self.assertFalse(catalog[name]["annotations"]["readOnlyHint"], name)
        self.assertFalse(catalog["record_habit"]["annotations"]["idempotentHint"])
        self.assertNotIn("merge_task_types", catalog)
        self.assertFalse(
            any(
                "quick_tracking" in name or "google_calendar" in name or "assistant_review" in name
                for name in catalog
            )
        )
        result = self.rpc("tools/call", {"name": "list_projects", "arguments": {}}).json()["result"]
        self.assertFalse(result["isError"])
        self.assertEqual(result["structuredContent"], {"projects": [{"id": 4, "name": "Launch"}]})

    def call(self, name, **arguments):
        return self.rpc("tools/call", {"name": name, "arguments": arguments}).json()["result"]

    def test_sparse_series_patch_and_week_defaults(self):
        self.backend_response = httpx.Response(200, json={"id": 7, "description": "private"})
        result = self.call(
            "update_recurring_series",
            series_id=7,
            changes={"end_date": None, "habit_checklist_item_ids": [3]},
        )
        self.assertEqual(result["structuredContent"], {"id": 7})
        req = self.backend_calls[-1]
        self.assertEqual((req.method, req.url.path), ("PATCH", "/recurring-templates/7"))
        self.assertEqual(json.loads(req.content), {"end_date": None, "habit_checklist_item_ids": [3]})
        self.call("get_habits")
        self.assertEqual(str(self.backend_calls[-1].url), "https://api.example.test/habits")

    def test_habit_targets_and_task_restore(self):
        self.backend_response = httpx.Response(200, json={"habits": []})
        self.call("record_habit", series_id=2, day="2026-12-01", tick=True)
        self.call("record_habit", series_id=2, item_id=4, day="2026-12-01", tick=False)
        self.assertEqual(
            [(r.method, r.url.path) for r in self.backend_calls],
            [("POST", "/habits/2/days/2026-12-01"), ("DELETE", "/habits/2/items/4/days/2026-12-01")],
        )
        self.backend_response = httpx.Response(204)
        self.assertEqual(self.call("restore_task", task_id=4)["structuredContent"], {"ok": True})

    def test_block_tools_require_a_local_planned_block(self):
        self.backend_response = httpx.Response(
            200,
            json={
                "time_blocks": [
                    {"id": 1, "lane": "actual"},
                    {"id": 2, "lane": "planned", "google_calendar": {"id": 3}},
                ]
            },
        )
        for name, args in (("delete_planned_block", {}), ("update_planned_block", {"changes": {"start_minute": 600}})):
            for block_id in (1, 2, 3):
                result = self.call(name, day="2026-12-01", block_id=block_id, **args)
                self.assertTrue(result["isError"])
                message = result["content"][0]["text"]
                self.assertIn("Edit it there" if block_id == 2 else "found on the specified day", message)
                self.assertEqual("Google Calendar" in message, block_id == 2)
        self.assertTrue(all(r.method == "GET" for r in self.backend_calls))

    def test_day_identifies_the_editor_for_each_planned_block(self):
        block = {"name": "Review", "task_type": {"name": "Work"}, "task_type_id": 3, "task": None,
                 "task_id": None, "start_at": "2026-12-01T08:00:00Z", "end_at": "2026-12-01T09:00:00Z"}
        self.backend_response = httpx.Response(200, json={
            "date": "2026-12-01", "meta": {}, "planned_minutes": 120, "actual_minutes": 60,
            "time_blocks": [{**block, "id": 1, "lane": "planned", "google_calendar": {"id": 7}},
                            {**block, "id": 2, "lane": "planned", "google_calendar": None}],
            "actual_blocks": [{"actual_block": {**block, "id": 3, "lane": "actual"}}],
        })
        day = self.call("get_day", day="2026-12-01")["structuredContent"]
        self.assertEqual([(b["source"], b["editable_in_timebox"]) for b in day["planned_blocks"]],
                         [("google_calendar", False), ("timebox", True)])
        self.assertNotIn("editable_in_timebox", day["actual_blocks"][0])

    def test_relative_planning_reads_and_writes_use_one_account_date_per_call(self):
        def response(request):
            if request.url.path == "/health":
                return httpx.Response(200, json={"today": "2026-12-31", "timezone": "Asia/Singapore"})
            if request.url.path == "/days/plan":
                return httpx.Response(200, json={"days": []})
            return httpx.Response(200, json={"date": "2026-12-30"})

        self.backend_response = response
        result = self.call("get_day_summary", day={"day_offset": -1})
        self.assertFalse(result["isError"])
        self.assertEqual(self.backend_calls[-1].url.path, "/days/2026-12-30/summary")

        self.backend_calls.clear()
        result = self.call("commit_plan", placements=[
            {"date": {"day_offset": 1}, "task_id": 1, "start_minute": 540, "end_minute": 600},
            {"date": {"day_offset": 1}, "task_id": 2, "start_minute": 600, "end_minute": 660},
            {"date": "2027-01-02", "task_id": 3, "start_minute": 540, "end_minute": 600},
        ])
        self.assertFalse(result["isError"])
        self.assertEqual([r.url.path for r in self.backend_calls], ["/health", "/days/plan"])
        self.assertEqual([p["date"] for p in json.loads(self.backend_calls[-1].content)["placements"]],
                         ["2027-01-01", "2027-01-01", "2027-01-02"])

    def test_record_actual_block_resolves_offsets_in_the_reporting_time_zone(self):
        snapshot = {"server_at": "2026-12-01T16:15:00Z", "reporting_timezone": "Asia/Singapore",
                    "current": None, "cursor": 0}

        def response(request):
            if request.method == "GET":
                return httpx.Response(200, json=snapshot)
            operation_id = json.loads(request.content)["operation_id"]
            return httpx.Response(200, json={**snapshot, "acknowledgement": {
                "operation_id": operation_id, "outcome": "applied",
            }})

        self.backend_response = response
        result = self.call("record_actual_block",
                           start_at={"day_offset": -1, "local_time": "07:00"},
                           end_at={"day_offset": -1, "local_time": "07:45"}, selection={"task_type_id": 7})
        self.assertFalse(result["isError"])
        self.assertEqual(json.loads(self.backend_calls[-1].content)["effective"],
                         {"mode": "range", "at": "2026-12-01T07:00:00+08:00", "end": "2026-12-01T07:45:00+08:00"})

        self.backend_calls.clear()
        snapshot.update(server_at="2026-11-02T17:00:00Z", reporting_timezone="America/New_York")
        result = self.call("record_actual_block",
                           start_at={"day_offset": -1, "local_time": "01:30"},
                           end_at={"day_offset": -1, "local_time": "02:30"}, selection={"task_type_id": 7})
        self.assertTrue(result["isError"])
        self.assertIn("explicit UTC offset", result["content"][0]["text"])
        self.assertEqual([r.method for r in self.backend_calls], ["GET"])

    def test_merge_preview_hands_off_to_timebox_and_mcp_cannot_commit(self):
        self.backend_response = httpx.Response(200, json={
            "source_name": "study", "target_name": "learning", "actual_block_count": 1, "preview_token": "test-token"})
        preview = self.call("preview_task_type_merge", source_id=1, target_id=2)["structuredContent"]
        self.assertNotIn("preview_token", preview)
        self.assertEqual(preview["actual_block_count"], 1)
        self.assertIn("Confirm merge", preview["next_step"])
        self.assertTrue(self.call("merge_task_types", source_id=1, target_id=2, preview_token="test-token")["isError"])
        self.assertEqual([r.url.path for r in self.backend_calls], ["/task-types/1/merge-preview"])

    def test_backfill_feedback_survives_transport(self):
        self.backend_response = httpx.Response(
            409, json={"detail": {"code": "backfill_confirmation_required", "past_tasks": 3}}
        )
        result = self.call(
            "create_recurring_series",
            title="Walk",
            rule={"mode": "scheduled", "frequency": "daily", "start_date": "2026-12-01"},
        )
        self.assertTrue(result["isError"])
        self.assertIn("backfill_confirmation_required", result["content"][0]["text"])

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
                response = self.rpc(
                    "tools/call",
                    {
                        "name": "delete_project",
                        "arguments": {"project_id": 4, "confirm_delete_project_and_tasks": True},
                    },
                )
                self.assertEqual(response.status_code, expected)
        self.assertEqual(self.backend_calls, [])
