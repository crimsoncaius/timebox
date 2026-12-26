"""One account, one activity journal, multiple workout clients."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from app.core.config import Settings, get_settings
from app.main import app

URL = "/activity/workouts"


@pytest.fixture
def planner(client):
    app.dependency_overrides[get_settings] = lambda: Settings(activity_tracking_dev=True)
    yield client
    app.dependency_overrides.pop(get_settings, None)


def read(client):
    return client.get(URL).raise_for_status().json()


def change(client, action, **kw):
    body = dict(operation_id=str(uuid4()), revision=read(client)["revision"], action=action, **kw)
    response = client.post(URL, json=body)
    assert response.status_code == 200, response.text
    saved = response.json()
    replay = client.post(URL, json=body)
    assert replay.status_code == 200 and replay.json()["revision"] == saved["revision"]
    return saved


def configure(client, **kwargs):
    return change(client, "configure", settings=kwargs)


def track(client, kind, **changes):
    snapshot = client.get("/activity").raise_for_status().json()
    now = snapshot["server_at"]
    command = dict(
        operation_id=str(uuid4()),
        kind=kind,
        device_id="other-" + str(uuid4()),
        sequence=1,
        base_cursor=snapshot["cursor"],
        target_id=(snapshot["current"] or {}).get("id"),
        action_at=now,
        calibration=dict(server_at=now, offset_ms=0),
        effective=dict(mode="server_now"),
        **changes,
    )
    response = client.post("/activity/commands", json=command)
    assert response.status_code == 200, response.text
    return response.json()


def test_opt_in_links_old_and_new_activities_and_retains_sets(planner):
    initial = read(planner)
    assert initial["enabled"] is False and not initial["library"] and not initial["workouts"]
    assert not any(t["name"] == "exercise/gym" for t in initial["types"])
    assert (
        planner.post(URL, json=dict(operation_id=str(uuid4()), revision=0, action="start")).status_code == 403
    )
    child = planner.post("/task-types", json={"name": "exercise/gym/studio"}).raise_for_status().json()
    track(planner, "start", task_type_id=child["id"], name="Studio")
    track(planner, "stop")
    live = track(planner, "start", task_type_id=child["id"], name="Push")
    snapshot = configure(planner, enabled=True, create_type="Exercise/Gym")
    assert len(snapshot["workouts"]) == 2
    active = next(w for w in snapshot["workouts"].values() if w["status"] == "active")
    assert active["activity"] == live["current"]["id"]
    workout = active["id"]
    change(planner, "add", workout=workout, exercises=["bench", "press"])
    change(planner, "log", workout=workout, exercise="bench", sets=[{"weight": 70, "reps": 10}])
    link = snapshot["settings"]["task_type_ids"][0]
    planner.patch("/task-types/" + str(link), json={"name": "lifting"}).raise_for_status()
    assert read(planner)["workouts"][workout]["status"] == "active"
    hidden = configure(planner, enabled=False)
    assert not hidden["enabled"] and hidden["workouts"] == {} and hidden["library"] == {}
    assert planner.get("/activity").json()["current"]["id"] == live["current"]["id"]
    assert planner.get(URL, headers={"X-Timebox-Source": "mcp"}).status_code == 403
    saved = configure(planner, enabled=True)
    assert saved["workouts"][workout]["exercises"][0]["sets"][0]["reps"] == 10
    assert saved["settings"]["task_type_ids"] == [link]


def test_offline_replay_interruptions_and_discard(planner):
    configure(planner, enabled=True)
    start = datetime.now(UTC).replace(microsecond=0) - timedelta(hours=2)

    def at(minutes):
        return (start + timedelta(minutes=minutes)).isoformat()

    initial = change(planner, "start", name="Pull", at=at(0), expected_current=None)
    workout = next(iter(initial["workouts"]))
    w = initial["workouts"][workout]
    assert w["start"] == at(0)
    assert w["task_type_id"] == initial["settings"]["task_type_ids"][0]
    change(planner, "add", workout=workout, exercise="bench")
    change(planner, "log", workout=workout, exercise="bench", sets=[{"weight": 30, "reps": 10}], at=at(5))
    external = planner.get("/activity").json()
    op = dict(
        operation_id=str(uuid4()),
        device_id="phone",
        sequence=1,
        base_cursor=external["cursor"],
        action_at=at(45),
        calibration=dict(server_at=at(45), offset_ms=0),
        kind="switch",
        name="Call",
        target_id=external["current"]["id"],
        effective=dict(mode="instant", at=at(45)),
    )
    switched = planner.post("/activity/commands", json=op).raise_for_status().json()
    assert read(planner)["workouts"][workout]["resumable"]
    change(planner, "start", resume=workout, at=at(60), expected_current=switched["current"]["id"])
    summary = change(planner, "finish", workout=workout, at=at(100))["workouts"][workout]
    assert summary["duration_seconds"] == 85 * 60 and len(summary["intervals"]) == 2
    assert not summary["resumable"]
    assert summary["exercises"][0]["sets"][0]["completed"] == at(5)
    change(planner, "discard", workout=workout, delete_time=True)
    assert not read(planner)["workouts"]
    assert [b["name"] for b in planner.get("/activity").json()["records"]] == ["Call"]


def test_metrics_and_export(planner):
    configure(planner, enabled=True)
    custom = change(planner, "create", custom=dict(name="Single-arm row", equipment="DB", mode="unilateral"))
    row = next(i for i, e in custom["library"].items() if e["name"] == "Single-arm row")
    w = next(iter(change(planner, "start", name="Push")["workouts"]))
    change(planner, "add", workout=w, exercises=["press", "bench", row, "assisted", "plank"])

    def log(e, sets):
        saved = change(planner, "log", workout=w, exercise=e, sets=sets)
        return next(x for x in saved["workouts"][w]["exercises"] if x["id"] == e)["metrics"]

    assert log("press", [dict(weight=20, reps=10)])["volume"] == 400
    assert log(row, [dict(weight=25, left_reps=10, right_reps=9)])["volume"] == 475
    bench = log(
        "bench",
        [
            dict(weight=75, reps=8),
            dict(weight=100, reps=1, kind="warm-up"),
            dict(weight=150),
            dict(weight=600, reps=20, done=False),
        ],
    )
    assert bench["one_rm"] == 95 and bench["max"] == 75 and bench["volume"] == 600
    assert log("assisted", [dict(weight=20, reps=10)])["volume"] is None
    assert log("plank", [dict(seconds=60)])["seconds"] == 60
    csv = planner.get(URL + "/export.csv").raise_for_status()
    assert "Barbell bench press" in csv.text and "Single-arm row" in csv.text


def test_opt_in_habit_once_for_finished_or_externally_stopped_workouts(planner):
    from app.core.time import today_in_tz

    today = today_in_tz(get_settings().app_timezone)
    template = (
        planner.post(
            "/recurring-templates",
            json=dict(
                title="Lift",
                mode="quota",
                frequency="weekly",
                interval=1,
                weekdays=[],
                quota_count=3,
                start_date=today.isoformat(),
                track_as_habit=True,
            ),
        )
        .raise_for_status()
        .json()
    )

    def count():
        week = today - timedelta(days=today.weekday())
        return (
            planner.get("/habits", params={"week": week.isoformat()})
            .raise_for_status()
            .json()["habits"][0]["total"]["done"]
        )

    configure(planner, enabled=True, habit_id=template["id"], habit_minutes=0, habit_time_only=False)
    one = next(iter(change(planner, "start")["workouts"]))
    change(planner, "finish", workout=one)
    assert count() == 0
    configure(planner, habit_time_only=True)
    two = next(w["id"] for w in change(planner, "start")["workouts"].values() if w["status"] == "active")
    assert change(planner, "finish", workout=two)["workouts"][two]["habit_credited"]
    assert count() == 1
    third = next(w["id"] for w in change(planner, "start")["workouts"].values() if w["status"] == "active")
    switched = track(planner, "switch", name="Call")
    assert count() == 2
    change(planner, "start", resume=third, expected_current=switched["current"]["id"])
    change(planner, "finish", workout=third)
    assert count() == 2
    four = next(w["id"] for w in change(planner, "start")["workouts"].values() if w["status"] == "active")
    change(planner, "discard", workout=four)
    assert count() == 2


def test_assistant_review_later_undo_is_guarded(planner):
    from app.schemas.workouts import Command
    from app.services import assistant_domain_proposals as proposals
    from app.services import assistant_reviews
    from tests.test_assistant_domain import draft

    configure(planner, enabled=True)
    w = next(iter(change(planner, "start")["workouts"]))
    saved = change(planner, "add", workout=w, exercise="bench")
    command = Command(
        action="log",
        operation_id=uuid4(),
        revision=saved["revision"],
        workout=w,
        exercise="bench",
        sets=[{"weight": 70, "reps": 10}],
    )
    proposal = draft("workout", command)
    run_id = proposal["run_id"]
    assistant_reviews.configure(run_id, "review_later")
    assert proposal["live_sets"]
    proposals.confirm(proposal["proposal_id"])
    assert assistant_reviews.result(run_id)["undo_available"]
    assert read(planner)["workouts"][w]["exercises"][0]["metrics"]["volume"] == 700
    for _ in range(2):
        assert assistant_reviews.undo_run(run_id)["status"] == "undone"
    assert read(planner)["workouts"][w]["exercises"][0]["sets"] == []
    configure(planner, enabled=False)
    with pytest.raises(ValueError, match="Enable Workouts"):
        draft("workout", command)


def test_same_set_conflict_distinct_changes_and_offline_logging_after_stop(planner):
    configure(planner, enabled=True)
    w = next(iter(change(planner, "start")["workouts"]))
    change(planner, "add", workout=w, exercise="bench")
    target = dict(workout=w, exercise="bench")
    before = change(planner, "log", **target, sets=[dict(weight=70, reps=10)] * 2)
    first, second = before["workouts"][w]["exercises"][0]["sets"]

    def edit(entry, n):
        return dict(
            action="edit",
            operation_id=str(uuid4()),
            revision=before["revision"],
            **target,
            set_id=entry["id"],
            expected_set=entry,
            sets=[dict(weight=70, reps=n)],
        )

    assert planner.post(URL, json=edit(first, 8)).status_code == 200
    assert planner.post(URL, json=edit(first, 6)).status_code == 409
    assert planner.post(URL, json=edit(second, 9)).status_code == 200
    change(planner, "finish", workout=w)
    delayed = dict(
        action="log",
        operation_id=str(uuid4()),
        revision=before["revision"],
        **target,
        sets=[dict(weight=70, reps=7)],
    )
    for _ in range(2):
        after = planner.post(URL, json=delayed).raise_for_status().json()
        assert after["current"] is None
        assert [s["reps"] for s in after["workouts"][w]["exercises"][0]["sets"]] == [8, 9, 7]


def test_account_export_after_deactivation_and_merge(planner):
    from sqlalchemy.orm import Session

    from app.db.session import get_engine
    from app.services.account_export import export_planner
    from tests.test_task_type_merge import category, merge, preview

    source = category(planner, "fitness/strength")
    target = category(planner, "training/weights")
    configure(planner, enabled=True, task_type_ids=[source])
    w = next(iter(change(planner, "start", name="Push")["workouts"]))
    change(planner, "add", workout=w, exercise="bench")
    change(
        planner, "log", workout=w, exercise="bench", sets=[dict(weight=155, unit="lb", reps=7, notes="pause")]
    )
    change(planner, "finish", workout=w)
    merge(planner, preview(planner, source, target)).raise_for_status()
    assert read(planner)["settings"]["task_type_ids"] == [target]
    configure(planner, enabled=False)
    with Session(get_engine()) as db:
        exported = export_planner(db)["records"]["workouts"]
        session = exported["workouts"][w]
        assert session["task_type_id"] == target and exported["enabled"] is False
        entry = session["exercises"][0]["sets"][0]
        assert (entry["unit"], entry["notes"], entry["weight"]) == ("lb", "pause", "155")
        assert exported["library"]["bench"]["mode"] == "total"
        assert "receipts" not in exported


@pytest.mark.parametrize("restore_original", [True, False])
def test_reconnect_after_reclassifying_child(planner, restore_original):
    from tests.test_task_type_merge import category

    parent = category(planner, "exercise")
    child = category(planner, "exercise/gym")
    other = category(planner, "commute")
    configure(planner, enabled=True, task_type_ids=[parent])
    w = next(iter(change(planner, "start", task_type_id=child)["workouts"]))
    change(planner, "add", workout=w, exercise="bench")
    closed = change(planner, "finish", workout=w)["workouts"][w]
    state = planner.get("/activity").json()
    now = state["server_at"]
    planner.post(
        "/activity/commands",
        json=dict(
            operation_id=str(uuid4()),
            device_id="day",
            sequence=1,
            base_cursor=state["cursor"],
            kind="edit",
            task_type_id=other,
            target_id=closed["activity"],
            action_at=now,
            calibration=dict(server_at=now, offset_ms=0),
            effective=dict(mode="range", at=closed["start"], end=closed["end"]),
        ),
    ).raise_for_status()
    assert read(planner)["workouts"][w]["status"] == "detached"
    if restore_original:
        restored = change(planner, "relink", workout=w, restore_type=True)["workouts"][w]
    else:
        end = datetime.now(UTC) - timedelta(days=1)
        sessions = change(
            planner,
            "historical",
            start=(end - timedelta(minutes=35)).isoformat(),
            end=end.isoformat(),
            task_type_id=child,
            notes="Training log",
            partial=True,
        )["workouts"]
        time_only = next(s for s in sessions.values() if s["id"] != w)
        linked = change(planner, "relink", workout=w, attach=time_only["activity"])["workouts"]
        assert list(linked) == [w]
        restored = linked[w]
        assert restored["duration_seconds"] == 2100
        assert restored["partial"] and restored["notes"] == "Training log"
    assert restored["task_type_id"] == child
    assert restored["exercises"][0]["id"] == "bench"


def test_linked_day_plan_keeps_original_duration(planner):
    from zoneinfo import ZoneInfo

    from tests.test_actual_blocks_api import _planned_block

    config = configure(planner, enabled=True)
    local = datetime.now(ZoneInfo(config["timezone"]))
    kind = config["settings"]["task_type_ids"][0]
    plan = _planned_block(
        planner, kind, date=local.date().isoformat(), start_minute=0, end_minute=1440, name="Legs"
    )
    assert [p["id"] for p in read(planner)["plans"]] == [plan["id"]]
    record = change(planner, "start", name="Legs", planned_block_id=plan["id"])
    assert planner.get("/activity").json()["current"]["planned_block_id"] == plan["id"]
    change(planner, "finish", workout=next(iter(record["workouts"])))
    day = planner.get("/days/" + local.date().isoformat()).json()
    assert day["planned_blocks"][0]["actual_block_ids"] == [record["current"]]


@pytest.mark.parametrize("mode", ["confirm", "review_later"])
def test_live_assistant_permission_and_undo(planner, monkeypatch, mode):
    from langchain_core.messages import AIMessage

    from app.services import assistant_agent
    from tests.test_assistant import decode
    from tests.test_assistant_domain import tool_call
    from tests.test_assistant_tracking import scripted

    configure(planner, enabled=True)
    key = next(iter(change(planner, "start", name="Push")["workouts"]))
    state = change(planner, "add", workout=key, exercise="bench")
    model = scripted(
        tool_call("read_workouts", {}),
        tool_call(
            "record_workout",
            dict(
                operation_id=str(uuid4()),
                revision=state["revision"],
                action="log",
                workout=key,
                exercise="bench",
                sets=[dict(weight="70", reps=10)],
            ),
        ),
        AIMessage(content="Review this set.", response_metadata={"finish_reason": "stop"}),
    )
    monkeypatch.setattr(assistant_agent, "create_models", lambda: [model])
    monkeypatch.setattr(get_settings(), "openrouter_api_key", "test-no-provider")
    monkeypatch.setattr(get_settings(), "assistant_trace_endpoint", None)
    created = planner.post(
        "/assistant/conversations", json={"capabilities": ["domain_proposals_v1", "tracking_proposal_v1"]}
    ).json()
    run = str(uuid4())
    answer = planner.post(
        f"/assistant/conversations/{created['conversation_id']}/messages",
        json={"message": "Log one bench set at 70 kg for ten reps", "run_id": run, "tracking_mode": mode},
    )
    events = dict(decode(answer))
    assert "completed" in events, answer.text[:1400]
    if mode == "confirm":
        assert read(planner)["revision"] == state["revision"]
        draft = events["domain_proposal"]
        assert draft["kind"] == "workout"
        planner.post(f"/assistant/domain-proposals/{draft['proposal_id']}/confirm").raise_for_status()
    else:
        assert events["tracking_result"]["undo_available"] and "domain_proposal" not in events
    assert read(planner)["workouts"][key]["exercises"][0]["metrics"]["volume"] == 700
    if mode == "review_later":
        planner.post(f"/assistant/runs/{run}/undo").raise_for_status()
        assert read(planner)["workouts"][key]["exercises"][0]["sets"] == []


def test_assistant_can_log_first_exercise_or_a_past_batch_atomically(planner):
    from app.schemas.workouts import Command
    from app.services import assistant_domain_proposals as proposals
    from app.services import assistant_reviews
    from tests.test_assistant_domain import draft

    configure(planner, enabled=True)
    end = datetime.now(UTC) - timedelta(days=1)
    history = Command(
        operation_id=uuid4(),
        revision=1,
        action="historical",
        start=end - timedelta(hours=1),
        end=end,
        name="Legs",
        exercise="squat",
        sets=[dict(weight=100, reps=8)] * 3,
    )
    saved = draft("workout", history)
    proposals.confirm(saved["proposal_id"])
    prior = read(planner)["workouts"][str(history.operation_id)]
    assert prior["duration_seconds"] == 3600 and prior["exercises"][0]["metrics"]["volume"] == 2400
    now = change(planner, "start", name="Push")
    key = next(w["id"] for w in now["workouts"].values() if w["status"] == "active")
    log = Command(
        operation_id=uuid4(),
        revision=now["revision"],
        action="log",
        workout=key,
        exercise="bench",
        add_if_missing=True,
        sets=[dict(weight=70, reps=10)],
    )
    suggestion = draft("workout", log)
    run = suggestion["run_id"]
    assistant_reviews.configure(run, "review_later")
    proposals.confirm(suggestion["proposal_id"])
    assert read(planner)["workouts"][key]["exercises"][0]["metrics"]["volume"] == 700
    assistant_reviews.undo_run(run)
    assert read(planner)["workouts"][key]["exercises"] == []
