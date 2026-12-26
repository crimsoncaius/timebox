"""One Planned Block saved across midnight through the exact start_at/end_at patch (#142)."""

from __future__ import annotations

import datetime as dt

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import get_engine
from app.models.activity import ActivityState
from app.models.time_block import BlockLane, TimeBlock
from app.services import day_service

FRI, SAT = dt.date(2026, 11, 13), dt.date(2026, 11, 14)


def at(text: str) -> dt.datetime:
    return dt.datetime.fromisoformat(text)


def plan(client, date, start, end, name="Reading"):
    task_type = client.post("/task-types", json={"name": name}).json()["id"]
    saved = client.post(f"/days/{date}/blocks", json={"task_type_id": task_type, "start_minute": start, "end_minute": end})
    assert saved.status_code == 200, saved.text
    return next(b["id"] for b in saved.json()["planned_blocks"] if b["start_minute"] == start)


def shown(client, date, block_id):
    day = client.get(f"/days/{date}").json()
    return day, next((b for b in day["time_blocks"] if b["id"] == block_id), None)


def planned_rows():
    # SQLite returns naive UTC. PostgreSQL returns aware values in the session timezone.
    def instant(value):
        return value.replace(tzinfo=dt.UTC) if value is not None and value.tzinfo is None else value

    with Session(get_engine()) as db:
        rows = db.scalars(select(TimeBlock).where(TimeBlock.lane == BlockLane.planned))
        return [(row.id, instant(row.start_at), instant(row.end_at)) for row in rows]


def test_grid_plan_extends_past_midnight_as_one_exact_record(client):
    block = plan(client, FRI, 1350, 1410)
    response = client.patch(f"/days/{FRI}/blocks/{block}",
                            json={"start_at": "2026-11-13T22:30:00Z", "end_at": "2026-11-14T00:45:00Z"})
    assert response.status_code == 200, response.text
    assert response.json()["date"] == str(FRI)

    (row,) = planned_rows()
    assert row[0] == block
    friday, on_friday = shown(client, FRI, block)
    saturday, on_saturday = shown(client, SAT, block)
    assert [b["id"] for b in response.json()["time_blocks"]] == [block]
    for view in (on_friday, on_saturday):
        assert (at(view["start_at"]), at(view["end_at"])) == (at("2026-11-13T22:30:00Z"), at("2026-11-14T00:45:00Z"))
        assert view["duration_minutes"] == 135
    assert (on_friday["start_minute"], on_friday["end_minute"], on_friday["minutes_in_day"]) == (1350, 1440, 90)
    assert (on_saturday["start_minute"], on_saturday["end_minute"], on_saturday["minutes_in_day"]) == (0, 45, 45)
    assert (friday["planned_minutes"], saturday["planned_minutes"]) == (90, 45)
    assert [client.get(f"/days/{d}/summary").json()["planned_minutes"] for d in (FRI, SAT)] == [90, 45]
    month = client.get(f"/days/chronicle?month={FRI:%Y-%m}").json()["days"]
    assert [(d["date"], d["planned_count"], d["planned_minutes"]) for d in month] == [(str(FRI), 1, 90), (str(SAT), 1, 45)]


def test_exact_plan_moves_back_across_midnight(client):
    block = plan(client, SAT, 15, 60)
    exact = {"start_at": "2026-11-14T00:15:00Z", "end_at": "2026-11-14T01:00:00Z"}
    assert client.patch(f"/days/{SAT}/blocks/{block}", json=exact).status_code == 200
    moved = client.patch(f"/days/{SAT}/blocks/{block}",
                         json={"start_at": "2026-11-13T23:45:00Z", "end_at": "2026-11-14T00:30:00Z"})
    assert moved.status_code == 200, moved.text

    assert planned_rows() == [(block, at("2026-11-13T23:45:00Z"), at("2026-11-14T00:30:00Z"))]
    _, on_friday = shown(client, FRI, block)
    _, on_saturday = shown(client, SAT, block)
    assert (on_friday["start_minute"], on_friday["end_minute"], on_friday["minutes_in_day"]) == (1425, 1440, 15)
    assert (on_saturday["start_minute"], on_saturday["end_minute"], on_saturday["minutes_in_day"]) == (0, 30, 30)
    assert moved.json()["planned_minutes"] == 30


def test_second_day_move_keeps_both_exact_endpoints_on_one_record(client):
    block = plan(client, FRI, 1350, 1410)
    original = {"start_at": "2026-11-13T22:30:12.123456Z", "end_at": "2026-11-14T00:45:12.123456Z"}
    assert client.patch(f"/days/{FRI}/blocks/{block}", json=original).status_code == 200
    moved = {"start_at": "2026-11-13T23:30:12.123456Z", "end_at": "2026-11-14T01:45:12.123456Z"}
    assert client.patch(f"/days/{SAT}/blocks/{block}", json=moved).status_code == 200
    assert planned_rows() == [(block, at(moved["start_at"]), at(moved["end_at"]))]
    for date in (FRI, SAT):
        _, view = shown(client, date, block)
        assert view["duration_minutes"] == 135
        assert all(at(view[key]) == at(value) for key, value in moved.items())


def test_second_day_time_guard_compares_whole_instants_including_microseconds(client):
    block = plan(client, FRI, 1350, 1410)
    original = {"start_at": "2026-11-13T22:30:12.123456Z", "end_at": "2026-11-14T00:45:12.123456Z"}
    assert client.patch(f"/days/{FRI}/blocks/{block}", json=original).status_code == 200
    latest = {**original, "start_at": "2026-11-13T22:30:12.123457Z"}
    assert client.patch(f"/days/{FRI}/blocks/{block}", json=latest).status_code == 200

    path = f"/days/{SAT}/blocks/{block}"
    edit = {**original, "end_at": "2026-11-14T01:00:00Z", "expected_times": {**original, "timezone": "UTC"}}
    assert client.patch(path, json=edit).status_code == 409
    assert planned_rows() == [(block, at(latest["start_at"]), at(latest["end_at"]))]
    reviewed = {**latest, "end_at": edit["end_at"], "expected_times": {**latest, "timezone": "UTC"}}
    assert client.patch(path, json=reviewed).status_code == 200
    assert planned_rows() == [(block, at(latest["start_at"]), at(edit["end_at"]))]


def test_locked_overnight_lookup_rechecks_which_date_the_plan_covers(client):
    block = plan(client, FRI, 1350, 1410)
    original = {"start_at": "2026-11-13T22:30:00Z", "end_at": "2026-11-14T00:45:00Z"}
    assert client.patch(f"/days/{FRI}/blocks/{block}", json=original).status_code == 200
    with Session(get_engine()) as db:
        friday = day_service.get_day_by_date(db, FRI)
        saturday = day_service.get_day_by_date(db, SAT)
        assert friday.time_blocks[0].id == block
        # Simulate a Saturday writer moving the plan off Friday after Friday
        # loaded its blocks but before it acquired the lock on this row.
        db.execute(TimeBlock.__table__.update().where(TimeBlock.id == block).values(
            day_id=saturday.id, start_minute=60, end_minute=120,
            start_at=at("2026-11-14T01:00:00Z"), end_at=at("2026-11-14T02:00:00Z"),
        ))
        assert day_service.get_block(db, friday, block, for_update=True) is None


def test_overlap_with_a_plan_on_the_next_date_changes_nothing(client):
    block = plan(client, FRI, 1320, 1380)
    plan(client, SAT, 30, 60, name="Sleep")
    before = [client.get(f"/days/{d}").json()["time_blocks"] for d in (FRI, SAT)]
    response = client.patch(f"/days/{FRI}/blocks/{block}",
                            json={"start_at": "2026-11-13T22:00:00Z", "end_at": "2026-11-14T00:45:00Z"})
    assert response.status_code == 422
    assert response.json()["detail"] == "Block overlaps another block in the same lane"
    assert [client.get(f"/days/{d}").json()["time_blocks"] for d in (FRI, SAT)] == before
    assert all(start is None for _, start, _ in planned_rows())


@pytest.mark.parametrize(("body", "rule"), [
    ({"start_at": "2026-11-13T22:30:00Z"}, "Send start_at and end_at together"),
    ({"end_at": "2026-11-14T00:45:00Z"}, "Send start_at and end_at together"),
    ({"start_at": None, "end_at": None}, "Send start_at and end_at together"),
    ({"start_at": "2026-11-13T22:30:00Z", "end_at": "2026-11-14T00:45:00Z", "start_minute": 1350},
     "Send either start_at and end_at or date, start_minute and end_minute"),
    ({"start_at": "2026-11-13T22:30:00Z", "end_at": "2026-11-14T00:45:00Z", "date": str(SAT)},
     "Send either start_at and end_at or date, start_minute and end_minute"),
    ({"start_at": "2026-11-13T22:30:00Z", "end_at": "2026-11-13T22:30:00Z"}, "Planned Block end must be after its start"),
    ({"start_at": "2026-11-13T22:30:00Z", "end_at": "2026-11-15T00:45:00Z"}, "A Planned Block can last at most 24 hours"),
    ({"start_at": "2026-11-13T22:30:00", "end_at": "2026-11-14T00:45:00"}, "timezone"),
])
def test_invalid_exact_interval_patch_names_the_rule(client, body, rule):
    block = plan(client, FRI, 1350, 1410)
    response = client.patch(f"/days/{FRI}/blocks/{block}", json=body)
    assert response.status_code == 422
    assert rule in response.text
    assert planned_rows() == [(block, None, None)]


def test_spring_forward_interval_is_stored_as_given(client):
    with Session(get_engine()) as db:
        db.add(ActivityState(id=1, reporting_timezone="Europe/London"))
        db.commit()
    saturday, sunday = dt.date(2026, 3, 28), dt.date(2026, 3, 29)
    block = plan(client, saturday, 1380, 1410)
    response = client.patch(f"/days/{saturday}/blocks/{block}",
                            json={"start_at": "2026-03-28T23:00:00+00:00", "end_at": "2026-03-29T02:30:00+01:00"})
    assert response.status_code == 200, response.text

    assert planned_rows() == [(block, at("2026-03-28T23:00:00Z"), at("2026-03-29T01:30:00Z"))]
    _, on_saturday = shown(client, saturday, block)
    _, on_sunday = shown(client, sunday, block)
    assert on_saturday["duration_minutes"] == 150
    assert (on_saturday["start_minute"], on_saturday["end_minute"], on_saturday["minutes_in_day"]) == (1380, 1440, 60)
    # Sunday lost 01:00-02:00 BST, so 00:00 GMT to 02:30 BST is 90 elapsed minutes.
    assert (on_sunday["start_minute"], on_sunday["end_minute"], on_sunday["minutes_in_day"]) == (0, 150, 90)


def test_minute_resize_enforces_the_whole_overnight_limit(client):
    block = plan(client, FRI, 1200, 1290)
    original = {"start_at": "2026-11-13T20:00:00Z", "end_at": "2026-11-14T04:00:00Z"}
    client.patch(f"/days/{FRI}/blocks/{block}", json=original).raise_for_status()
    path = f"/days/{SAT}/blocks/{block}"
    assert client.patch(path, json={"end_minute": 1201}).status_code == 422
    assert shown(client, SAT, block)[1]["duration_minutes"] == 480
    client.patch(path, json={"end_minute": 1200}).raise_for_status()
    assert shown(client, FRI, block)[1]["duration_minutes"] == 1440
    assert client.patch(f"/days/{FRI}/blocks/{block}", json={"start_minute": 1199}).status_code == 422
    assert shown(client, SAT, block)[1]["duration_minutes"] == 1440


@pytest.fixture
def spring_day():
    with Session(get_engine()) as db:
        db.add(ActivityState(id=1, reporting_timezone="America/New_York"))
        db.commit()
    return dt.date(2026, 3, 8)


def test_grid_move_across_gap_preserves_a_positive_span(client, spring_day):
    previous = spring_day - dt.timedelta(days=1)
    block = plan(client, previous, 150, 210)
    client.patch(f"/days/{previous}/blocks/{block}", json={"date": str(spring_day)}).raise_for_status()
    assert shown(client, previous, block)[1] is None
    saved = shown(client, spring_day, block)[1]
    assert (saved["start_minute"], saved["end_minute"], saved["duration_minutes"]) == (210, 270, 60)


def test_grid_move_checks_overlap_after_spring_projection(client, spring_day):
    previous = spring_day - dt.timedelta(days=1)
    block = plan(client, previous, 170, 190)
    other = plan(client, spring_day, 240, 270, "Run")
    response = client.patch(f"/days/{previous}/blocks/{block}", json={"date": str(spring_day)})
    assert response.status_code == 422
    assert shown(client, previous, block)[1]["duration_minutes"] == 20
    assert shown(client, spring_day, block)[1] is None
    assert shown(client, spring_day, other)[1]["duration_minutes"] == 30


def test_plan_batch_checks_elapsed_intervals_before_saving_any_task(client, spring_day):
    tasks = [client.post("/tasks", json={"title": title, "ready_to_plan": True}).json() for title in ("Read", "Run")]
    placements = [
        {"date": str(spring_day), "task_id": task["id"], "start_minute": start, "end_minute": start + 30}
        for task, start in zip(tasks, [120, 180], strict=True)
    ]
    for order in (placements, placements[::-1]):
        assert client.post("/days/plan", json={"placements": order}).status_code == 422
        assert not client.get(f"/days/{spring_day}").json()["planned_blocks"]
        assert all(client.get(f"/tasks/{task['id']}").json()["ready_to_plan"] for task in tasks)
    placements[1].update(start_minute=210, end_minute=240)
    client.post("/days/plan", json={"placements": placements}).raise_for_status()
    saved = client.get(f"/days/{spring_day}").json()["planned_blocks"]
    assert [(b["start_minute"], b["end_minute"]) for b in saved] == [(180, 210), (210, 240)]


@pytest.mark.parametrize("zone, expected", [
    ("UTC", [FRI, SAT]),
    ("Asia/Singapore", [SAT]),
    ("America/Los_Angeles", [FRI]),
])
def test_task_dates_follow_exact_plan_on_each_reporting_day(client, zone, expected):
    kind = client.post("/task-types", json={"name": "Reading"}).json()["id"]
    task = client.post("/tasks", json={"title": "Read", "task_type_id": kind}).json()["id"]
    saved = client.post(f"/days/{FRI}/blocks", json={
        "task_type_id": kind, "task_id": task, "start_minute": 1380, "end_minute": 1410,
    })
    block = saved.json()["planned_blocks"][0]["id"]
    edit = client.patch(f"/days/{FRI}/blocks/{block}", json={
        "start_at": f"{FRI}T23:00:00Z", "end_at": f"{SAT}T00:30:00Z",
    })
    assert edit.status_code == 200, edit.text
    with Session(get_engine()) as db:
        db.merge(ActivityState(id=1, reporting_timezone=zone))
        db.commit()
    assert [day for day in (FRI, SAT) if shown(client, day, block)[1]] == expected
    edit = client.patch(f"/days/{expected[-1]}/blocks/{block}", json={"note": "Keep the dates"})
    assert edit.status_code == 200, edit.text
    assert client.get(f"/tasks/{task}").json()["planned_dates"] == list(map(str, expected))
    assert client.get("/tasks").json()["items"][0]["planned_dates"] == list(map(str, expected))
    counts = {row["date"]: row["block_count"] for row in client.get("/days").json()}
    for day in (FRI, SAT):
        assert counts[str(day)] == int(day in expected)
