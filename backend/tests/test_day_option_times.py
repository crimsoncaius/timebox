"""Exact times and durations behind direct Day answers (#549, #553, #554, #555)."""
import datetime as dt
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.models.time_block import BlockLane, TimeBlock
from app.services import assistant_day_options as options
from app.services.assistant_tracking_v2 import ProposalError, first_after
from scripts import day_option_benchmark as suite
from scripts.assistant_baseline import TODAY
from scripts.day_ambient import snapshot
from scripts.day_scenarios import TYPES
from scripts.presentation_fixtures import instant
from tests.test_day_option_actions import asked_question, options_day  # noqa: F401

YESTERDAY = TODAY - dt.timedelta(days=1)
SPRING, FALL = dt.date(2027, 3, 14), dt.date(2027, 11, 7)


def ask(send, *, answer=None, **question):
    _, events = result = send("Change my day", steps=[
        dict(tool="ask_user", args=dict(prompt="Which time?", **question)),
        *([dict(answer=answer)] if answer else []),
    ])
    if not answer:
        assert asked_question(events)["direct_actions"]
    return result


def ask_choice(send, label, command, **kwargs):
    return ask(send, kind="single", choices=[
        dict(label=label, command=command), dict(label="Keep it", command=dict(action="keep_unchanged")),
    ], **kwargs)[0]


def ask_resize(send, **template):
    steps = [
        dict(tool="read_activity", args=dict(lane="planned", when=TODAY.isoformat())),
        dict(tool="ask_user", args=dict(kind="duration", prompt="How long should Reading last in total?",
                                        template=dict(action="resize_planned_block", block_id=1, **template))),
    ]
    run, events = send("Change Reading", steps=steps)
    assert asked_question(events)["direct_actions"]
    return run


def saved(events):
    assert events[-1][0] == "completed", events
    result = dict(events)["tracking_result"]
    assert result["undo_available"]
    return result


def undo(client, run):
    assert client.post(f"/assistant/runs/{run}/undo").raise_for_status().json()["status"] == "undone"


def new_york(client, engine):
    suite.setup_fixture("DP4", client, engine)
    client.put("/activity/reporting-timezone", json={"timezone": "America/New_York"}).raise_for_status()


def planned(client, date):
    """A fresh read of saved plans as UTC clock times and elapsed minutes."""
    def clock(value):
        return dt.datetime.fromisoformat(value).astimezone(dt.UTC).strftime("%d %H:%M")
    rows = client.get(f"/days/{date}").raise_for_status().json()["time_blocks"]
    return [(clock(row["start_at"]), clock(row["end_at"]), row["duration_minutes"]) for row in rows]


def record(engine, start, end, date=YESTERDAY):
    with Session(engine) as db:
        db.add(TimeBlock(lane=BlockLane.actual, task_type_id=TYPES["Reading"], activity_source="fixture-reading",
                         start_at=instant(date, start), end_at=instant(date, end)))
        db.commit()


def recordings(engine):
    return sorted(block[2:4] for block in snapshot(engine)["blocks"].values() if block[0] == "actual")


@pytest.mark.parametrize(("template", "answer", "end"), [
    ({}, "15 min", 975),
    ({}, "15 minutes", 975),
    ({}, "1 hour", 1020),
    (dict(change="total"), "45 minutes", 1005),
    (dict(change="extend"), "15 min", 1005),
    (dict(change="shorten"), "10 minutes", 980),
])
def test_resize_answer_means_what_the_question_asked(options_day, template, answer, end):  # noqa: F811
    client, engine, send, reply = options_day
    suite.setup_fixture("today_conflict", client, engine)
    before = snapshot(engine)
    run, events = reply(ask_resize(send, **template), answer)
    target, = saved(events)["block_targets"]
    assert (target["start_minute"], target["end_minute"]) == (960, end)
    assert snapshot(engine)["blocks"][1][2:] == (960, end, None, None)
    undo(client, run)
    assert snapshot(engine) == before


def test_shortening_a_block_does_not_conflict_with_the_next_plan(options_day):  # noqa: F811
    client, engine, send, reply = options_day
    suite.setup_fixture("today_conflict", client, engine)
    client.post(f"/days/{TODAY}/blocks", json=dict(
        start_minute=990, end_minute=1020, task_type_id=TYPES["Writing"])).raise_for_status()
    _, events = reply(ask_resize(send), "15 min")
    saved(events)
    assert sorted(b[2:4] for b in snapshot(engine)["blocks"].values()) == [(960, 975), (990, 1020)]


@pytest.mark.parametrize("picker", ["duration", "time"])
@pytest.mark.parametrize(("date", "minutes", "extra", "expected"), [
    (SPRING - dt.timedelta(days=1), 120, {}, ("13 06:30", "13 08:30", 120)),
    (SPRING, 120, {}, ("14 06:30", "14 08:30", 120)),
    (SPRING, 30, {}, ("14 06:30", "14 07:00", 30)),
    (FALL, 60, dict(start_occurrence="first"), ("07 05:30", "07 06:30", 60)),
    (FALL, 60, dict(start_occurrence="second"), ("07 06:30", "07 07:30", 60)),
    (FALL, 180, dict(start_occurrence="first"), ("07 05:30", "07 08:30", 180)),
])
def test_new_plan_keeps_the_chosen_duration_across_a_clock_change(
    options_day, picker, date, minutes, extra, expected,  # noqa: F811
):
    client, engine, send, reply = options_day
    new_york(client, engine)
    before = snapshot(engine)
    known = dict(start_minute=90) if picker == "duration" else dict(duration_minutes=minutes)
    run, _ = ask(send, kind=picker, template=dict(
        action="create_planned_block", date=date.isoformat(), name="Night class", task_type_id=TYPES["Study"],
        **known, **extra))
    run, events = reply(run, f"{minutes} minutes" if picker == "duration" else "01:30")
    saved(events)
    assert planned(client, date) == [expected]
    undo(client, run)
    assert snapshot(engine) == before


def test_repeated_start_time_is_clarified_then_saved(options_day):  # noqa: F811
    client, engine, send, reply = options_day
    new_york(client, engine)
    before = snapshot(engine)
    command = dict(action="create_planned_block", date=FALL.isoformat(), start_minute=90, name="Night class",
                   task_type_id=TYPES["Study"])
    run, _ = ask(send, kind="duration", template=command)
    question = dict(kind="single", prompt="01:30 happens twice that night. Which one?", choices=[
        dict(label=f"The {which} 01:30", command=dict(command, duration_minutes=60, start_occurrence=which))
        for which in ("first", "second")
    ])
    run, events = reply(run, "60 minutes", steps=[dict(tool="ask_user", args=question)])
    assert asked_question(events)["direct_actions"] and "tracking_result" not in dict(events)
    assert snapshot(engine) == before
    _, events = reply(run, "The second 01:30")
    saved(events)
    assert planned(client, FALL) == [("07 06:30", "07 07:30", 60)]


@pytest.mark.parametrize(("date", "start", "minutes", "reason"), [
    (FALL, 90, 60, "occurs twice"),
    (SPRING, 150, 60, "does not exist"),
    (SPRING, 90, 1350, "midnight"),
])
def test_duration_that_cannot_be_honored_names_the_problem(options_day, date, start, minutes, reason):  # noqa: F811
    client, engine, *_ = options_day
    new_york(client, engine)
    entry = options.find_matching_bound_action(dict(mode="template", kind="duration", template=dict(
        action="create_planned_block", date=date.isoformat(), start_minute=start, name="Night class")),
        f"{minutes} minutes", None)
    assert reason in options.bound_action_validation_error(entry, dt.datetime.now(dt.UTC), None)


@pytest.mark.parametrize(("date", "start", "end", "change", "answer", "expected"), [
    (SPRING, 90, 120, "total", "120 minutes", ("14 06:30", "14 08:30", 120)),
    (SPRING, 90, 180, "extend", "1 hour", ("14 06:30", "14 08:00", 90)),
    # Ends at the second 01:00, which only an exact interval can hold.
    (FALL, 30, 60, "total", "90 minutes", ("07 04:30", "07 06:00", 90)),
])
def test_resize_counts_elapsed_minutes_across_a_clock_change(
    options_day, date, start, end, change, answer, expected,  # noqa: F811
):
    client, engine, send, reply = options_day
    new_york(client, engine)
    client.post(f"/days/{date}/blocks", json=dict(
        start_minute=start, end_minute=end, task_type_id=TYPES["Study"])).raise_for_status()
    block_id = client.get(f"/days/{date}").json()["planned_blocks"][0]["id"]
    before = snapshot(engine)
    run, events = send("Change it", steps=[
        dict(tool="read_activity", args=dict(lane="planned", when=date.isoformat())),
        dict(tool="ask_user", args=dict(kind="duration", prompt="How long?", template=dict(
            action="resize_planned_block", block_id=block_id, change=change))),
    ])
    asked_question(events)
    run, events = reply(run, answer)
    saved(events)
    assert planned(client, date) == [expected]
    undo(client, run)
    assert snapshot(engine) == before


@pytest.mark.parametrize(("start", "end"), [
    (570, 600), (1290, 1320), (0, 30), (30, 60), (720, 750), (690, 780), (1410, 1440),
])
def test_backfill_choice_records_exactly_the_selected_time(options_day, start, end):  # noqa: F811
    client, engine, send, reply = options_day
    suite.setup_fixture("DP4", client, engine)
    before = snapshot(engine)
    run = ask_choice(send, "This one", dict(
        action="backfill_actual", date=YESTERDAY.isoformat(), start_minute=start, end_minute=end,
        task_type_paths=["Reading"]))
    run, events = reply(run, "This one")
    target, = saved(events)["block_targets"]
    assert (target["date"], target["start_minute"], target["end_minute"]) == (YESTERDAY.isoformat(), start, end)
    assert recordings(engine) == [(start - 1440, end - 1440)]
    undo(client, run)
    assert snapshot(engine)["blocks"] == before["blocks"]


def test_morning_and_evening_backfill_choices_stay_distinct(options_day):  # noqa: F811
    client, engine, send, reply = options_day
    suite.setup_fixture("DP4", client, engine)
    slots = {"09:30–10:00": (570, 600), "21:30–22:00": (1290, 1320)}
    for label, slot in slots.items():
        run, _ = ask(send, kind="single", choices=[
            dict(label=name, command=dict(action="backfill_actual", date=YESTERDAY.isoformat(), start_minute=start,
                                          end_minute=end, task_type_paths=["Reading"]))
            for name, (start, end) in slots.items() if slot == (start, end) or label == "09:30–10:00"
        ] + ([] if label == "09:30–10:00" else [dict(label="Skip", command=dict(action="keep_unchanged"))]))
        saved(reply(run, label)[1])
    assert recordings(engine) == [(570 - 1440, 600 - 1440), (1290 - 1440, 1320 - 1440)]


def test_question_saved_before_this_fix_still_records_the_morning(options_day):  # noqa: F811
    client, engine, *_ = options_day
    suite.setup_fixture("DP4", client, engine)
    entry = dict(kind="tracking", tool="propose_tracking", args=dict(
        action="backfill", date=YESTERDAY.isoformat(), hour=9, minute=30, duration_minutes=30, task_type_paths=["Reading"]))
    context = dict(reporting_timezone="Asia/Singapore", task_types=[dict(id=TYPES["Reading"], path="Reading")])
    proposal = options.build_tracking_proposal(entry, instant(TODAY, 900), context)
    assert dt.datetime.fromisoformat(proposal["start"]) == instant(YESTERDAY, 570)
    assert dt.datetime.fromisoformat(proposal["end"]) == instant(YESTERDAY, 600)


@pytest.mark.parametrize(("command", "expected"), [
    (dict(end_minute=1440), (1340, 1440)),
    (dict(end_minute=1439), (1340, 1439)),
    (dict(end_minute=1), (1340, 1441)),
    (dict(start_minute=620), (620, 1410)),
    (dict(start_minute=1380, end_minute=1440), (1380, 1440)),
])
def test_recording_correction_uses_the_selected_clock_time(options_day, command, expected):  # noqa: F811
    client, engine, send, reply = options_day
    suite.setup_fixture("DP4", client, engine)
    record(engine, 1340, 1410)
    block_id = max(snapshot(engine)["blocks"])
    before = snapshot(engine)
    run, events = send("Correct Reading", steps=[
        dict(tool="read_activity", args=dict(lane="actual", when=YESTERDAY.isoformat())),
        dict(tool="ask_user", args=dict(kind="single", prompt="When did it end?", choices=[
            dict(label="Correct it", command=dict(action="edit_actual", actual_block_id=block_id, **command)),
            dict(label="Keep it", command=dict(action="keep_unchanged")),
        ])),
    ])
    assert asked_question(events)["direct_actions"]
    assert snapshot(engine) == before
    run, events = reply(run, "Correct it")
    saved(events)
    assert recordings(engine) == [tuple(value - 1440 for value in expected)]
    undo(client, run)
    assert snapshot(engine)["blocks"] == before["blocks"]


def test_skipped_end_time_never_rolls_over_to_the_next_day():
    zone = "America/New_York"
    for minute in (30, 45):
        start = dt.datetime(2026, 3, 8, 1, minute, tzinfo=ZoneInfo(zone)).astimezone(dt.UTC)
        with pytest.raises(ProposalError, match="does not exist"):
            first_after(2, 30, "am", start, zone)
        assert first_after(3, 0, "am", start, zone) == dt.datetime(2026, 3, 8, 7, tzinfo=dt.UTC)


@pytest.mark.parametrize("timing", [{}, dict(end_minute=600, duration_minutes=30), dict(end_minute=600, start_occurrence="first")])
def test_new_plan_choice_needs_one_unambiguous_length(timing):
    with pytest.raises(ValidationError):
        options.CreatePlannedOption(action="create_planned_block", date=TODAY, start_minute=540, **timing)
