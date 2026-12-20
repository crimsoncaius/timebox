"""Exercise Assistant and Quick Tracking against the disposable cutover database."""

import asyncio
import logging
from contextlib import contextmanager
from unittest.mock import patch
from uuid import uuid4

import httpx
import sqlalchemy as sa
from fastapi.testclient import TestClient

from app.api.routes import assistant
from app.core.config import get_settings
from app.core.time import utc_now
from app.db.session import get_engine
from app.models.account import Account
from app.models.activity import ActivityState
from app.models.assistant import AssistantAttempt, QuickTrackingDiagnostic
from app.models.google_calendar import GoogleCalendarConnection
from app.multi_user import create_app, google_identity, maintain_accounts
from app.services import (
    assistant_calendar,
    assistant_changes,
    assistant_domain_proposals,
    assistant_storage,
    quick_tracking,
)
from app.services.account_context import current_owner
from app.services.accounts import GoogleIdentity, planner_session
from app.services.assistant_db import maintain_assistants
from app.services.assistant_task_intents import ProposeTaskChangesArgs
from app.services.assistant_task_operations import propose
from app.services.assistant_tasks import ReadTasksArgs, read_tasks


@contextmanager
def scoped(owner):
    token = current_owner.set(owner)
    try:
        yield
    finally:
        current_owner.reset(token)


def exercise_assistants(admin, runtime, owner, other):
    settings = get_settings()
    with admin.connect() as connection:
        identities = {
            row.id: GoogleIdentity(row.supabase_id, row.google_subject, row.email, utc_now())
            for row in connection.execute(sa.select(Account).where(Account.id.in_([owner, other])))
        }

    def status(value):
        with admin.begin() as connection:
            connection.execute(sa.update(Account).where(Account.id == owner).values(status=value))

    async def reply(messages, *args, **kwargs):
        zone = await asyncio.to_thread(assistant.reporting_timezone)
        if messages[-1].content == "suspend":
            status("suspended")
            yield "text_delta", {"text": "revoked response"}
        else:
            yield "text_delta", {"text": zone}

    async def workflow(state, message, now):
        return quick_tracking.language.Decision(action=None), {}, {"choice": "no_change"}

    get_engine.cache_clear()
    try:
        with (
            patch("app.db.session._create_engine", return_value=runtime),
            patch.object(settings, "supabase_url", "https://example.invalid"),
            patch.object(settings, "supabase_publishable_key", "test"),
            patch.object(settings, "api_key", None),
            patch.object(settings, "openrouter_api_key", "test"),
            patch.object(settings, "subq_api_key", None),
            patch.object(settings, "openai_api_key", None),
            patch.object(assistant, "agent_events", reply),
            patch.object(quick_tracking.language, "interpret_specialist", workflow),
            TestClient(create_app(review=True)) as client,
        ):
            assert client.get("/assistant/current").status_code == 401

            def signed_in(account):
                return patch.dict(
                    client.app.dependency_overrides, {google_identity: lambda: identities[account]}
                )

            voice_path = "/assistant/transcribe"
            recording = {"pcm": "AQIDBA==", "hints": ["Timebox"]}
            with patch.object(httpx.AsyncClient, "post") as provider:
                legacy = client.post(voice_path, json=recording, headers={"X-API-Key": "legacy"})
                assert legacy.status_code == 401
                provider.assert_not_called()

            async def transcribe(client, url, *, json, headers):
                assert current_owner.get() == account and json["keyterms"] == recording["hints"]
                assert headers == {"Authorization": "Bearer test"}
                return httpx.Response(200, request=httpx.Request("POST", url), json={"text": zone})

            run, request, attempt = (str(uuid4()) for _ in range(3))
            ambient_run = str(uuid4())
            first_ambient = None
            first_chat = None
            for account, zone in [(owner, "UTC"), (other, "Asia/Singapore")]:
                with signed_in(account):
                    with patch.object(httpx.AsyncClient, "post", transcribe):
                        assert client.post(voice_path, json=recording).json() == {"text": zone}
                    assert client.get("/assistant/current").json() == {"id": None}
                    if account == other:
                        assert client.get(first_chat).status_code == 404
                        assert client.get(first_ambient).status_code == 404
                        assert client.get(f"/assistant/quick-failures/{attempt}").status_code == 404
                    ambient = client.post(
                        "/assistant/conversations",
                        json={"surface": "ambient", "capabilities": ["ambient_v1"]},
                    ).json()["conversation_id"]
                    page_chat = f"/assistant/conversations/{ambient}"
                    if account == owner:
                        first_ambient = page_chat
                    page_turn = client.post(
                        f"{page_chat}/messages",
                        json={
                            "run_id": ambient_run,
                            "message": "Open Settings",
                            "capabilities": ["ambient_v1"],
                            "screen": {"page": "battle_plan"},
                            "tracking_mode": "review_later",
                        },
                    )
                    assert "event: completed" in page_turn.text and "event: navigation" in page_turn.text, (
                        page_turn.text
                    )
                    assert client.get("/assistant/current").json() == {"id": None}
                    key = client.post("/assistant/conversations").json()["conversation_id"]
                    chat = f"/assistant/conversations/{key}"
                    if account == owner:
                        first_chat = chat
                    body = {"run_id": run, "message": f"private {zone}"}
                    stream = client.post(f"{chat}/messages", json=body)
                    assert "event: completed" in stream.text and zone in stream.text, stream.text
                    assert body["message"] in client.get(chat).text
                    command = {"request_id": request, "message": zone, "source": "app"}
                    result = client.post("/assistant/quick-tracking", json=command).json()
                    assert result["timezone"] == result["question"] == zone
                    assert client.post("/assistant/quick-tracking", json=command).json() == result
                    failure = dict(
                        id=attempt,
                        device_id=str(uuid4()),
                        revision=1,
                        status="failed",
                        occurred_at=utc_now().isoformat(),
                        stage="capture",
                        reason=zone,
                    )
                    assert client.post("/assistant/quick-failures", json=failure).json()["reason"] == zone

            async def revoke_during_upload(client, url, **kwargs):
                status("suspended")
                return httpx.Response(200, request=httpx.Request("POST", url), json={"text": "private voice"})

            with signed_in(owner):
                try:
                    with patch.object(httpx.AsyncClient, "post", revoke_during_upload):
                        denied = client.post(voice_path, json=recording)
                        assert denied.status_code == 403 and "private voice" not in denied.text
                    with patch.object(httpx.AsyncClient, "post") as provider:
                        assert client.post(voice_path, json=recording).status_code == 403
                        provider.assert_not_called()
                finally:
                    status("active")
                assert client.get(f"/assistant/quick-failures/{attempt}").json()["reason"] == "UTC"
                try:
                    stream = client.post(
                        f"{first_chat}/messages", json={"run_id": str(uuid4()), "message": "suspend"}
                    )
                    assert "event: failed" in stream.text and "revoked response" not in stream.text, (
                        stream.text
                    )
                finally:
                    status("active")
            exercise_proposals(client, runtime, owner, other, signed_in)
            exercise_calendar(client, runtime, owner, other, signed_in)
            exercise_maintenance(runtime, owner, other, status)
            print(
                "Verified isolated Assistant streams, proposals, mock voice and Calendar, Quick Tracking and maintenance."
            )
    finally:
        get_engine.cache_clear()


def exercise_proposals(client, runtime, owner, other, signed_in):
    with scoped(owner):
        key, run = str(uuid4()), str(uuid4())
        assistant_storage.create(key, [assistant_changes.CAPABILITY])
        assistant_storage.begin(key, run, "project", "test")
        read_tasks(ReadTasksArgs(mode="search"), key)
        args = assistant_changes.ProposePlanningChangeArgs.model_validate(
            {"change": {"action": "create_project", "name": "Private proposal"}}
        )
        planning = assistant_changes.propose(args.change, key, run, utc_now(), "UTC")
        assistant_storage.capture(run, "", {}, [], "completed")
        run = str(uuid4())
        assistant_storage.begin(key, run, "timezone", "test")
        setting = assistant_domain_proposals.ProposeSettingArgs(
            setting="reporting_timezone", timezone="Europe/Paris"
        )
        domain = assistant_domain_proposals.propose("setting", setting, key, run, utc_now())
        assistant_storage.capture(run, "", {}, [], "completed")
        run = str(uuid4())
        assistant_storage.begin(key, run, "task", "test")
        changes = ProposeTaskChangesArgs.model_validate(
            {"operations": [{"op": "create_task", "ref": "task", "title": "Private task"}]}
        )
        task = propose(changes, key, run, utc_now(), "UTC")
        assistant_storage.capture(run, "Review task.", {}, [], "completed")
    project = f"/assistant/planning-proposals/{planning['proposal_id']}/confirm"
    timezone = f"/assistant/domain-proposals/{domain['proposal_id']}/confirm"
    confirm = f"/assistant/task-proposals/{task['proposal_id']}/confirm"
    pointer = {"operation_id": task["operation_id"], "submission_id": str(uuid4())}
    status = "/assistant/task-operations/status"
    with signed_in(other):
        for path in (project, timezone):
            assert client.post(path).status_code == 404
        assert client.post(confirm, json={**pointer, "revision": 1}).status_code == 404
    with signed_in(owner):
        result = client.post(confirm, json={**pointer, "revision": 1}).json()
        assert result["status"] == "applied", result
        replay = client.post(status, json={"operations": [pointer]}).json()
        assert replay["operations"][0]["receipt"] == result["receipt"]
        assert client.post(project).json()["status"] == "applied"
        try:
            assert client.post(timezone).json()["receipt"]["reporting_timezone"] == "Europe/Paris"
            with planner_session(runtime, other) as db:
                assert db.get(ActivityState, 1).reporting_timezone == "Asia/Singapore"
        finally:
            with planner_session(runtime, owner) as db, db.begin():
                db.get(ActivityState, 1).reporting_timezone = "UTC"
    with signed_in(other):
        assert client.post(status, json={"operations": [pointer]}).status_code == 404


def exercise_calendar(client, runtime, owner, other, signed_in):
    def synchronize(db, settings, now):
        assert current_owner.get() == other
        assert db.scalar(sa.text("SELECT current_setting('timebox.account_id')")) == str(other)
        assert settings.app_timezone == "Asia/Singapore"

    with planner_session(runtime, other) as db, db.begin():
        db.add(GoogleCalendarConnection(id=1, credentials="synthetic", data={"selected": ["primary"]}))
    try:
        with (
            patch.object(get_settings(), "api_key", None),
            patch.object(assistant_calendar.source, "oauth_configured", return_value=True),
            patch.object(assistant_calendar.calendar, "synchronize", side_effect=synchronize) as sync,
        ):
            with scoped(other):
                key, run = str(uuid4()), str(uuid4())
                assistant_storage.create(key, [assistant_changes.CAPABILITY])
                assistant_storage.begin(key, run, "refresh", "test")
                change = assistant_calendar.RefreshCalendar(action="refresh_calendar")
                review = assistant_changes.propose(change, key, run, utc_now(), "Asia/Singapore")
                assistant_storage.capture(run, "", {}, [], "completed")
            path = f"/assistant/planning-proposals/{review['proposal_id']}/confirm"
            with signed_in(owner):
                assert client.post(path).status_code == 404
                sync.assert_not_called()
            with signed_in(other):
                assert client.post(path).json()["status"] == "applied"
                sync.assert_called_once()
    finally:
        with planner_session(runtime, other) as db, db.begin():
            db.delete(db.get(GoogleCalendarConnection, 1))


def exercise_maintenance(runtime, owner, other, status):
    key, run = str(uuid4()), str(uuid4())
    for account in (owner, other):
        with scoped(account):
            assistant_storage.create(key, [])
            assistant_storage.begin(key, run, "interrupted", "test")
            with planner_session(runtime, account) as db, db.begin():
                db.add(QuickTrackingDiagnostic(id=run, attempt_id=run, data={}, expires_at=utc_now()))
    with scoped(owner):
        maintain_assistants()
        maintain_assistants()
    for account in (owner, other):
        with planner_session(runtime, account) as db:
            state = db.scalar(sa.select(AssistantAttempt.status).where(AssistantAttempt.run_id == run))
            assert state == ("interrupted" if account == owner else "running")
            assert (db.get(QuickTrackingDiagnostic, run) is None) == (account == owner)
    visited = []

    def recover():
        account = current_owner.get()
        visited.append(account)
        if account == owner:
            raise TimeoutError
        maintain_assistants()

    with (
        patch("app.multi_user.maintain_assistants", recover),
        patch.object(logging.getLogger("app.multi_user"), "error") as error,
    ):
        maintain_accounts()
        error.assert_called_once()
        assert set(visited) == {owner, other}
        assert current_owner.get() is None
        try:
            for inactive in ("suspended", "pending_deletion"):
                visited.clear()
                status(inactive)
                maintain_accounts()
                assert visited == [other]
        finally:
            status("active")
    with planner_session(runtime, other) as db:
        assert db.get(QuickTrackingDiagnostic, run) is None
