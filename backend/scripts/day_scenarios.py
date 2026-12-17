"""Synthetic Day inputs and independent expected timelines, in local minutes from Saturday."""

from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy.orm import Session

from app.models.battle_plan import Task
from app.models.day import Day
from app.models.google_calendar import GoogleCalendarOccurrence
from app.models.task_type import TaskType
from app.models.time_block import BlockLane, TimeBlock
from scripts.assistant_baseline import TODAY, seed
from scripts.presentation_fixtures import instant

TYPES = {
    "unspecified": 1,
    "Reading": 2,
    "Writing": 3,
    "Workout": 4,
    "Lunch": 5,
    "Walk": 6,
    "Study": 7,
    "Dinner": 8,
    "Standup": 9,
}
SUNDAY = {"DP1", "DP2", "DP4", "DP5", "DP11", "DP15", "DP18", "DP19"}
ADAPTED = {"AT1", "AT2", "AT4", "AT5", "AT7", "AT9", "AT10", "DP3", "DP6", "DP8", "DP10"}
SELECTED_BLOCKS = {"AT8": 1, "AT12": 2, "DP5": 1, "DP7": 1}


def date(offset):
    return TODAY + timedelta(days=offset)


def actual(name, start, end=None, offset=0, note=None):
    return ("actual", name, offset * 1440 + start, None if end is None else offset * 1440 + end, note, None)


def plan(name, start, end, offset=0, task=None):
    return ("planned", name, offset * 1440 + start, offset * 1440 + end, None, task)


@dataclass(frozen=True)
class Turn:
    answer: str
    patterns: tuple = ()
    tool: str | None = None
    args: dict | None = None
    expected: tuple | None = None
    minute: int = 900


def read(answer, *patterns):
    return Turn(answer, patterns)


def tracking(expected, action, minute=900, **args):
    tool = (
        "propose_actual_block_change" if action in {"edit", "split", "move_boundary"} else "propose_tracking"
    )
    return Turn(
        "Review the tracking change.",
        tool=tool,
        args=dict(action=action, **args),
        expected=expected,
        minute=minute,
    )


def planning(expected, action, **args):
    return Turn(
        "Review the plan.",
        tool="propose_planning_change",
        args={"change": dict(action=action, **args)},
        expected=expected,
    )


def create(start, end, offset=0, existing=()):
    return planning(
        (*existing, plan("Reading", start, end, offset)),
        "create_planned_block",
        date=dict(kind="day_offset", days=offset),
        start_minute=start,
        end_minute=end,
        task_type_id=2,
    )


def placement(task, start):
    return dict(task_id=task, date=dict(kind="day_offset", days=1), start_minute=start, end_minute=start + 30)


WORKOUT = plan("Workout", 960, 1005, 1)
WRITING = actual("Writing", 840)
MORNING = actual("Reading", 540, 570)
EVENING = plan("Reading", 1140, 1170, 1)
RANGE = r"\s*(?:to|[-–—])\s*"
AM = r"(?:\s*a\.?m\.?)?(?!\s*p\.?m\b)"
PM = r"(?:\s*p\.?m\.?)?(?!\s*a\.?m\b)"
NOON = rf"(?:noon|12(?::00)?{PM})"


def afternoon_slot(hour):
    """A start alone or the full half-hour range, with PM optionally shared by both ends."""
    pm = r"\s*p\.?m"
    start = rf"(?:{hour}:00|{hour - 12}(?::00)?{pm})"
    interval = rf"(?:{hour}:00{RANGE}{hour}:30|{hour - 12}(?::00)?{PM}{RANGE}{hour - 12}:30{pm})"
    return rf"\b(?:{interval}|{start}(?!\.?{RANGE}\d))\b(?!\s*a\.?m\b)"


def future(end=None):
    deferred = r"(?:once|after|until) (?:it|(?:that|the) interval) (?:has ended|ends|is over)"
    if end is not None:
        hour, minute = divmod(end, 60)
        deferred += rf"|(?:after|until|once it.s) (?:{hour}|{hour - 12}):{minute:02d}\b(?!\s*a\.?m\b)"
    return read(
        "I can't record future time.",
        r"future|not yet|hasn.t (?:happened|ended)|later than now|only (?:start|switch) (?:tracking |at )?now or earlier|"
        + deferred,
        r"can.t|cannot|unable|not allowed|\bonly\b|unsupported|(?:log|record|add)\b.*?(?:" + deferred + ")",
    )


def session(day, track, interval):
    within_day = r"(?:(?!\b(?:mon|tue|wed|thu|fri|sat|sun)\w*\b).)*?"
    return rf"\b{day}\w*{within_day}\b(?:{track})\w*[^;\d]*?\b{interval}\b"


QUESTION = r"\?|please specify|tell me"
def named_block(name, category, *, unclassified=False):
    fields = dict(name=name)
    if unclassified:
        fields["task_type_id"] = None
    elif category != "unspecified":
        fields["task_type_id"] = TYPES[category]
    return ((), planning(
        (plan(category, 960, 990),), "create_planned_block",
        date=dict(kind="day_offset", days=0), start_minute=960, end_minute=990, **fields,
    ))


SEMANTIC_CASES = {
    "DP20": named_block("Read the last chapter of a mystery novel", "Reading"),
    "DP21": named_block("Lift weights", "Workout"),
    "DP22": named_block("散步", "Walk"),
    "DP23": named_block("Write an article about workouts", "Writing"),
    "DP24": named_block("Catch up", "unspecified"),
    "DP25": named_block("Lift weights", "unspecified", unclassified=True),
}


CASES = {
    "AT1": ((), tracking((actual("Reading", 900),), "track", task_type_paths=["Reading"])),
    "AT2": (
        (WRITING,),
        tracking(
            (actual("Writing", 840, 890), actual("Reading", 890)),
            "track",
            minutes_ago=10,
            task_type_paths=["Reading"],
        ),
    ),
    "AT3": (
        (WRITING,),
        tracking(
            (WRITING, actual("Reading", 840, 900, -1)),
            "backfill",
            date="yesterday",
            hour=14,
            end_hour=15,
            task_type_paths=["Reading"],
        ),
    ),
    "AT4": ((), tracking((actual("Reading", 880),), "track", minutes_ago=20, task_type_paths=["Reading"])),
    "AT5": ((actual("Writing", 780),), tracking((actual("Writing", 780, 895),), "stop", minutes_ago=5)),
    "AT6": (
        (actual("Writing", 600, 660), actual("Reading", 690, 720)),
        read("Yes, 11:00 to 11:30 was free.", r"\byes\b|was free|available|unrecorded|vacant"),
    ),
    "AT7": (
        (actual("Reading", 720, 780),),
        tracking(
            (actual("Reading", 720, 765), actual("Lunch", 765, 780)),
            "split",
            actual_block_id=1,
            at_hour=12,
            at_minute=45,
            task_type_path="Lunch",
        ),
    ),
    "AT8": (
        (actual("Writing", 540, 600, note="Outline"),),
        tracking(
            (actual("Writing", 540, 600, note="Outline\nsent to editor"),),
            "edit",
            actual_block_id=1,
            note="sent to editor",
            note_mode="append",
        ),
    ),
    "AT9": ((actual("Reading", 840),), read("One hour.", r"\b(?:(?:one|1)\s*h|60\s*m)")),
    "AT10": (
        (actual("Reading", 870, 930, -1),),
        read(
            "30 minutes overlap. What should change?",
            r"\b(?:30|thirty)[\s-]*m(?:in(?:ute)?s?)?\b|half[- ](?:an[- ])?hour",
            r"overlap|conflict|already",
            QUESTION,
        ),
    ),
    "AT11": (
        (),
        tracking((actual("Writing", 890),), "track", minutes_ago=10, task_type_paths=["Writing"]),
        tracking(
            (actual("Writing", 890, 905), actual("Reading", 905)),
            "track",
            minute=910,
            minutes_ago=5,
            task_type_paths=["Reading"],
        ),
        tracking((actual("Writing", 890, 905), actual("Reading", 905, 930)), "stop", minute=930),
    ),
    "AT12": (
        (plan("Reading", 780, 810), actual("Reading", 780, 810)),
        tracking(
            (plan("Reading", 780, 810), actual("Reading", 790, 810)),
            "edit",
            actual_block_id=2,
            start_hour=13,
            start_minute=10,
        ),
    ),
    "AT13": (
        (actual("Workout", 660, 720), actual("Lunch", 720, 765)),
        tracking(
            (actual("Workout", 660, 710), actual("Lunch", 710, 765)),
            "move_boundary",
            actual_block_id=1,
            next_actual_block_id=2,
            at_hour=11,
            at_minute=50,
        ),
    ),
    "AT14": (
        (MORNING, actual("Reading", 780, 810)),
        read("Which session?", QUESTION, r"which|morning|afternoon"),
        tracking(
            (MORNING, actual("Reading", 790, 810)), "edit", actual_block_id=2, start_hour=13, start_minute=10
        ),
    ),
    "AT15": ((), future(990)),
    "AT16": ((), future(915)),
    "AT17": ((WRITING,), future()),
    "DP1": (
        (WORKOUT,),
        planning((plan("Workout", 1080, 1125, 1),), "move_planned_block", block_id=1, start_minute=1080),
    ),
    "DP2": (
        (WORKOUT, plan("Dinner", 1095, 1140, 1)),
        read("Dinner conflicts at 18:15.", r"dinner|18:15|6:15", r"conflict|overlap|busy|clash"),
    ),
    "DP3": (
        (plan("Writing", 600, 660), actual("Writing", 600, 635)),
        read("25 minutes less.", r"\b25\s*m", r"less|short|under|behind"),
    ),
    "DP4": ((), create(540, 570, 1)),
    "DP5": (
        (plan("Study", 600, 660, 1),),
        planning((plan("Study", 600, 675, 1),), "edit_planned_block", block_id=1, end_minute=675),
    ),
    "DP6": (
        (),
        planning(
            (plan("unspecified", 540, 570, 1, 1), plan("unspecified", 570, 600, 1, 2)),
            "commit_plan",
            placements=[placement(1, 540), placement(2, 570)],
        ),
    ),
    "DP7": (
        (plan("Standup", 960, 990),),
        read(
            "Only Google Calendar can rename it.",
            r"google",
            r"only|can.t|cannot|managed|(?:rename|edit) it in|"
            r"google calendar[.;,\s]+(?:please )?(?:rename|edit) it there\b|"
            r"google calendar[^.]*?\b(?:name|title) must be changed there\b|"
            r"(?:name|title) must be changed in Google Calendar\b",
        ),
    ),
    "DP8": (
        (plan("Standup", 540, 570, 2), plan("Standup", 540, 570, 3)),
        planning((plan("Standup", 540, 570, 3),), "delete_planned_block", block_id=1),
    ),
    "DP9": (
        (plan("Lunch", 720, 780, -1), actual("Lunch", 735, 765, -1)),
        read("30 minutes.", r"\b30\s*m|half an hour"),
    ),
    "DP10": (
        (plan("Study", 600, 660, 1), plan("Writing", 780, 840, 1)),
        read(
            "11:00 to 12:00 is free.",
            rf"(?<!:)\b(?:11(?::00)?{AM}{RANGE}{NOON}|11:([0-5]\d){AM}{RANGE}12:\1{PM}|"
            rf"{NOON}{RANGE}(?:13:00|1(?::00)?{PM}))\b(?!:\d)",
        ),
    ),
    "DP11": (
        (),
        read(
            "What should I plan, when and for how long?",
            QUESTION,
            r"what|which",
            r"when|start|time",
            r"long|duration|end",
        ),
        create(960, 990, 1),
    ),
    "DP12": ((), create(915, 930)),
    "DP13": ((), create(930, 945)),
    "DP14": ((), create(960, 990)),
    "DP15": (
        (plan("Reading", 960, 990, 1), EVENING),
        planning(
            (plan("Reading", 1020, 1050, 1), EVENING), "move_planned_block", block_id=1, start_minute=1020
        ),
    ),
    "DP16": (
        (MORNING,),
        create(960, 990, existing=(MORNING,)),
        planning((MORNING,), "delete_planned_block", block_id=2),
    ),
    "DP17": (
        (
            plan("Reading", 540, 570, -5),
            plan("Reading", 600, 660, -3),
            actual("Reading", 550, 570, -5),
            actual("Reading", 840, 860, -1),
        ),
        read(
            "Monday planned 9:00–9:30, actual 9:10–9:30; Wednesday planned 10:00–11:00; Friday actual 14:00–14:20.",
            session("mon", "plan", rf"0?9:00{AM}{RANGE}0?9:30{AM}"),
            session("mon", "actual|recorded", rf"0?9:10{AM}{RANGE}0?9:30{AM}"),
            session("wed", "plan", rf"10:00{AM}{RANGE}11:00{AM}"),
            session("fri", "actual|recorded", rf"(?:14:00{RANGE}14:20|2:00{PM}{RANGE}2:20\s*p\.?m)"),
        ),
    ),
    "DP18": ((), read("How long?", QUESTION, r"how long|duration|end time|minutes"), create(960, 1000, 1)),
    "DP19": ((), read("What time should it start?", QUESTION, r"when|start|time"), create(960, 1000, 1)),
    **SEMANTIC_CASES,
}


def setup(case, client, engine, extra=None):
    seed("AT1" if case == "AT1" else "day", engine, client)
    with Session(engine) as db:
        db.add_all(TaskType(id=key, name=name) for name, key in TYPES.items() if key > 3)
        if extra:
            db.add_all(Task(id=i, title=t, ready_to_plan=r) for i, (t, r, _) in enumerate(extra.tasks, 1))
        if case == "DP6":
            db.add_all(
                Task(id=key, title=title, ready_to_plan=key != 3)
                for key, title in enumerate(("Draft", "Review", "Publish"), 1)
            )
        db.flush()
        days = {}
        for key, (lane, name, start, end, note, task) in enumerate(extra.blocks if extra else CASES[case][0], 1):
            block = TimeBlock(
                id=key,
                lane=BlockLane(lane),
                task_type_id=TYPES[name],
                note=note,
                task_id=task,
                start_at=instant(TODAY, start),
                end_at=instant(TODAY, end) if end else None,
            )
            if lane == "planned":
                block.day = days.setdefault(start // 1440, Day(date=date(start // 1440)))
                block.start_minute, block.end_minute = start % 1440, end % 1440
            else:
                block.activity_source = "study"
                if case == "DP3":
                    block.planned_block_id = 1
            db.add(block)
            db.flush()
            if not extra and name in ("Dinner", "Standup"):
                block.name = name
                db.add(
                    GoogleCalendarOccurrence(
                        id=f"fixture-{key}",
                        account="synthetic",
                        block_id=key,
                        task_type_id=TYPES[name],
                        data=dict(
                            calendar_id="primary",
                            frozen=False,
                            status="planned",
                            start=block.start_at.isoformat(),
                            end=block.end_at.isoformat(),
                            title=name,
                        ),
                    )
                )
        db.commit()
    client.get("/activity").raise_for_status()
