"""Read and correct Habit history against the occurrence that owns the cell."""

import datetime as dt

import pytest
import time_machine
from sqlalchemy.orm import Session

from app.db.session import get_engine
from app.models.activity import ActivityState
from tests.test_habits import create, occurrence_for, row, week
from tests.test_quota_lifecycle import quota


def change_zone(zone):
    with Session(get_engine()) as db:
        db.merge(ActivityState(id=1, reporting_timezone=zone))
        db.commit()


@time_machine.travel("2026-12-26T01:15:00+00:00", tick=False)
@pytest.mark.parametrize("mode", ["scheduled", "quota"])
def test_return_to_an_unfinished_period_after_zone_change(client, mode):
    friday = dt.date(2026, 12, 25)
    key = create(client, mode=mode, frequency="daily", weekdays=[], start_date=str(friday),
                 **({"quota_count": 2} if mode == "quota" else {}))
    with Session(get_engine()) as db:
        original = occurrence_for(db, key, friday)
        assert original.skipped
        task_id = original.task_id
    for zone, expected in [("America/New_York", True), ("UTC", False), ("America/New_York", True)]:
        change_zone(zone)
        for params in ({}, {"planning_date": str(friday)}):
            tasks = client.get("/tasks", params=params).json()["items"]
            assert (task_id in {t["id"] for t in tasks}) == expected


@time_machine.travel("2026-12-26T12:00:00+00:00", tick=False)
def test_daily_correction_never_removes_a_neighboring_trackers_extra(client):
    change_zone("Asia/Singapore")
    key = create(client, mode="quota", frequency="daily", weekdays=[], quota_count=1)
    first, second = "2026-12-16", "2026-12-17"
    for date in (first, second, second):
        client.post(f"/habits/{key}/days/{date}").raise_for_status()
    with Session(get_engine()) as db:
        tracker = occurrence_for(db, key, dt.date.fromisoformat(second)).task_id
    client.post("/tasks/archive-completed", json={"task_ids": [tracker]}).raise_for_status()
    change_zone("America/Los_Angeles")
    client.delete(f"/habits/{key}/days/{first}").raise_for_status()
    days = row(week(client, dt.date.fromisoformat(first)), key)["days"]
    assert [d["count"] for d in days[2:4]] == [0, 2]
    assert not days[3]["tickable"]


@time_machine.travel("2026-12-16T12:00:00+00:00", tick=False)
def test_changed_quota_frequency_uses_one_tracker_for_day_total_and_remove(client):
    series, old = quota(client, 3, frequency="weekly")
    key, date = series["id"], series["start_date"]
    path = f"/habits/{key}/days/{date}"
    for _ in range(2):
        client.post(path).raise_for_status()
    client.patch(f"/recurring-templates/{key}", json={"frequency": "monthly"}).raise_for_status()
    for action, expected in [(None, 0), ("POST", 1), ("DELETE", 0)]:
        if action:
            client.request(action, path).raise_for_status()
        habit = row(week(client, dt.date.fromisoformat(date)), key)
        assert habit["days"][2]["count"] == habit["total"]["done"] == expected
        sessions = client.get(f"/tasks/{old['id']}").json()["session_tasks"]
        assert [t["status"] for t in sessions] == ["completed", "completed", "open"]


@time_machine.travel("2026-12-26T12:00:00+00:00", tick=False)
@pytest.mark.parametrize("frequency, start, end", [
    ("weekly", "2026-12-28", "2027-01-03"), ("monthly", "2027-01-01", "2027-01-31"),
])
def test_protected_quota_session_follows_extended_period(client, frequency, start, end):
    series, tracker = quota(client, start_date=start)
    first, second = tracker["session_tasks"]
    client.patch(f"/tasks/{first['id']}", json={"description": "Use lane 3"}).raise_for_status()
    client.patch(f"/recurring-templates/{series['id']}", json={"frequency": frequency}).raise_for_status()
    saved = client.get(f"/tasks/{tracker['id']}").json()
    assert saved["quota_period_end"] == end
    assert saved["session_tasks"][0]["description"] == "Use lane 3"
    assert all(s["deadline_date"] == end for s in saved["session_tasks"])
    client.post(f"/days/{end}/blocks", json={
        "task_id": second["id"], "start_minute": 600, "end_minute": 630,
    }).raise_for_status()
    with time_machine.travel(end + "T09:00:00+00:00", tick=False):
        assert client.get("/tasks").json()["items"][0]["id"] == tracker["id"]


@time_machine.travel("2026-12-26T12:00:00+00:00", tick=False)
@pytest.mark.parametrize("edit", [{"end_date": "2027-02-01"}, {"frequency": "weekly", "weekdays": [1]}])
def test_old_period_and_item_remain_correctable_after_schedule_edit(client, edit):
    start, date = dt.date(2026, 12, 14), "2026-12-16"
    key = create(client, frequency="daily", weekdays=[], start_date=str(start), checklist_titles=["Journal"])
    item = row(week(client, start), key)["items"][0]["item_id"]
    root_path = f"/habits/{key}/days/{date}"
    item_path = f"/habits/{key}/items/{item}/days/{date}"
    for path in (item_path, root_path):
        client.post(path).raise_for_status()
    client.patch(f"/recurring-templates/{key}", json=edit).raise_for_status()
    saved = week(client, start)
    assert saved["week_start"] == str(start)
    habit = row(saved, key)
    assert habit["days"][2]["state"] == habit["items"][0]["days"][2]["state"] == "met"
    for path in (root_path, item_path):
        client.delete(path).raise_for_status()
    corrected = row(week(client, start), key)
    assert corrected["days"][2]["state"] == corrected["items"][0]["days"][2]["state"] == "missed"


@time_machine.travel("2026-12-26T12:00:00+00:00", tick=False)
def test_extended_tracker_keeps_custom_deadline_and_linked_plan(client):
    start = "2026-12-28"
    series, tracker = quota(client, start_date=start)
    first, second = tracker["session_tasks"]
    client.patch(f"/tasks/{first['id']}", json={"deadline_date": None}).raise_for_status()
    client.post(f"/days/{start}/blocks", json={
        "task_id": first["id"], "start_minute": 300, "end_minute": 320, "note": "Pool",
    }).raise_for_status()
    original = client.get(f"/days/{start}").json()["planned_blocks"][0]
    client.patch(f"/recurring-templates/{series['id']}", json={"frequency": "weekly"}).raise_for_status()
    saved = client.get(f"/tasks/{tracker['id']}").json()["session_tasks"]
    assert [(s["id"], s["deadline_date"]) for s in saved] == [(first["id"], None), (second["id"], "2027-01-03")]
    plan = client.get(f"/days/{start}").json()["planned_blocks"][0]
    assert (plan["id"], plan["task_id"], plan["note"]) == (original["id"], first["id"], "Pool")


@time_machine.travel("2026-12-26T12:00:00+00:00", tick=False)
@pytest.mark.parametrize("limit", [{"end_date": "2026-11-30"}, {"cycle_limit": 1}, {}])
def test_split_week_total_uses_last_active_month(client, limit):
    key = create(client, mode="quota", frequency="monthly", weekdays=[], quota_count=2,
                 start_date="2026-11-01", **limit)
    for _ in range(2):
        client.post(f"/habits/{key}/days/2026-11-30").raise_for_status()
    habit = row(week(client, dt.date(2026, 11, 30)), key)
    total = habit["total"]
    assert habit["days"][0]["count"] == 2
    assert (total["month"], total["done"], total["tone"]) == (
        ("2026-11-01", 2, "met") if limit else ("2026-12-01", 0, "open")
    )


@time_machine.travel("2026-12-26T12:00:00+00:00", tick=False)
def test_quota_count_edit_keeps_earlier_days_of_same_period(client):
    key = create(client, mode="quota", frequency="weekly", weekdays=[], quota_count=2,
                 start_date="2026-12-21")
    path = f"/habits/{key}/days/2026-12-22"
    client.post(path).raise_for_status()
    client.patch(f"/recurring-templates/{key}", json={"quota_count": 3}).raise_for_status()
    assert row(week(client, dt.date(2026, 12, 21)), key)["days"][1]["count"] == 1
    client.delete(path).raise_for_status()
