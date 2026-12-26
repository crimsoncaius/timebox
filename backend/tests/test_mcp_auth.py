import base64
import hashlib
import os
import secrets
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app import multi_user
from app.api.routes import account_controls, mcp_auth
from app.core.config import get_settings
from app.core.time import utc_now
from app.db.session import get_engine
from app.models.account import Account
from app.models.activity import ActivityState
from app.models.mcp import MCPGrant
from app.services import accounts
from app.services.accounts import AccessDenied, GoogleIdentity

RESOURCE = "https://mcp.example.test/mcp"
CALLBACK = "https://client.example.test/return"
ALICE = {"Authorization": "Bearer alice"}
BOB = {"Authorization": "Bearer bob"}


def bearer(token):
    return {
        "Authorization": "Bearer " + token,
        "X-Timebox-Source": "mcp",
        "X-Timebox-Protocol": "activity-online-v1",
    }


def configure(monkeypatch, identities, *, shared_host=False):
    def authenticate(token, **kwargs):
        if token not in identities:
            raise AccessDenied
        return identities[token]

    monkeypatch.setattr(multi_user, "authenticate_google", authenticate)
    monkeypatch.setattr(get_settings(), "supabase_url", "https://auth.example.test")
    monkeypatch.setattr(get_settings(), "supabase_publishable_key", "test")
    monkeypatch.setenv("TIMEBOX_OAUTH_ISSUER", "https://api.example.test")
    monkeypatch.setenv("TIMEBOX_MCP_PUBLIC_URL", RESOURCE)
    monkeypatch.setenv("TIMEBOX_MCP_CONSENT_URL", "https://app.example.test/")
    monkeypatch.setenv("TIMEBOX_MCP_REDIRECT_URIS", CALLBACK)
    app = multi_user.create_app(review=True)
    if shared_host:
        from scripts.host_accounts import attach_connector

        monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "plugins/timebox"))
        return TestClient(attach_connector(app), base_url="https://api.example.test")
    return TestClient(app)


@pytest.fixture
def api(monkeypatch):
    profiles = {}
    with Session(get_engine()) as db, db.begin():
        for name in ("alice", "bob"):
            identity = GoogleIdentity(uuid4(), name, name + "@example.test", utc_now())
            profiles[name] = identity
            db.add(
                Account(
                    supabase_id=identity.supabase_id,
                    google_subject=name,
                    email=identity.email,
                    created_at=utc_now(),
                )
            )
        db.add(ActivityState(id=1, enabled=True, cursor=1))
    profiles["old"] = replace(profiles["alice"], authenticated_at=utc_now() - timedelta(minutes=16))
    monkeypatch.setattr(multi_user, "isolated_database", lambda: True)
    monkeypatch.setattr(accounts, "bind_planner", lambda connection, owner: None)
    with configure(monkeypatch, profiles) as client:
        yield client


def registration(api, redirect=CALLBACK):
    response = api.post("/oauth/register", json={"client_name": "Example", "redirect_uris": [redirect]})
    assert response.status_code == 201
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    return verifier, dict(
        client_id=response.json()["client_id"],
        redirect_uri=redirect,
        response_type="code",
        state="check & return",
        code_challenge_method="S256",
        code_challenge=challenge,
        resource=RESOURCE,
    )


def review(api, params, user=ALICE):
    response = api.get("/oauth/authorize", params=params, follow_redirects=False)
    assert response.status_code == 302
    location = response.headers["location"]
    assert location.startswith("https://app.example.test/?mcp=")
    path = "/account/mcp/consent/" + location.split("=")[1]
    assert api.get(path, headers=user).json() == {
        "client": "Example",
        "redirect_uri": params["redirect_uri"],
        "write_requested": "timebox.write" in params.get("scope", ""),
    }
    return path


def approve(api, path, verifier, params, user=ALICE, write=False):
    result = api.post(path, headers=user, json={"approve": True, "write": write})
    assert result.status_code == 200
    redirect = result.json()["redirect_url"]
    assert redirect.startswith(params["redirect_uri"] + "?")
    query = parse_qs(urlsplit(redirect).query)
    assert query["state"] == [params["state"]]
    return dict(
        grant_type="authorization_code",
        code=query["code"][0],
        code_verifier=verifier,
        client_id=params["client_id"],
        redirect_uri=params["redirect_uri"],
        resource=RESOURCE,
    )


def issue(api, user=ALICE, write=False, redirect=CALLBACK):
    verifier, params = registration(api, redirect)
    params["scope"] = "timebox timebox.write"
    data = approve(api, review(api, params, user), verifier, params, user, write)
    response = api.post("/oauth/token", data=data).raise_for_status()
    tokens = response.json()
    assert tokens["scope"] == ("timebox timebox.write" if write else "timebox")
    grant = api.post("/oauth/mcp/exchange", headers=bearer(tokens["access_token"])).raise_for_status().json()
    assert grant["aud"] == RESOURCE and grant["scope"] == tokens["scope"]
    return bearer(grant["token"]), tokens, params["client_id"]


def test_registration_consent_and_pkce_are_bound(api):
    metadata = api.get("/.well-known/oauth-authorization-server").json()
    assert metadata["code_challenge_methods_supported"] == ["S256"]
    for url in [
        "https://example.test",
        "http://localhost.bad.test:9876/callback",
        "http://localhost:1@other.test:2",
    ]:
        assert api.post("/oauth/register", json={"redirect_uris": [url]}).status_code == 400
    verifier, params = registration(api, "http://127.0.0.1:8765/callback")
    for invalid in (
        {"resource": "https://other.test/mcp"},
        {"code_challenge_method": "plain"},
        {"redirect_uri": CALLBACK},
        {"scope": "timebox admin"},
    ):
        assert api.get("/oauth/authorize", params=params | invalid).status_code == 400
    path = review(api, params)
    assert api.get(path, headers=BOB).status_code == 404
    assert api.post(path, headers=BOB, json={"approve": True}).status_code == 404
    assert api.post(path, headers=bearer("old"), json={"approve": True}).status_code == 428
    assert api.post(path, headers=ALICE, json={"approve": True, "write": True}).status_code == 403
    data = approve(api, path, verifier, params)
    assert api.post(path, headers=ALICE, json={"approve": True}).status_code == 404
    for invalid in (
        {"client_id": str(uuid4())},
        {"resource": "other"},
        {"code_verifier": "x" * 54},
        {"redirect_uri": CALLBACK},
    ):
        assert api.post("/oauth/token", data=data | invalid).status_code == 400
    result = api.post("/oauth/token", data=data)
    assert result.json()["scope"] == "timebox" and result.headers["cache-control"] == "no-store"
    assert api.post("/oauth/token", data=data).status_code == 400
    denied = api.post(review(api, params), headers=ALICE, json={"approve": False}).json()
    assert "error=access_denied" in denied["redirect_url"] and "code=" not in denied["redirect_url"]


def test_grant_scope_and_immediate_independent_revocation(api):
    read, tokens, client_id = issue(api)
    write, _, _ = issue(api, write=True)
    assert api.get("/task-types/clarifications", headers=read).status_code == 200
    for grant in (read, write):
        assert api.get("/task-types/1/delete-preview", headers=grant).status_code == 403
        assert api.delete("/task-types/1", headers=grant).status_code == 403
    assert api.post("/activity/workouts", headers=read, json={}).status_code == 403
    answer = {"name": "Tennis", "task_type_id": None}
    assert api.put("/task-types/clarifications", headers=read, json=answer).status_code == 403
    assert api.put("/task-types/clarifications", headers=write, json=answer).status_code == 409
    assert api.get("/projects", headers=read).status_code == 200
    assert api.post("/projects", headers=read, json={"name": "No"}).status_code == 403
    assert api.post("/projects", headers=write, json={"name": "Yes"}).status_code == 201
    assert api.get("/projects", headers=bearer(tokens["access_token"])).status_code == 401
    assert api.get("/projects", headers={"X-API-Key": "retired"}).status_code == 401
    assert api.post("/oauth/mcp/exchange", headers=ALICE).status_code == 401
    for path in ("/admin/accounts", "/account/export", "/account/grants", "/account", "/change-history"):
        assert api.get(path, headers=write).status_code == 403, path
    for path in (
        "/auth/session",
        "/account/delete",
        "/google-calendar/connect",
        "/actual-blocks",
        "/activity/commands",
    ):
        assert api.post(path, headers=write, json={}).status_code == 403, path
    now = utc_now().isoformat()
    body = dict(
        operation_id=str(uuid4()),
        device_id="timebox-mcp",
        sequence=1,
        base_cursor=0,
        calibration={"server_at": now, "offset_ms": 0},
        action_at=now,
        kind="start",
        effective={"mode": "instant", "at": now},
    )
    assert api.post("/mcp/activity/commands", headers=write, json=body).status_code == 409
    assert (
        api.post("/mcp/activity/commands", headers=write, json=body | {"kind": "check_in"}).status_code == 403
    )
    grants = api.get("/account/grants", headers=ALICE).json()
    assert len(grants) == 2 and grants[0]["permissions"] == ["read", "write"]
    assert set(grants[1]) == {"id", "client", "created_at", "permissions", "assistant_id", "write_paused"}
    assert grants[1]["permissions"] == ["read"] and grants[1]["client"] == "Example"
    path = "/account/grants/" + grants[1]["id"]
    assert api.get("/account/grants", headers=BOB).json() == []
    assert api.delete(path, headers=BOB).status_code == 404
    assert api.delete(path, headers=bearer("old")).status_code == 428
    assert api.delete(path, headers=ALICE).status_code == 204
    assert api.get("/projects", headers=read).status_code == 401
    assert api.post("/oauth/mcp/exchange", headers=bearer(tokens["access_token"])).status_code == 401
    assert (
        api.post(
            "/oauth/token",
            data=dict(
                grant_type="refresh_token",
                client_id=client_id,
                refresh_token=tokens["refresh_token"],
                resource=RESOURCE,
            ),
        ).status_code
        == 400
    )
    assert api.post("/account/sign-out-all", headers=ALICE).status_code == 200
    assert api.get("/projects", headers=write).status_code == 200


def test_refresh_is_rotated_and_cannot_elevate_or_retarget(api):
    read, tokens, client_id = issue(api)
    data = dict(
        grant_type="refresh_token",
        client_id=client_id,
        refresh_token=tokens["refresh_token"],
        resource=RESOURCE,
    )
    for invalid in ({"scope": "timebox timebox.write"}, {"resource": "other"}, {"client_id": str(uuid4())}):
        assert api.post("/oauth/token", data=data | invalid).status_code == 400
    renewed = api.post("/oauth/token", data=data).raise_for_status().json()
    assert api.post("/oauth/token", data=data).status_code == 400
    assert api.get("/projects", headers=read).status_code == 401
    access = bearer(renewed["access_token"])
    assert api.post("/oauth/mcp/exchange", headers=access).status_code == 200
    assert (
        api.post(
            "/oauth/revoke", data={"token": renewed["refresh_token"], "client_id": client_id}
        ).status_code
        == 200
    )
    assert api.post("/oauth/mcp/exchange", headers=access).status_code == 401


def test_logout_between_identity_check_and_grant_mutation(api):
    read, _, _ = issue(api)
    grant_id = api.get("/account/grants", headers=ALICE).json()[0]["id"]
    _, params = registration(api)
    path = review(api, params)
    with Session(get_engine()) as db:
        owner = db.scalar(select(Account.id).where(Account.google_subject == "alice"))
    api.app.dependency_overrides[multi_user.recent_owner] = lambda: owner
    assert api.post("/account/sign-out-all", headers=ALICE).status_code == 200
    assert api.post(path, headers=ALICE, json={"approve": True}).status_code == 403
    assert api.delete("/account/grants/" + grant_id, headers=ALICE).status_code == 403
    assert api.get("/projects", headers=read).status_code == 200
    with Session(get_engine()) as db:
        assert [str(key) for key in db.scalars(select(MCPGrant.id))] == [grant_id]


def test_activity_add_requires_current_cursor_and_an_empty_interval(api):
    write, _, _ = issue(api, write=True)
    snapshot = api.get("/activity", headers=write).raise_for_status().json()
    now = utc_now()
    body = {
        "operation_id": str(uuid4()),
        "device_id": "timebox-mcp",
        "kind": "add",
        "sequence": snapshot["cursor"] + 1,
        "base_cursor": snapshot["cursor"],
        "calibration": {"server_at": snapshot["server_at"], "offset_ms": 0},
        "action_at": snapshot["server_at"],
        "effective": {
            "mode": "range",
            "at": (now - timedelta(minutes=10)).isoformat(),
            "end": (now - timedelta(minutes=5)).isoformat(),
        },
    }
    path = "/mcp/activity/commands"
    saved = api.post(path, headers=write, json=body).raise_for_status().json()
    assert saved["acknowledgement"]["outcome"] == "applied"
    body["operation_id"] = str(uuid4())
    assert api.post(path, headers=write, json=body).status_code == 409
    body.update(base_cursor=saved["cursor"], sequence=saved["cursor"] + 1)
    assert (
        api.post(path, headers=write, json=body | {"target_id": saved["records"][0]["id"]}).status_code == 403
    )
    assert api.post(path, headers=write, json=body).status_code == 422
    assert api.get("/activity", headers=write).json()["records"] == saved["records"]


@pytest.mark.skipif(os.getenv("TIMEBOX_MCP_POSTGRES") != "1", reason="requires disposable Docker Postgres")
def test_shared_host_exchanges_tokens_and_routes_tools_under_rls(monkeypatch):
    pytest.importorskip("mcp")
    from scripts.dev_accounts import disposable_database, fixture_profiles, prepare_database

    monkeypatch.setenv("TIMEBOX_MCP_MODE", "accounts")
    monkeypatch.setenv("TIMEBOX_ADMIN_ACCOUNT_ID", "")
    profiles = fixture_profiles()
    with disposable_database() as (admin, runtime):
        prepare_database(admin, runtime, profiles)
        profiles = {key: replace(value, authenticated_at=utc_now()) for key, value in profiles.items()}
        for module in (multi_user, mcp_auth, account_controls):
            monkeypatch.setattr(module, "get_engine", lambda: runtime)
        with pytest.raises(ValueError, match="API origin"):
            configure(monkeypatch, profiles, shared_host=True)
        monkeypatch.setitem(globals(), "RESOURCE", "https://api.example.test/mcp")
        with configure(monkeypatch, profiles, shared_host=True) as client:
            assert client.get("/ready").status_code == 200
            assert client.post("/mcp").status_code == 401
            metadata = client.get("/.well-known/oauth-protected-resource/mcp").json()
            assert metadata["resource"] == RESOURCE
            assert (
                client.get("/.well-known/oauth-authorization-server").json()["issuer"]
                == "https://api.example.test"
            )
            _, writer, _ = issue(client, ALICE, write=True)
            _, reader, _ = issue(client, BOB)

            def call(tokens, tool, **arguments):
                return client.post(
                    "/mcp",
                    headers={
                        "Authorization": "Bearer " + tokens["access_token"],
                        "Accept": "application/json, text/event-stream",
                    },
                    json={
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "tools/call",
                        "params": {"name": tool, "arguments": arguments},
                    },
                )

            assert not call(writer, "create_project", name="Shared host test").json()["result"]["isError"]
            assert "Shared host test" in call(writer, "list_projects").text
            assert "Shared host test" not in call(reader, "list_projects").text
            assert "Read-only" in call(reader, "create_project", name="Not allowed").text

            today = call(writer, "get_habits").json()["result"]["structuredContent"]["today"]
            active = call(writer, "create_task", title="Call pool", fields={
                "status": "in_progress", "task_type_id": None,
            }).json()["result"]["structuredContent"]
            assert active["ready_to_plan"]
            task_id = active["id"]
            trashed = call(writer, "trash_task", task_id=task_id).json()["result"]["structuredContent"]
            detail = call(writer, "get_task", task_id=task_id).json()["result"]["structuredContent"]
            trash = call(writer, "list_tasks", state="trash").json()["result"]["structuredContent"]["tasks"]
            for snapshot in (trashed, detail, next(t for t in trash if t["id"] == task_id)):
                assert snapshot["deleted_at"] and not snapshot["ready_to_plan"]
            booking = dict(day=today, task_id=task_id, start_minute=300, end_minute=340)
            assert call(writer, "create_planned_block", **booking).json()["result"]["isError"]
            assert not call(writer, "restore_task", task_id=task_id).json()["result"]["isError"]
            restored = call(writer, "get_task", task_id=task_id).json()["result"]["structuredContent"]
            assert restored["ready_to_plan"] and restored["status"] == "in_progress"
            assert not call(writer, "create_planned_block", **booking).json()["result"]["isError"]

            series = call(
                writer, "create_recurring_series", title="Practice",
                rule={"mode": "scheduled", "frequency": "daily", "start_date": today},
                options={"track_as_habit": True, "task_type_id": None, "checklist_titles": ["Stretch"]},
            ).json()["result"]["structuredContent"]
            tick = {"series_id": series["id"], "day": today, "tick": True}
            assert "Read-only" in call(reader, "record_habit", **tick).text
            item = series["checklist_items"][0]["id"]
            assert not call(writer, "record_habit", **tick, item_id=item).json()["result"]["isError"]
            edited = call(
                writer, "update_recurring_series", series_id=series["id"], changes={"track_as_habit": False},
            )
            assert not edited.json()["result"]["isError"]
            for command in (tick, {**tick, "item_id": item, "tick": False}):
                refused = call(writer, "record_habit", **command).json()["result"]
                assert refused["isError"] and "Refresh Habits" in refused["content"][0]["text"]
            saved = call(writer, "get_task", task_id=series["current_tasks"][0]["id"])
            task = saved.json()["result"]["structuredContent"]
            assert task["status"] == "open" and task["subtasks"][0]["checked"]

            quota = call(
                writer, "create_recurring_series", title="Training",
                rule={"mode": "quota", "frequency": "weekly", "quota_count": 2, "start_date": today},
                options={"track_as_habit": True, "task_type_id": None},
            ).json()["result"]["structuredContent"]
            for changes in (
                {"checklist_titles": ["Journal", "Stretch"]},
                {"track_as_habit": False, "habit_checklist_item_ids": [item]},
            ):
                refused = call(
                    writer, "update_recurring_series", series_id=quota["id"], changes=changes,
                ).json()["result"]
                assert refused["isError"] and "Checklist Items require a scheduled" in refused["content"][0]["text"]
            saved_quota = call(writer, "get_recurring_series", series_id=quota["id"])
            assert saved_quota.json()["result"]["structuredContent"] == quota
            habits = call(writer, "get_habits").json()["result"]["structuredContent"]["habits"]
            tracked = next(row for row in habits if row["template_id"] == quota["id"])
            assert tracked["tracked"] and tracked["items"] == []

            grant = client.get("/account/grants", headers=ALICE).json()[0]
            assert client.delete("/account/grants/" + grant["id"], headers=ALICE).status_code == 204
            assert call(writer, "list_projects").status_code == 401
            assert not call(reader, "list_projects").json()["result"]["isError"]


@pytest.mark.skipif(os.getenv("TIMEBOX_MCP_POSTGRES") != "1", reason="requires disposable Docker Postgres")
def test_postgres_grants_follow_planner_rls_and_never_revive(monkeypatch):
    from scripts.dev_accounts import disposable_database, fixture_profiles, prepare_database

    monkeypatch.setattr(get_settings(), "database_url", "sqlite:///:memory:")
    monkeypatch.setenv("TIMEBOX_ADMIN_ACCOUNT_ID", "")
    profiles = fixture_profiles()
    with disposable_database() as (admin, runtime):
        prepare_database(admin, runtime, profiles)
        profiles = {key: replace(value, authenticated_at=utc_now()) for key, value in profiles.items()}
        for module in (multi_user, mcp_auth, account_controls):
            monkeypatch.setattr(module, "get_engine", lambda: runtime)
        with configure(monkeypatch, profiles) as client:
            alice, _, _ = issue(client, ALICE, write=True)
            assert (
                client.post("/projects", headers=alice, json={"name": "Alice's project"}).status_code == 201
            )
            from concurrent.futures import Future

            from app.services import task_type_inference as inference

            pending = []

            def submit(fn, *args):
                pending.append(lambda: fn(*args))
                done = Future()
                done.set_result(None)
                return done

            monkeypatch.setattr(inference._pool, "submit", submit)
            enable = dict(operation_id=str(uuid4()), revision=0, action="configure",
                          settings=dict(enabled=True, create_type="fitness/gym"))
            assert client.get("/activity/workouts", headers=alice).status_code == 403
            assert client.post("/activity/workouts", headers=alice, json=enable).status_code == 403
            for account in (ALICE, BOB):
                client.post("/activity/workouts", headers=account, json=enable).raise_for_status()
            custom = dict(operation_id=str(uuid4()), revision=1, action="create",
                          custom=dict(name="Private curl", equipment="Cable", mode="total"))
            for _ in range(2):
                saved = client.post("/activity/workouts", headers=alice, json=custom).raise_for_status().json()
                assert saved["revision"] == 2
            category = client.post("/task-types", headers=alice, json={"name": "Exercise"}).raise_for_status().json()
            monkeypatch.setattr(inference, "classify", lambda *_: (category["id"], []))
            task = client.post("/tasks", headers=alice, json={"title": "Run"}).raise_for_status().json()
            pending.pop()()
            task_path = f"/tasks/{task['id']}"
            assert client.get(task_path, headers=alice).json()["task_type_id"] == category["id"]
            with admin.connect() as connection:
                bob = connection.scalar(
                    select(Account.id).where(Account.google_subject == profiles["bob"].subject)
                )
            for status in ("suspended", "pending_deletion"):
                reader, _, _ = issue(client, BOB)
                assert (
                    "Alice's project" not in client.get("/projects", headers=reader).raise_for_status().text
                )
                assert "Private curl" not in client.get("/activity/workouts", headers=reader).raise_for_status().text
                assert client.get(task_path, headers=reader).status_code == 404
                verifier, params = registration(client)
                path = review(client, params, BOB)
                code = approve(client, review(client, params, BOB), verifier, params, BOB)
                for value in (status, "active"):
                    with runtime.begin() as connection:
                        connection.execute(update(Account).where(Account.id == bob).values(status=value))
                    assert client.get("/projects", headers=reader).status_code == 401
                assert client.post(path, headers=BOB, json={"approve": True}).status_code == 404
                assert client.post("/oauth/token", data=code).status_code == 400
                assert client.get("/account/grants", headers=BOB).json() == []
                assert "Alice's project" in client.get("/projects", headers=alice).raise_for_status().text


def test_assistant_controls_preserve_consent_and_account_boundaries(api):
    reader, _, _ = issue(api)
    path = "/account/assistants/" + api.get("/account/grants", headers=ALICE).json()[0]["assistant_id"]
    enable = {"allow_changes": True}
    assert api.patch(path, headers=ALICE, json=enable).status_code == 409
    writer, _, _ = issue(api, write=True)
    grants = api.get("/account/grants", headers=ALICE).json()
    assert grants[0]["assistant_id"] == grants[1]["assistant_id"]
    assert api.delete(path, headers=BOB).status_code == 404
    assert api.patch(path, headers=bearer("old"), json=enable).status_code == 428
    assert api.patch(path, headers=ALICE, json={"allow_changes": False}).status_code == 204
    assert api.get("/projects", headers=writer).status_code == 200
    assert api.post("/projects", headers=writer, json={"name": "Blocked"}).status_code == 403
    assert api.get("/account/grants", headers=ALICE).json()[0]["write_paused"]
    assert api.patch(path, headers=ALICE, json=enable).status_code == 204
    assert api.post("/projects", headers=reader, json={"name": "Still blocked"}).status_code == 403
    assert api.post("/projects", headers=writer, json={"name": "Allowed"}).status_code == 201
    assert api.delete(path, headers=ALICE).status_code == 204
    for headers in (reader, writer):
        assert api.get("/projects", headers=headers).status_code == 401


def test_equal_names_do_not_merge_local_registrations_or_hosted_clients(api):
    hosted, _, _ = issue(api)
    local, _, _ = issue(api, redirect="http://localhost:4567/callback")
    other, _, _ = issue(api, redirect="http://localhost:4567/callback")
    grants = api.get("/account/grants", headers=ALICE).json()
    assert len({grant["assistant_id"] for grant in grants}) == 3
    path = "/account/assistants/" + grants[0]["assistant_id"]
    assert api.delete(path, headers=ALICE).status_code == 204
    assert api.get("/projects", headers=other).status_code == 401
    for headers in (hosted, local):
        assert api.get("/projects", headers=headers).status_code == 200


def test_disconnect_removes_only_the_listed_connections(api):
    first, _, _ = issue(api)
    second, _, _ = issue(api, write=True)
    listed = api.get("/account/grants", headers=ALICE).json()
    path = "/account/assistants/" + listed[0]["assistant_id"]
    shown = {"grant": [grant["id"] for grant in listed]}
    # Another client connects, and one more is still exchanging its code, after the list was shown.
    added, _, _ = issue(api, write=True)
    verifier, params = registration(api)
    code = approve(api, review(api, params), verifier, params)
    # Bob has the same assistant. Neither owner can name the other's connections.
    bob, _, _ = issue(api, BOB)
    bobs = {"grant": [grant["id"] for grant in api.get("/account/grants", headers=BOB).json()]}
    assert api.delete(path, headers=BOB, params=shown).status_code == 404
    assert api.delete(path, headers=ALICE, params=bobs).status_code == 404
    assert api.delete(path, headers=bearer("old"), params=shown).status_code == 428
    assert api.delete(path, headers=ALICE, params={"grant": "invalid"}).status_code == 422
    for headers in (first, second, added, bob):
        assert api.get("/projects", headers=headers).status_code == 200

    # A listed connection that is already gone does not block removing the others.
    assert api.delete("/account/grants/" + listed[0]["id"], headers=ALICE).status_code == 204
    assert api.delete(path, headers=ALICE, params=shown).status_code == 204
    for headers in (first, second):
        assert api.get("/projects", headers=headers).status_code == 401
    assert api.post("/projects", headers=added, json={"name": "Still connected"}).status_code == 201
    assert api.get("/projects", headers=bob).status_code == 200
    assert api.post("/oauth/token", data=code).status_code == 200

    # Every listed connection is gone. The stale confirmation must leave the replacements alone.
    assert api.delete(path, headers=ALICE, params=shown).status_code == 404
    remaining = api.get("/account/grants", headers=ALICE).json()
    assert len(remaining) == 2 and not {grant["id"] for grant in remaining} & set(shown["grant"])
    assert api.get("/projects", headers=added).status_code == 200
