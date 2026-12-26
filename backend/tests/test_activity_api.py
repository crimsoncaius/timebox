import uuid

import pytest

from app.core.config import Settings, get_settings
from app.main import app


@pytest.fixture
def tracking(client):
    app.dependency_overrides[get_settings] = lambda: Settings(activity_tracking_dev=True)
    yield client
    app.dependency_overrides.pop(get_settings, None)


def command(snapshot, kind, sequence=1, device="web", **payload):
    return {
        "operation_id": str(uuid.uuid4()), "device_id": device,
        "sequence": sequence, "kind": kind,
        "action_at": snapshot["server_at"],
        "calibration": {"server_at": snapshot["server_at"], "offset_ms": 0},
        "base_cursor": snapshot["cursor"],
        "effective": {"mode": "server_now"},
        "target_id": snapshot["current"]["id"] if snapshot["current"] else None,
        **payload,
    }


def test_start_is_immediate_durable_and_retry_does_not_restart(tracking):
    initial = tracking.get("/activity").json()
    operation = command(initial, "start")
    response = tracking.post("/activity/commands", json=operation)
    assert response.status_code == 200, response.text
    saved = response.json()
    assert saved["current"]["name"] is None
    assert saved["current"]["task_type"]["name"] == "unspecified"
    assert saved["current"]["start_at"] == saved["acknowledgement"]["effective_at"]
    retry = tracking.post("/activity/commands", json=operation).json()
    assert retry["current"] == saved["current"]
    assert retry["cursor"] == saved["cursor"]
    assert tracking.get("/actual-blocks/active").json()["id"] == saved["current"]["id"]
    assert tracking.get("/activity").json()["current"] == saved["current"]


def test_switch_is_contiguous_stop_leaves_gap_and_old_retry_cannot_revive(tracking):
    first = tracking.post("/activity/commands", json=command(tracking.get("/activity").json(), "start")).json()
    task_type = tracking.post("/task-types", json={"name": "reading"}).json()
    switch = command(first, "switch", device="android", task_type_id=task_type["id"])
    second = tracking.post("/activity/commands", json=switch).json()
    assert second["current"]["task_type"]["name"] == "reading"
    assert second["current"]["name"] is None
    assert second["records"][0]["end_at"] == second["current"]["start_at"]
    assert second["current"]["task_id"] is None
    assert second["current"]["planned_block_id"] is None
    stopped = tracking.post("/activity/commands", json=command(second, "stop", sequence=2)).json()
    assert stopped["current"] is None
    assert len(stopped["records"]) == 2
    retry = tracking.post("/activity/commands", json=switch).json()
    assert retry["cursor"] == stopped["cursor"]
    assert retry["current"] is None
    restarted = tracking.post("/activity/commands", json=command(stopped, "start", sequence=3)).json()
    assert restarted["current"]["start_at"] > stopped["records"][-1]["end_at"]


def test_stale_device_gets_explicit_conflict_and_canonical_state(tracking):
    original = tracking.get("/activity").json()
    saved = tracking.post("/activity/commands", json=command(original, "start")).json()
    conflict = tracking.post("/activity/commands", json=command(original, "start", device="android")).json()
    assert conflict["acknowledgement"]["outcome"] == "conflict"
    assert conflict["current"] == saved["current"]
    assert len(conflict["records"]) == 1


def test_failed_switch_changes_nothing_and_command_id_cannot_be_reused(tracking):
    operation = command(tracking.get("/activity").json(), "start")
    saved = tracking.post("/activity/commands", json=operation).json()
    invalid = command(saved, "switch", sequence=2)
    assert tracking.post("/activity/commands", json=invalid).status_code == 422
    assert tracking.get("/activity").json()["current"] == saved["current"]
    assert tracking.post("/activity/commands", json={**operation, "kind": "stop"}).status_code == 422


def test_default_server_does_not_expose_activity_protocol(client):
    response = client.get("/activity")
    assert response.status_code == 404
    assert response.json() == {"detail": "Activity Tracking requires database upgrade"}


def test_development_gate_blocks_legacy_writers_even_after_flag_is_disabled(tracking):
    saved = tracking.post("/activity/commands", json=command(tracking.get("/activity").json(), "start")).json()
    assert tracking.post("/actual-blocks/start", json={}).status_code == 409
    app.dependency_overrides[get_settings] = lambda: Settings(activity_tracking_dev=False)
    assert tracking.post(f'/actual-blocks/{saved["current"]["id"]}/finish').status_code == 409


def test_task_type_cascade_and_migration_cannot_bypass_activity_protocol(tracking):
    saved = tracking.post("/activity/commands", json=command(tracking.get("/activity").json(), "start")).json()
    reading = tracking.post("/task-types", json={"name": "reading"}).json()
    other = tracking.post("/task-types", json={"name": "break"}).json()
    saved = tracking.post("/activity/commands", json=command(saved, "switch", sequence=2, task_type_id=reading["id"])).json()
    from tests.test_task_types_api import delete_type

    assert delete_type(tracking, reading["id"], cascade_blocks=True).status_code == 409
    assert delete_type(tracking, reading["id"], migrate_blocks_to=other["id"]).status_code == 409
    assert tracking.delete(f'/task-types/{reading["id"]}?cascade_blocks=true').status_code == 409
    assert tracking.delete(f'/task-types/{reading["id"]}?migrate_blocks_to={other["id"]}').status_code == 409
    assert tracking.get("/activity").json()["current"] == saved["current"]


def test_concurrent_postgres_writers_and_duplicate_switches(tracking):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from app.db.session import get_engine

    if get_engine().dialect.name != "postgresql":
        pytest.skip("Requires real PostgreSQL; run with an isolated DATABASE_URL")
    initial = tracking.get("/activity").json()
    barrier = Barrier(2)
    def send(operation):
        barrier.wait(timeout=10)
        response = tracking.post("/activity/commands", json=operation)
        assert response.status_code == 200, response.text
        return response.json()
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(send, [command(initial, "start"), command(initial, "start", device="android")]))
    assert sorted(row["acknowledgement"]["outcome"] for row in results) == ["applied", "conflict"]
    latest = tracking.get("/activity").json()
    assert len(latest["records"]) == 1
    task_type = tracking.post("/task-types", json={"name": "break"}).json()
    operation = command(latest, "switch", sequence=2, task_type_id=task_type["id"])
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(send, [operation, operation]))
    assert results[0]["current"] == results[1]["current"]
    assert results[0]["cursor"] == results[1]["cursor"]
    assert len(results[0]["records"]) == 2
    assert results[0]["records"][0]["end_at"] == results[0]["current"]["start_at"]


def test_recording_crosses_midnight_and_plan_boundaries_without_completion(tracking, monkeypatch):
    import datetime as dt

    from app.services import activity_service

    class Clock(dt.datetime):
        instant = dt.datetime(2026, 9, 11, 23, 59, 10, tzinfo=dt.UTC)
        @classmethod
        def now(cls, tz=None):
            return cls.instant
    monkeypatch.setattr(activity_service.dt, "datetime", Clock)
    initial = tracking.get("/activity").json()
    first = tracking.post("/activity/commands", json=command(initial, "start")).json()
    Clock.instant = dt.datetime(2026, 9, 12, 1, 10, tzinfo=dt.UTC)
    later = tracking.get("/activity").json()
    assert later["current"]["id"] == first["current"]["id"]
    assert later["current"]["start_at"] == "2026-09-11T23:59:10Z"
    assert len(later["records"]) == 1
    assert tracking.get("/days/2026-09-11").json()["actual_blocks"][0]["actual_block"]["id"] == first["current"]["id"]
    assert tracking.get("/days/2026-09-12").json()["actual_blocks"][0]["actual_block"]["id"] == first["current"]["id"]

def test_offline_restart_chain_replays_original_instants_once(tracking):
    import datetime as dt
    initial = tracking.get('/activity').json()
    reading = tracking.post('/task-types', json={'name': 'reading'}).json()
    origin = dt.datetime.fromisoformat(initial['server_at'].replace('Z', '+00:00')) - dt.timedelta(hours=2)
    operations = []
    for index, kind in enumerate(['start', 'switch', 'stop', 'start']):
        at = (origin + dt.timedelta(minutes=index * 20)).isoformat()
        operation = command(initial, kind, sequence=index + 1,
                            action_at=at, effective={'mode': 'instant', 'at': at})
        if index:
            operation['predecessor_id'] = operations[-1]['operation_id']
        if kind == 'switch':
            operation['task_type_id'] = reading['id']
        operations.append(operation)
    # A disconnected process stores these envelopes, then sends them after restart.
    for operation in operations:
        response = tracking.post('/activity/commands', json=operation)
        assert response.status_code == 200, response.text
        saved = response.json()
        assert saved['acknowledgement']['outcome'] == 'applied'
        duplicate = tracking.post('/activity/commands', json=operation).json()
        assert duplicate == {**saved, 'server_at': duplicate['server_at']}
    restored = tracking.get('/activity').json()
    assert restored['cursor'] == 4
    assert len(restored['records']) == 3
    def instant(value):
        return dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
    assert instant(restored['records'][0]['start_at']) == origin
    assert instant(restored['records'][0]['end_at']) == origin + dt.timedelta(minutes=20)
    assert instant(restored['records'][1]['start_at']) == origin + dt.timedelta(minutes=20)
    assert instant(restored['records'][1]['end_at']) == origin + dt.timedelta(minutes=40)
    assert instant(restored['current']['start_at']) == origin + dt.timedelta(minutes=60)
    assert restored['current']['task_id'] is None
    # Lost local storage is recovered only from saved history; old retries never revive it.
    assert tracking.post('/activity/commands', json=operations[0]).json()['current'] == restored['current']


def test_offline_intent_cannot_use_other_device_predecessor_or_overlap_history(tracking):
    initial = tracking.get('/activity').json()
    start = command(initial, 'start')
    saved = tracking.post('/activity/commands', json=start).json()
    other = command(initial, 'stop', device='other', predecessor_id=start['operation_id'])
    assert tracking.post('/activity/commands', json=other).json()['acknowledgement']['outcome'] == 'conflict'
    current = tracking.get('/activity').json()
    at = initial['server_at']
    invalid = command(current, 'stop', sequence=2, effective={'mode': 'instant', 'at': at}, action_at=at)
    assert tracking.post('/activity/commands', json=invalid).status_code == 422
    assert tracking.get('/activity').json()['current'] == saved['current']


@pytest.mark.parametrize("mode", ["instant", "server_now"])
def test_removed_describe_is_rejected_without_changing_activity(tracking, mode):
    initial = tracking.get("/activity").json()
    first = tracking.post("/activity/commands", json=command(initial, "start", selection_snapshot=True)).json()
    reading = tracking.post("/task-types", json={"name": "reading"}).json()
    effective = {"mode": mode}
    if mode == "instant":
        effective["at"] = first["current"]["start_at"]
    obsolete = command(first, "describe", sequence=2, task_type_id=reading["id"], name="Chapter", effective=effective)
    for _ in range(2):
        result = tracking.post("/activity/commands", json=obsolete)
        assert result.status_code == 422
        assert any(error["loc"] == ["body", "kind"] for error in result.json()["detail"])
        saved = tracking.get("/activity").json()
        assert saved["current"] == first["current"]
        assert saved["records"] == first["records"]
        assert saved["cursor"] == first["cursor"]
    stopped = tracking.post("/activity/commands", json=command(saved, "stop", sequence=3))
    assert stopped.status_code == 200
    assert stopped.json()["current"] is None


def test_named_manual_type_choice_is_distinct_from_inference_or_clear(tracking):
    from sqlalchemy.orm import Session

    from app.db.session import get_engine
    from app.models.activity import ActivityOperation

    from app.services.task_type_service import get_or_create_unspecified

    with Session(get_engine()) as db:
        get_or_create_unspecified(db)
        db.commit()
    work = tracking.post("/task-types", json={"name": "Work"}).json()["id"]
    first = tracking.get("/activity").json()
    selected = command(first, "start", name="Planning", task_type_id=work)
    after = tracking.post("/activity/commands", json=selected).json()
    auto = command(after, "switch", 2, name="Work")
    after = tracking.post("/activity/commands", json=auto).json()
    neutral = next(t["id"] for t in after["task_types"] if t["name"] == "unspecified")
    cleared = command(after, "switch", 3, name="Planning", task_type_id=neutral)
    assert tracking.post("/activity/commands", json=cleared).status_code == 200
    with Session(get_engine()) as db:
        assert db.get(ActivityOperation, selected["operation_id"]).intent["type_choice"] == {
            "kind": "selection", "source": selected["operation_id"], "previous_id": None, "chosen_id": work}
        for op in (auto, cleared):
            assert "type_choice" not in db.get(ActivityOperation, op["operation_id"]).intent


@pytest.mark.parametrize("move", [True, False])
def test_reviewed_type_cleanup_only_changes_plans(tracking, move):
    from tests.test_task_types_api import delete_type

    source = tracking.post("/task-types", json={"name": "reading"}).json()["id"]
    target = tracking.post("/task-types", json={"name": "study"}).json()["id"]
    saved = tracking.post("/activity/commands", json=command(
        tracking.get("/activity").json(), "start", task_type_id=target,
    )).json()
    day = "/days/2027-01-03"
    tracking.get(day)
    plan = tracking.post(f"{day}/blocks", json={
        "lane": "planned", "task_type_id": source, "start_minute": 540, "end_minute": 585,
    }).json()["planned_blocks"][0]
    options = {"migrate_blocks_to": target} if move else {"cascade_blocks": True}
    response = delete_type(tracking, source, **options)
    assert response.status_code == 204, response.text
    assert source not in [row["id"] for row in tracking.get("/task-types").json()]
    plans = tracking.get(day).json()["planned_blocks"]
    assert [(p["id"], p["task_type_id"]) for p in plans] == ([(plan["id"], target)] if move else [])
    assert tracking.get("/activity").json()["current"] == saved["current"]
