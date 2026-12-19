import datetime as dt
from concurrent.futures import Future

import pytest
from sqlalchemy.orm import Session

from app.db.session import get_engine
from app.models.activity import ActivityState
from app.services import assistant_tracking_v2 as tracking_v2
from app.services import task_type_inference as inference
from tests.test_activity_api import command, tracking  # noqa: F401

MCP = {"X-Timebox-Source": "mcp", "X-Timebox-Protocol": "activity-online-v1"}


@pytest.fixture
def pending_jobs(monkeypatch):
    pending = []

    def submit(fn, *args):
        pending.append(lambda: fn(*args))
        future = Future()
        future.set_result(None)
        return future

    monkeypatch.setattr(inference._pool, "submit", submit)
    return pending


@pytest.fixture
def jobs(client, monkeypatch, pending_jobs):
    pending = pending_jobs
    monkeypatch.setattr(inference, "classify", lambda name, paths: (1, []))
    for name in ["exercise", "social", "unspecified"]:
        client.post("/task-types", json={"name": name}).raise_for_status()
    with Session(get_engine()) as db:
        db.add(ActivityState(id=1, enabled=True, cursor=0))
        db.commit()
    return pending


def test_tasks(client, jobs):
    def create(**fields):
        return client.post("/tasks", headers=MCP, json={"title": "Run", **fields}).raise_for_status().json()

    assert create(task_type_id=None)["task_type_id"] is None
    assert create(task_type_id=2)["task_type_id"] == 2
    assert client.post("/tasks", json={"title": "Run"}).json()["task_type_id"] is None
    assert not jobs
    task = create()
    assert task["task_type_id"] is None
    jobs.pop()()
    path = f"/tasks/{task['id']}"
    assert client.patch(path, headers=MCP, json={"title": "Sprint"}).json()["task_type_id"] == 1
    for changes in [{"task_type_id": None}, {"task_type_id": 2}, {"title": "Different"}]:
        path = f"/tasks/{create()['id']}"
        client.patch(path, json=changes).raise_for_status()
        jobs.pop()()
        assert client.get(path).json()["task_type_id"] == changes.get("task_type_id")


def test_plan_and_series(client, jobs):
    day = "/days/2026-12-20"
    client.get(day).raise_for_status()
    client.post(
        day + "/blocks", headers=MCP, json={"name": "Run", "start_minute": 60, "end_minute": 90}
    ).raise_for_status()
    jobs.pop()()
    assert client.get(day).json()["time_blocks"][0]["task_type_id"] == 1
    series = (
        client.post(
            "/recurring-templates",
            headers=MCP,
            json={
                "title": "Run",
                "mode": "scheduled",
                "frequency": "daily",
                "start_date": dt.datetime.now(dt.UTC).date().isoformat(),
            },
        )
        .raise_for_status()
        .json()
    )
    jobs.pop()()
    from app.models.battle_plan import RecurringTemplate

    with Session(get_engine()) as db:
        assert db.get(RecurringTemplate, series["id"]).task_type_id == 1


def test_tracking_replay(tracking, jobs):
    def send(kind, **fields):
        snap = tracking.get("/activity").json()
        now = dt.datetime.fromisoformat(snap["server_at"])
        effective = {"mode": "instant", "at": snap["server_at"]}
        if kind == "add":
            effective = {
                "mode": "range",
                "at": (now - dt.timedelta(hours=2)).isoformat(),
                "end": (now - dt.timedelta(hours=1)).isoformat(),
            }
        body = command(
            snap, kind, sequence=snap["cursor"] + 1, device="timebox-mcp", effective=effective, **fields
        )
        return tracking.post("/activity/commands", headers=MCP, json=body).raise_for_status().json()

    for kind in ("add", "start", "switch"):
        saved = send(kind, name="Run")
        assert saved["records"][-1]["task_type_id"] == 3
        jobs.pop()()
        assert all(r["task_type_id"] == 1 for r in tracking.get("/activity").json()["records"])
    send("undo_switch", undo_operation_id=saved["acknowledgement"]["operation_id"])
    assert send("switch", name="Run", task_type_id=None)["current"]["task_type_id"] == 3
    assert not jobs


@pytest.mark.parametrize("action", ["track", "backfill"])
def test_proposal(action, jobs):
    with Session(get_engine()) as db:
        for fields, infer, expected in [
            ({}, True, 3),
            ({"task_type_id": None}, False, 3),
            ({"task_type_id": 2}, False, 2),
        ]:
            args = tracking_v2.ProposeTrackingV2Args(
                action=action,
                block_name="Run",
                **fields,
                **({"minutes_ago": 45, "duration_minutes": 30} if action == "backfill" else {}),
            )
            result = tracking_v2.propose(
                args, dt.datetime.now(dt.UTC), {"reporting_timezone": "UTC", "task_types": []}, db
            )
            proposal = tracking_v2.validate_proposal(result["proposal"])
            assert proposal["infer_task_type"] is infer
            assert proposal["task_types"][0]["id"] == expected
    assert not jobs


def test_preferences_and_failure(client, jobs, monkeypatch):
    def capture():
        row = client.post("/tasks", headers=MCP, json={"title": "Tennis"}).json()
        jobs.pop()()
        return client.get(f"/tasks/{row['id']}").json()["task_type_id"]

    def offline(*args):
        raise TimeoutError

    monkeypatch.setattr(inference, "classify", offline)
    assert capture() is None
    monkeypatch.setattr(inference, "classify", lambda *_: (1, [1, 2]))
    path = "/task-types/clarifications"
    assert capture() == 1 and not client.get(path).json()["questions"]
    assert capture() == 1 and client.get(path).json()["questions"]
    client.put(path, headers=MCP, json={"name": "Tennis", "task_type_id": 2}).raise_for_status()
    monkeypatch.setattr(inference, "classify", offline)
    assert capture() == 2


def test_assistant_confirmation_and_undo(client, jobs):
    from uuid import uuid4

    from tests import test_assistant_planning as planning
    from tests import test_assistant_task_operations as tasks

    proposal = tasks.draft([{"op": "create_task", "ref": "a", "title": "Run"}])
    assert not jobs
    receipt = tasks.confirm(proposal)[1]["receipt"]
    jobs.pop()()
    path = "/tasks/" + str(receipt["created"]["a"])
    assert client.get(path).json()["task_type_id"] == 1
    assert (
        tasks.ops.undo(proposal["operation_id"], receipt["undo"]["undo_operation_id"], str(uuid4()))[0] == 200
    )

    plan = planning.stage(
        dict(action="create_planned_block", date=planning.DAY, start_minute=60, end_minute=90, name="Run")
    )
    assert not jobs
    assert planning.confirm(client, plan)["status"] == "applied"
    jobs.pop()()
    assert client.get("/days/2030-01-02").json()["time_blocks"][0]["task_type_id"] == 1


def test_hybrid_provider_separates_judgments(monkeypatch):
    import json

    import httpx

    monkeypatch.setattr(inference.get_settings(), "openai_api_key", "fixture")
    outputs = [
        {"activity": "unknown", "reporting": "standard", "options": []},
        {"activity": "competing", "reporting": "personal", "options": [1, 2]},
        {"activity": "known", "reporting": "personal", "options": [1, 2]},
        {"activity": "running", "action": "reuse", "path": "exercise", "confidence": "moderate"},
        {"activity": "known", "reporting": "standard", "options": []},
        {"activity": "running", "action": "reuse", "path": "missing", "confidence": "high"},
        {"activity": "known", "reporting": "standard", "options": []},
        {"activity": "running", "action": "create", "path": "training", "confidence": "low"},
        {"activity": "competing", "reporting": "standard", "options": ["Reading", "Writing"]},
    ]

    def post(self, url, **kwargs):
        body = kwargs["json"]
        assert json.loads(body["messages"][1]["content"]) == {
            "name": "Run",
            "paths": {"1": "work", "2": "exercise"},
        }
        message = {"content": json.dumps(outputs.pop(0))}
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"choices": [{"finish_reason": "stop", "message": message}]},
        )

    monkeypatch.setattr(httpx.Client, "post", post)
    paths = {1: "work", 2: "exercise"}
    assert inference.classify("Run", paths) == (None, [])
    assert inference.classify("Run", paths) == (None, [1, 2])
    assert inference.classify("Run", paths) == (2, [1, 2])
    assert inference.classify("Run", paths) == (None, [])
    assert inference.classify("Run", paths) == (None, [])
    assert inference.classify("Run", paths) == (None, [])
    assert not outputs


def test_in_flight_correction_wins(client, jobs, monkeypatch):
    task = client.post("/tasks", headers=MCP, json={"title": "Run"}).json()
    path = f"/tasks/{task['id']}"

    def correct(name, paths):
        client.patch(path, json={"task_type_id": None}).raise_for_status()
        return 1, []

    monkeypatch.setattr(inference, "classify", correct)
    jobs.pop()()
    assert client.get(path).json()["task_type_id"] is None


@pytest.mark.parametrize("explicit", [False, True])
def test_confirmed_assistant_start(tracking, jobs, explicit):
    from uuid import uuid4

    from app.services import assistant_storage

    key, run = str(uuid4()), str(uuid4())
    assistant_storage.create(key, ["tracking_proposal_v2"])
    assistant_storage.begin(key, run, "Start a run", "fixture")
    args = tracking_v2.ProposeTrackingV2Args(
        action="track", block_name="Run", **({"task_type_id": None} if explicit else {})
    )
    proposal = tracking_v2.propose(
        args, dt.datetime.now(dt.UTC), {"reporting_timezone": "UTC", "task_types": []}
    )["proposal"]
    assistant_storage.capture(run, "", {}, [], "completed", proposal=proposal)
    assert not jobs
    snap = tracking.get("/activity").json()
    body = command(
        snap,
        "start",
        assistant_proposal_id=proposal["proposal_id"],
        name="Run",
        task_type_id=proposal["task_types"][0]["id"],
        selection_snapshot=True,
    )
    tracking.post("/activity/commands", json=body).raise_for_status()
    if not explicit:
        jobs.pop()()
    assert not jobs
    assert tracking.get("/activity").json()["current"]["task_type_id"] == (3 if explicit else 1)


def test_linked_copy_and_explicit_clear(client, jobs):
    task = client.post("/tasks", headers=MCP, json={"title": "Run", "task_type_id": 2}).json()
    day = "/days/2027-02-18"
    for i, fields in enumerate([{}, {"task_type_id": None}, {"task_type_id": 1}]):
        client.post(
            day + "/blocks",
            headers=MCP,
            json={
                "name": "Fast run",
                "task_id": task["id"],
                "start_minute": 60 * i,
                "end_minute": 60 * i + 30,
                **fields,
            },
        ).raise_for_status()
    assert not jobs
    client.patch("/tasks/" + str(task["id"]), headers=MCP, json={"task_type_id": 1}).raise_for_status()
    assert [b["task_type_id"] for b in client.get(day).json()["time_blocks"]] == [2, 3, 1]


def test_first_capture_creates_one_root_then_reuses_it(client, pending_jobs, monkeypatch):
    import json

    import httpx

    monkeypatch.setattr(inference.get_settings(), "openai_api_key", "fixture")
    catalogs = []

    original = httpx.Client.post

    def post(self, url, **kwargs):
        if self is client:
            return original(self, url, **kwargs)
        body = kwargs["json"]
        if body["response_format"]["json_schema"]["name"] == "Gate":
            catalogs.append(json.loads(body["messages"][1]["content"])["paths"])
            value = dict(activity="known", reporting="standard", options=[])
        else:
            value = dict(
                activity="training",
                action="create",
                path="  Exercise " if len(catalogs) == 1 else "Fitness",
                confidence="high",
            )
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(value)}}]},
        )

    monkeypatch.setattr(httpx.Client, "post", post)
    for title in ["Swim 1 km", "Lift weights"]:
        task = client.post("/tasks", headers=MCP, json={"title": title}).raise_for_status().json()
        assert task["task_type_id"] is None
        pending_jobs.pop()()
        assert client.get(f"/tasks/{task['id']}").json()["task_type_id"] == 1
    assert catalogs == [{}, {"1": "exercise"}]
    assert [r["name"] for r in client.get("/task-types").json()] == ["exercise"]
    assert "exercise" in client.get("/change-history").text


@pytest.mark.parametrize("root", ["unspecified", "exercise/run", " ", "2026", "run 5k"])
def test_invalid_root_never_writes(client, pending_jobs, monkeypatch, root):
    monkeypatch.setattr(inference, "classify", lambda *_: (root, []))
    task = client.post("/tasks", headers=MCP, json={"title": "Run"}).json()
    pending_jobs.pop()()
    assert client.get("/task-types").json() == []
    assert client.get(f"/tasks/{task['id']}").json()["task_type_id"] is None


def test_only_selected_root_is_created_after_confirmation(client, pending_jobs, monkeypatch):
    from tests import test_assistant_planning as planning

    monkeypatch.setattr(inference, "classify", lambda *_: (None, ["Exercise", "Entertainment"]))
    task = client.post("/tasks", headers=MCP, json={"title": "Football"}).json()
    pending_jobs.pop()()
    path = "/task-types/clarifications"
    options = client.get(path).json()["questions"][0]["options"]
    assert options == [{"id": None, "path": "exercise"}, {"id": None, "path": "entertainment"}]
    answer = {"name": "Football", "task_type_id": None, "new_root": "exercise"}
    assert client.put(path, headers=MCP, json=answer | {"new_root": "other"}).status_code == 409
    proposal = planning.stage(dict(action="answer_classification", **answer))
    assert client.get("/task-types").json() == []
    assert planning.confirm(client, proposal)["status"] == "applied"
    assert [t["name"] for t in client.get("/task-types").json()] == ["exercise"]
    assert client.get(f"/tasks/{task['id']}").json()["task_type_id"] is None
    again = client.post("/tasks", headers=MCP, json={"title": "Football"}).json()
    pending_jobs.pop()()
    assert client.get(f"/tasks/{again['id']}").json()["task_type_id"] == 1


def test_concurrent_activation_and_stale_edits(client, pending_jobs, monkeypatch):
    def activate(*_):
        client.post("/task-types", json={"name": "Fitness"}).raise_for_status()
        return "exercise", []

    monkeypatch.setattr(inference, "classify", activate)
    task = client.post("/tasks", headers=MCP, json={"title": "Run"}).json()
    pending_jobs.pop()()
    assert client.get(f"/tasks/{task['id']}").json()["task_type_id"] == 1

    def clear(*_):
        client.patch(f"/tasks/{second['id']}", headers=MCP, json={"task_type_id": None}).raise_for_status()
        return "maintenance", []

    monkeypatch.setattr(inference, "classify", clear)
    second = client.post("/tasks", headers=MCP, json={"title": "Repair bike"}).json()
    pending_jobs.pop()()
    assert [t["name"] for t in client.get("/task-types").json()] == ["fitness"]


def test_failed_tracking_assignment_rolls_back_root(tracking, jobs, monkeypatch):
    monkeypatch.setattr(inference, "classify", lambda *_: ("maintenance", []))
    monkeypatch.setattr(inference, "classify_actual", lambda *_: False)
    body = command(tracking.get("/activity").json(), "start", name="Repair bike")
    tracking.post("/activity/commands", headers=MCP, json=body).raise_for_status()
    jobs.pop()()
    assert "maintenance" not in tracking.get("/task-types").text
    assert tracking.get("/activity").json()["current"]["task_type_id"] == 3
