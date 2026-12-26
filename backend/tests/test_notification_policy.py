import datetime as dt
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.db.session import get_engine
from app.models.battle_plan import Task
from app.services import assistant_notifications as inbox
from app.services import command_receipts
from app.services import notification_occurrences as events
from app.services import notification_policy as policy
from tests.test_assistant import isolated_assistant  # noqa: F401
from tests.test_assistant_delivery import sim  # noqa: F401
from tests.test_assistant_notifications import chat, create, ref  # noqa: F401
from tests.test_battle_plan_api import create_block, create_task
from tests.test_habits import create as habit


def option(sim, name, value, platform="web", **kwargs):
    return sim.send(platform, "option", option=dict(name=name, value=value, **kwargs))["options"]


def setup(sim, monkeypatch):
    monkeypatch.setattr(inbox, "utc_now", lambda: sim.now)
    monkeypatch.setattr(command_receipts, "utc_now", lambda: sim.now)
    monkeypatch.setattr(events, "current_owner", SimpleNamespace(get=lambda: "alice"))
    sim.send("web", "join")
    return sim.devices["web"]["installation"]


def test_channel_inheritance_and_attention(sim, chat):
    for platform in ("web", "android", "ios"):
        sim.send(platform, "join")
    for seconds in (0, 3, 5, 10):
        assert option(sim, "duration", seconds)["duration"] == seconds
    for channel in ("banner", "centre", "system"):
        option(sim, "channel", False, category="answer", channel=channel)
        option(sim, "channel", False, category="question", channel=channel)
    option(sim, "channel", True, "android", category="answer", channel="centre", device=True)
    create(chat, "My day")
    create(chat, "Plan", ask={"prompt": "When?", "kind": "time"})
    for platform, device in sim.devices.items():
        snap = inbox.snapshot(device["installation"])
        assert snap["duration"] == 10
        assert len(snap["items"]) == (2 if platform == "android" else 1)
        assert snap["items"][0]["status"] == "question"
        assert not snap["channel_items"]
    assert not option(sim, "channel", None, "android", category="answer", channel="centre", device=True)[
        "overrides"
    ]["answer"]


def test_overnight_dst_and_start_weekday():
    tz = ZoneInfo("America/New_York")
    settings = {**policy.DEFAULT, "quiet": True, "days": [5], "end": "02:30"}
    assert policy.period(settings, dt.datetime(2026, 3, 8, 6, tzinfo=dt.UTC), tz) == dt.datetime(
        2026, 3, 8, 7, tzinfo=dt.UTC
    )
    assert not policy.period(settings, dt.datetime(2026, 3, 9, 3, tzinfo=dt.UTC), tz)
    settings["end"] = "01:30"
    assert policy.period(settings, dt.datetime(2026, 11, 1, 5, 45, tzinfo=dt.UTC), tz) == dt.datetime(
        2026, 11, 1, 6, 30, tzinfo=dt.UTC
    )


def test_catch_up_renders_once_and_excludes_private(sim, chat, monkeypatch):
    sim.now = sim.now.replace(hour=23, minute=0)
    installation = setup(sim, monkeypatch)
    option(sim, "quiet", True)
    create(chat, "Don't notify me")
    create(chat, "My day")
    assert not any(x["status"] == "digest" for x in inbox.snapshot(installation)["items"])
    sim.now += dt.timedelta(hours=8)
    row = inbox.snapshot(installation)["alert"]
    assert row["status"] == "digest" and row["detail"].startswith("1 unread")
    sim.send("web", "display", id=row["id"], version=row["version"])
    assert not inbox.snapshot(installation)["alert"]
    inbox.act("read", [ref(x) for x in inbox.snapshot()["items"]], None, None, None)
    assert not any(x["status"] == "digest" for x in inbox.snapshot(installation)["items"])


def test_task_claim_is_not_display_and_reschedule_invalidates(sim, client, monkeypatch):
    installation = setup(sim, monkeypatch)
    task = create_task(client, reminder_at=(sim.now + dt.timedelta(minutes=1)).isoformat())
    sim.now += dt.timedelta(minutes=30)
    row = inbox.snapshot(installation)["alert"]
    assert row["targets"][0]["id"] == task["id"]
    with Session(get_engine()) as db:
        assert not db.get(Task, task["id"]).reminder_delivered_at
    sim.send("web", "display", id=row["id"], version=row["version"])
    with Session(get_engine()) as db:
        assert db.get(Task, task["id"]).reminder_delivered_at
    assert not inbox.snapshot(installation)["alert"]
    client.patch(f"/tasks/{task['id']}", json={"reminder_at": None}).raise_for_status()
    assert not inbox.snapshot(installation)["items"]


def test_late_reminders_are_missed(sim, client, monkeypatch):
    installation = setup(sim, monkeypatch)
    task = create_task(client, reminder_at=(sim.now + dt.timedelta(minutes=1)).isoformat())
    sim.now += dt.timedelta(minutes=32)
    assert not inbox.snapshot(installation)["items"]
    with Session(get_engine()) as db:
        assert db.get(Task, task["id"]).reminder_skipped_at


def test_planning_and_block_reminders(sim, client, monkeypatch):
    sim.now = sim.now.replace(hour=9, minute=0, second=15)
    installation = setup(sim, monkeypatch)
    option(sim, "planning", True)
    option(sim, "block", True)
    day = sim.now.date().isoformat()
    kind = client.post("/task-types", json={"name": "Focus"}).json()["id"]
    create_block(client, day, create_task(client)["id"], kind, start_minute=545)
    rows = inbox.snapshot(installation)["items"]
    assert {row["status"] for row in rows} == {"planning", "block"}
    option(sim, "lead", 0)
    assert [row["status"] for row in inbox.snapshot(installation)["items"]] == ["planning"]


def test_habit_is_opt_in_and_another_device_completes(sim, client, monkeypatch):
    installation = setup(sim, monkeypatch)
    key = habit(client, weekdays=list(range(7)))
    day = sim.now.date().isoformat()
    client.get("/habits?week=" + day).raise_for_status()
    option(sim, "channel", True, category="habit", channel="banner")
    assert not inbox.snapshot(installation)["items"]
    option(sim, "habit", sim.now.strftime("%H:%M"), category=str(key))
    row = inbox.snapshot(installation)["alert"]
    assert row["targets"][0]["date"] == day
    client.post(f"/habits/{key}/days/{day}").raise_for_status()
    assert not inbox.snapshot(installation)["items"]


def test_ineligible_foreground_leaves_reminder_for_another_device(sim, client, monkeypatch):
    web = setup(sim, monkeypatch)
    sim.now += dt.timedelta(seconds=1)
    sim.send("ios", "join")
    option(sim, "channel", False, "ios", category="task", channel="banner", device=True)
    create_task(client, reminder_at=(sim.now + dt.timedelta(minutes=1)).isoformat())
    sim.now += dt.timedelta(minutes=1)
    assert not inbox.snapshot(sim.devices["ios"]["installation"])["alert"]
    assert inbox.snapshot(web)["alert"]["category"] == "task"


def test_system_handoff_is_not_presentation(sim, client, monkeypatch):
    from app.services import assistant_delivery as delivery

    setup(sim, monkeypatch)
    sim.send("web", "away")
    sim.add("ios")
    item = create_task(client, reminder_at=(sim.now + dt.timedelta(minutes=1)).isoformat())
    sim.now += dt.timedelta(seconds=61)
    (lease,) = sim.next()
    packet = lease[2].data
    assert packet["text"] == "Task reminder."
    assert delivery.current(lease)
    delivery.complete(lease, "accepted")
    with Session(get_engine()) as db:
        assert not db.get(Task, item["id"]).reminder_delivered_at
    sim.send("ios", "display", id=packet["id"], version=packet["version"])
    with Session(get_engine()) as db:
        assert db.get(Task, item["id"]).reminder_delivered_at
    client.patch(f"/tasks/{item['id']}", json={"reminder_at": None}).raise_for_status()
    (withdraw,) = sim.next()
    assert withdraw[2].data["withdraw"]
    assert not inbox.snapshot()["links"]


def test_import_once_and_exceptions(sim, monkeypatch):
    import uuid

    from app.services import assistant_delivery as delivery

    monkeypatch.setattr(delivery, "current_owner", SimpleNamespace(get=lambda: uuid.UUID(int=3)))
    legacy = dict(
        planning=True,
        planning_time="08:30",
        daily_review=False,
        daily_review_time="18:00",
        block=True,
        lead=15,
    )
    sim.send("web", "join", legacy=legacy)
    options = sim.send("web", "settings")["options"]
    assert options["planning_time"] == "08:30" and options["lead"] == 15
    option(sim, "block", False)
    sim.send("web", "join", legacy=legacy)
    assert not sim.send("web", "settings")["options"]["block"]
    at = dt.datetime(2026, 12, 25, 23, tzinfo=dt.UTC)
    config = {**policy.DEFAULT, "quiet": True, "exceptions": ["task"]}
    assert not policy.silenced(config, dict(status="task", updated_at=at), at, dt.UTC)
    assert policy.silenced(config, dict(status="habit", updated_at=at), at, dt.UTC)
