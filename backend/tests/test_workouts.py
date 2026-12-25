from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from app.core.config import Settings, get_settings
from app.main import app


@pytest.fixture
def gym(client):
    app.dependency_overrides[get_settings] = lambda: Settings(activity_tracking_dev=True)
    client.post(
        "/activity/workouts",
        json=dict(operation_id=str(uuid4()), revision=0, action="configure", settings=dict(enabled=True)),
    ).raise_for_status()
    yield client
    app.dependency_overrides.pop(get_settings, None)


def test_strength(gym):
    url = "/activity/workouts"

    def read():
        return gym.get(url).json()

    def send(action, **kwargs):
        body = dict(action=action, operation_id=str(uuid4()), revision=read()["revision"], **kwargs)
        response = gym.post(url, json=body)
        assert response.status_code == 200, response.text
        assert gym.post(url, json=body).json()["revision"] == response.json()["revision"]
        return body["operation_id"]

    start = datetime.now(UTC) - timedelta(days=1)
    first = send(
        "historical", name="Push", start=start.isoformat(), end=(start + timedelta(minutes=90)).isoformat()
    )

    def log(w, e, reps):
        send("log", workout=w, exercise=e, sets=[dict(weight=70, reps=r) for r in reps])

    for e, reps in [("bench", [10, 9, 8]), ("press", [8, 8])]:
        send("add", workout=first, exercise=e)
        log(first, e, reps)
    second = send("start", name="Push", repeat=first)
    log(second, "bench", [10, 10, 9])

    def bench(w):
        return read()["workouts"][w]["exercises"][0]

    assert read()["workouts"][second]["status"] == "active"
    send("finish", workout=second)
    assert read()["workouts"][second]["status"] == "finished"
    a, b = [bench(w)["metrics"] for w in (first, second)]
    assert b["volume"] - a["volume"] == 140
    assert b["reps"] - a["reps"] == 2
    send(
        "edit",
        workout=first,
        exercise="bench",
        set_id=bench(first)["sets"][1]["id"],
        sets=[dict(weight=70, reps=10)],
    )
    assert bench(first)["metrics"]["volume"] == 1960


def test_assistant_and_external_stop(gym, monkeypatch):
    import asyncio

    from app.services import workout_tools

    monkeypatch.setattr(workout_tools, "get_settings", lambda: Settings(activity_tracking_dev=True))

    def request(action, revision, **fields):
        body = dict(operation_id=str(uuid4()), action=action, revision=revision + 1, **fields)
        from app.schemas.workouts import Command
        from app.services import assistant_domain_proposals
        from tests.test_assistant_domain import draft

        proposal = draft("workout", Command.model_validate(body))
        assert gym.get("/activity/workouts").json()["revision"] == revision + 1
        for _ in range(2):
            confirmed = assistant_domain_proposals.confirm(proposal["proposal_id"])
            assert confirmed["status"] == "applied"
        assert gym.get("/activity/workouts").json()["revision"] == revision + 2
        return body["operation_id"]

    w = request("start", 0, name="Push")
    request("add", 1, workout=w, exercise="bench")
    request(
        "log",
        2,
        workout=w,
        exercise="bench",
        sets=[
            dict(weight=70, reps=8),
            dict(weight=70, reps=8),
            dict(weight=80, reps=5, done=False),
            dict(weight=120, reps=1, kind="warm-up"),
            dict(weight=155, unit="lb", reps=6),
        ],
    )
    snapshot = gym.get("/activity").json()
    response = gym.post(
        "/activity/commands",
        json=dict(
            operation_id=str(uuid4()),
            device_id="web",
            sequence=1,
            action_at=snapshot["server_at"],
            calibration=dict(server_at=snapshot["server_at"], offset_ms=0),
            base_cursor=snapshot["cursor"],
            kind="switch",
            name="Walk",
            target_id=snapshot["current"]["id"],
            effective=dict(mode="server_now"),
        ),
    )
    assert response.status_code == 200, response.text
    saved = asyncio.run(workout_tools.read_workouts.ainvoke({}))["workouts"][w]
    assert saved["status"] == "finished"
    assert saved["activity"] == snapshot["current"]["id"]
    metrics = saved["exercises"][0]["metrics"]
    assert metrics["count"] == 3
    assert metrics["volume"] == round(1120 + 930 * 0.45359237, 3)
    assert (
        gym.post(
            "/activity/workouts", json=dict(operation_id=str(uuid4()), revision=4, action="finish", workout=w)
        ).status_code
        == 409
    )
    assert gym.get("/activity").json()["current"]["name"] == "Walk"


def test_external_activity_correction_then_deletion_keeps_sets(gym):
    path = "/activity/workouts"
    start = datetime.now(UTC) - timedelta(days=3)
    end = start + timedelta(minutes=90)
    workout = str(uuid4())
    for revision, fields in enumerate(
        [
            dict(action="historical", operation_id=workout, start=start.isoformat(), end=end.isoformat()),
            dict(action="add", workout=workout, exercise="bench"),
            dict(action="log", workout=workout, exercise="bench", sets=[dict(weight=72.5, reps=8)]),
        ]
    ):
        body = dict(revision=revision + 1, operation_id=str(uuid4())) | fields
        assert gym.post(path, json=body).status_code == 200
    assert gym.post(path, json=body | {"sets": [dict(weight=50)]}).status_code == 409
    end -= timedelta(minutes=5)
    for sequence, kind in enumerate(["edit", "delete"], 1):
        current = gym.get("/activity").json()
        record = gym.get(path).json()["workouts"][workout]
        assert datetime.fromisoformat(record["end"]) - start == timedelta(minutes=95 - 5 * sequence)
        command = dict(
            kind=kind,
            target_id=record["activity"],
            operation_id=str(uuid4()),
            device_id="web",
            sequence=sequence,
            action_at=current["server_at"],
            base_cursor=current["cursor"],
            calibration=dict(server_at=current["server_at"], offset_ms=0),
            effective=dict(mode="range", at=start.isoformat(), end=end.isoformat()),
        )
        response = gym.post("/activity/commands", json=command)
        assert response.status_code == 200, response.text
    saved = gym.get(path).json()["workouts"][workout]
    assert saved["activity"] is None and saved["status"] == "detached"
    assert saved["exercises"][0]["metrics"]["volume"] == 580
