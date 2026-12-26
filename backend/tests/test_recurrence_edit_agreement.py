"""Agreement between saved recurrence rules, projected dates and actual Day plans."""

import pytest
import time_machine

from tests.test_recurrence import _daily_body


def plans(client, date):
    return sorted(b["start_minute"] for b in client.get(f"/days/{date}").json()["planned_blocks"])


SLOT = {"start_minute": 540, "end_minute": 570}


@time_machine.travel("2026-12-26T09:00:00+00:00", tick=False)
@pytest.mark.parametrize("change", [{"end_date": "2026-12-31"}, {"cycle_limit": 4}])
def test_extending_only_the_end_does_not_move_plans(client, change):
    original = _daily_body("2026-12-21", interval=3, confirm_backfill=True,
                           preplanning_schedule={"slots": [SLOT]})
    created = client.post("/recurring-templates", json=original).json()
    path = f"/recurring-templates/{created['id']}"
    assert plans(client, "2026-12-27") == [540]
    client.patch(path, json=change).raise_for_status()
    expected = ["2026-12-27", "2026-12-30"]
    assert [w["start"] for w in client.get(path).json()["upcoming"]] == expected
    assert plans(client, "2026-12-26") == []
    assert all(plans(client, date) == [540] for date in expected)


@time_machine.travel("2026-12-26T09:00:00+00:00", tick=False)
@pytest.mark.parametrize("change, last", [
    ({"interval": 2}, "2026-12-30"),
    ({"interval": 1, "frequency": "weekly", "weekdays": [5]}, "2027-01-09"),
    ({"interval": 1, "frequency": "monthly", "month_day": 26}, "2027-02-26"),
])
def test_calendar_limit_starts_at_saved_generation_anchor(client, change, last):
    created = client.post("/recurring-templates", json=_daily_body(
        "2026-09-26", interval=7, confirm_backfill=True, preplanning_schedule={"slots": [SLOT]},
    )).json()
    path = f"/recurring-templates/{created['id']}"
    # Weekly planned slots have to identify their weekday.
    if change.get("frequency") == "weekly":
        change = {**change, "preplanning_schedule": {"slots": [{**SLOT, "weekday": 5}]}}
    client.patch(path, json={**change, "cycle_limit": 3}).raise_for_status()
    saved = client.get(path).json()
    assert saved["upcoming"][-1]["start"] == last
    calendar = client.get(f"{path}/calendar?month={last[:-2]}01").json()
    assert calendar["month"] == calendar["last_month"] == last[:-2] + "01"
    assert last in calendar["upcoming"]


@time_machine.travel("2026-12-26T09:00:00+00:00", tick=False)
@pytest.mark.parametrize("deleted", [True, False])
def test_keyless_schedule_retries_preserve_each_slots_exceptions(client, deleted):
    date = "2026-12-27"
    created = client.post("/recurring-templates", json=_daily_body(
        date, cycle_limit=2, preplanning_schedule={"slots": [SLOT, {"start_minute": 900, "end_minute": 930}]},
    )).json()
    path = f"/recurring-templates/{created['id']}"
    original_key = created["preplanning_schedule"]["slots"][0]["key"]
    morning = next(b for b in client.get(f"/days/{date}").json()["planned_blocks"] if b["start_minute"] == 540)
    block = f"/days/{date}/blocks/{morning['id']}"
    if deleted:
        client.delete(block).raise_for_status()
    else:
        client.patch(block, json={"start_minute": 600, "end_minute": 630}).raise_for_status()
    schedule = {"slots": [SLOT, {"start_minute": 960, "end_minute": 990}]}
    keys = None
    for _ in range(4):
        client.patch(path, json={"preplanning_mode": "planned_time", "preplanning_schedule": schedule}).raise_for_status()
        saved = client.get(path).json()["preplanning_schedule"]["slots"]
        assert plans(client, date) == ([960] if deleted else [600, 960])
        assert plans(client, "2026-12-28") == [540, 960]
        assert saved[0]["key"] == original_key
        if keys is None:
            keys = [s["key"] for s in saved]
        assert [s["key"] for s in saved] == keys
