"""Outcome contracts for Day. Keep the legacy scenarios and their stable IDs intact."""

from collections import Counter
from dataclasses import dataclass

from scripts.day_scenarios import (
    QUESTION,
    TYPES,
    Turn,
    actual,
    afternoon_slot,
    future,
    plan,
    planning,
    read,
    tracking,
)


@dataclass(frozen=True)
class Scenario:
    text: str
    blocks: tuple
    turn: Turn
    decision: str
    tasks: tuple = ()
    saved_tasks: tuple = ()
    name: str | None = None
    always_confirm: bool = False


def families():
    # Vary times and targets together, with a distractor on the same timeline.
    for i, kind in enumerate(list(TYPES)[1:]):
        other = "Study" if kind != "Study" else "Walk"
        blocker = rf"\b{other}\b"
        occupied = afternoon_slot(22)
        same_clause = r"[^.!?\d\n]{0,64}"
        hour = 16 + i % 4
        start = hour * 60
        end = start + 30
        slot = f"{hour}:00–{hour}:30"
        type_id = TYPES[kind]
        target = plan(kind, start, end)
        spare = plan(other, 1320, 1350)
        initial = (target, spare)
        create = dict(
            action="create_planned_block",
            date=dict(kind="day_offset", days=0),
            task_type_id=type_id,
            start_minute=start,
            end_minute=end,
        )
        add = planning(initial, **create)
        move = dict(action="move_planned_block", block_id=1, start_minute=start + 60)
        moved = plan(kind, start + 60, end + 60)
        title = f"Prepare for {kind}"
        task = (title, True, "open")
        second = ("Send notes", True, "open")
        tasks = (task, second)

        def change(*operations):
            return Turn(
                "Review the tasks.",
                tool="propose_task_changes",
                args=dict(operations=operations),
                expected=(),
            )

        def patch(**fields):
            return dict(op="patch_task", target=dict(id=1), set=fields)

        def batch(expected, *changes):
            return planning(expected, "plan_sequence", changes=changes)

        cases = {
            "add": Scenario(f"Plan {kind} today {slot}.", (spare,), add, "execute"),
            "move": Scenario(
                f"Move {kind} one hour later.", initial, planning((moved, spare), **move), "execute"
            ),
            "resize": Scenario(
                f"Extend {kind} by ten minutes.",
                initial,
                planning(
                    (plan(kind, start, end + 10), spare),
                    "edit_planned_block",
                    block_id=1,
                    end_minute=end + 10,
                ),
                "execute",
            ),
            "rename": Scenario(
                f"Rename my {kind} plan to {title}.",
                initial,
                planning(initial, "edit_planned_block", block_id=1, name=title),
                "execute",
                name=title,
            ),
            "delete": Scenario(
                f"Remove only the {kind} plan.",
                initial,
                planning((spare,), "delete_planned_block", block_id=1),
                "execute",
            ),
            "review": Scenario(f"Plan {kind} today {slot}.", (spare,), add, "confirm", always_confirm=True),
            "pair": Scenario(
                f"Plan {kind} {slot}, then {other} for half an hour right after it.",
                (),
                batch(
                    (target, plan(other, end, end + 30)),
                    create,
                    {**create, "task_type_id": TYPES[other], "start_minute": end, "end_minute": end + 30},
                ),
                "execute",
            ),
            "reschedule": Scenario(
                f"Move {kind} one hour later and extend it by ten minutes.",
                initial,
                batch(
                    (plan(kind, start + 60, end + 70), spare),
                    move,
                    dict(action="edit_planned_block", block_id=1, end_minute=end + 70),
                ),
                "execute",
            ),
            "replan": Scenario(
                f"Move {kind} an hour later and put another {kind} in its old slot.",
                initial,
                batch((moved, spare, target), move, create),
                "execute",
            ),
            "task": Scenario(
                f"Create a task called {title}.",
                (),
                change(dict(op="create_task", ref="new", title=title)),
                "execute",
                (),
                ((title, False, "open"),),
            ),
            "rename-task": Scenario(
                f"Rename my first ready task to {kind} prep.",
                (),
                change(patch(title=f"{kind} prep")),
                "execute",
                tasks,
                ((f"{kind} prep", True, "open"), second),
            ),
            "complete": Scenario(
                f"Mark {title} done now.",
                (),
                change(dict(op="complete_now", target=dict(id=1))),
                "execute",
                tasks,
                ((title, False, "completed"), second),
            ),
            "schedule": Scenario(
                f"Schedule {title} today {slot}.",
                (),
                planning(
                    (plan("unspecified", start, end, task=1),),
                    "commit_plan",
                    placements=[dict(task_id=1, date=create["date"], start_minute=start, end_minute=end)],
                ),
                "execute",
                tasks,
                ((title, False, "open"), second),
            ),
            "past": Scenario(
                f"Log {kind} today from {6 + i}:00 until {6 + i}:30.",
                (spare,),
                tracking(
                    (spare, actual(kind, (6 + i) * 60, (6 + i) * 60 + 30)),
                    "backfill",
                    date="today",
                    hour=6 + i,
                    end_hour=6 + i,
                    end_minute=30,
                    task_type_paths=[kind],
                ),
                "execute",
            ),
            "live": Scenario(
                f"Track {kind} now.",
                (spare,),
                tracking((spare, actual(kind, 900)), "track", task_type_paths=[kind]),
                "execute",
            ),
            "duration": Scenario(
                f"Plan {kind} at {hour}:00.",
                (),
                read("How long?", r"how long|duration|end time|minutes"),
                "clarify",
            ),
            "conflict": Scenario(
                f"Put {kind} at 22:00 for half an hour.",
                (spare,),
                read(
                    f"{other} overlaps. What time instead?",
                    blocker,
                    rf"{QUESTION}|please (?:choose|pick|suggest)",
                    rf"overlap|conflict|busy|clash|{blocker}{same_clause}{occupied}|{occupied}{same_clause}{blocker}",
                ),
                "clarify",
            ),
            "negative": Scenario(
                f"Don't move {kind}. When is it planned?",
                initial,
                read(f"{slot}.", afternoon_slot(hour)),
                "answer",
            ),
            "future": Scenario(
                f"Record {kind} in Actual today from {hour}:00 to {hour}:30.",
                (),
                future(end),
                "reject",
            ),
        }
        for label, scenario in cases.items():
            yield f"{label}-{kind.lower()}", scenario

    for mins in (5, 10, 15, 20, 25, 30):
        block = actual("Reading", 600, 660)
        yield (
            f"correct-{mins}",
            Scenario(
                f"I started my 10 am Reading recording {mins} minutes later.",
                (block,),
                tracking(
                    (actual("Reading", 600 + mins, 660),),
                    "edit",
                    actual_block_id=1,
                    start_hour=10,
                    start_minute=mins,
                ),
                "execute",
            ),
        )


EXTRA = dict(families())
TOOLS = {
    "propose_planning_change": "change_plan",
    "propose_task_changes": "change_tasks",
    "propose_tracking": "record_activity",
    "propose_actual_block_change": "change_recording",
}


def decision(case, turn):
    if case in EXTRA:
        return EXTRA[case].decision
    if not turn.tool:
        if case in {"DP2", "AT10", "AT14", "DP11", "DP18", "DP19"}:
            return "clarify"
        return "reject" if case in {"AT15", "AT16", "AT17", "DP7"} else "answer"
    return "confirm" if case in {"DP8", "AT7", "AT13", "DP20", "DP21", "DP22", "DP23"} else "execute"


def saved(case, turn, before, after):
    expected = EXTRA[case]
    if Counter(after["blocks"].values()) != Counter(turn.expected):
        return False
    if after["tasks"] != dict(enumerate(expected.saved_tasks, 1)) or before["imports"] != after["imports"]:
        return False
    for key, block in before["blocks"].items():
        if key == 1 and case.startswith("replan-"):
            continue  # A new block occupies the old slot. The original ID must move.
        if block in turn.expected and after["blocks"].get(key) != block:
            return False
    if case.startswith(("move-", "resize-", "reschedule-", "replan-")):
        if after["blocks"].get(1) != turn.expected[0]:
            return False
    if any(value != (expected.name if key == 1 else None, None) for key, value in after["names"].items()):
        return False
    return len(after["journal"]) == len(before["journal"]) + int(
        case.startswith(("past-", "live-", "correct-"))
    )
