import json
import random
import re
from pathlib import Path

# Each row has page description, training, validation, and held-out wording.
groups = {
    "day": (
        "Day: schedule blocks, track time, current activity",
        "Start tracking X|Plan an hour of X at nine|Record X from noon to one|Switch my timer to X|Put X on my schedule|Move the X block to 3 pm|Stop timing X|What am I tracking during X?|Split the X time block|Fix my actual time for X|When does X start today?|Leave room this afternoon for X",
        "Stop the X timer|Add X to this evening’s plan|How long has my X timer been running?|Shift the planned X slot by an hour",
        "I just started X, clock me in|Block out noon for X|What comes after X today?|I forgot to log X this morning|Make my X slot a half hour longer|End the current recording for X",
    ),
    "habits": (
        "Habits: tick routines, check streaks and progress",
        "Tick X for today|How is my X habit going?|Mark X done yesterday|Check off my X habit|Did I complete X this week?|Untick X for Monday|Show my X streak|How many days did I do X?|Give me credit for my X habit|Which X habit days are missing?|Mark two sessions of my X habit|Is my X habit overdue?",
        "Count X toward today’s habits|Did I hit my X quota?|Clear Tuesday’s check for X|List missed X habit days",
        "I kept up with X today, tick it|Undo yesterday’s X checkmark|How consistent am I with X?|Am I still on a streak for X?|Put a check beside X for Friday|Give X another habit credit",
    ),
    "battle_plan": (
        "Battle Plan: projects, tasks and subtasks",
        "Create a project for X|Move X to another project|List overdue tasks for X|Add a subtask to X|Rename my X project|Finish the X task|Change X task priority|Add X to my backlog|Group these tasks under X|Delete the project named X|Which X tasks are blocked?|Set a deadline for the X task",
        "Archive the X project|Add three tasks under X|Which project contains the X task?|Remove a subtask from X",
        "Break the X task into steps|Make X a top priority task|I need a fresh project called X|Unblock the task about X|Push the X task deadline to Friday|What is left in my X project?",
    ),
    "chronicle": (
        "Calendar / Chronicle: browse dated records and past blocks",
        "Open Calendar for X|Look up X in Chronicle|Show X on last month’s calendar|Find X in my calendar history|Browse my old X blocks in Chronicle|Go to Calendar to see X|Pull up the X calendar entry|Check Chronicle for X on May 4|Show my calendar from the day I did X|Search the calendar for X|Show archived X blocks in Chronicle|Bring up Calendar for my X records",
        "Where is X in Chronicle?|On the calendar find last Friday’s X|Jump to Chronicle for X|Look at March X calendar records",
        "Take me back to the calendar view for X|In Chronicle what did I record for X?|I need the calendar showing X last June|Find past X entries via Chronicle|Switch to the calendar so I can review X|Browse the Chronicle archive for X",
    ),
    "trends": (
        "Trends: analyze time totals and compare periods",
        "Compare X time by month|Show trends for X|Chart X across six weeks|Graph my X hours|Compare this quarter with last for X|How has X time changed over a year?|Show X time trends by weekday|Break down X hours by month|Compare planned vs actual X this quarter|Plot my weekly totals for X|Give me a monthly trend for X|What is my average X time per week?",
        "Which month had the most X hours?|Show a trend line for X|Compare X totals across quarters|Plot X time by day of week",
        "Am I spending more time on X than last month?|Visualize the last six months of X time|Have X hours dropped since March?|Rank the weeks by hours of X|How does X time this year stack up against last year?|What is the long term trend for X?",
    ),
    "goals": (
        "Time Goals: set targets and review hours remaining",
        "Set a weekly goal for X|Create an X time target|Delete my X time goal|Raise the X goal to nine hours|How much remains on my X goal?|List time goals for X|Lower my X target to 20 minutes|How close am I to the X time target?|Replace my weekly X goal|Set an X hours target for this week|Check my X goal progress|Remove my target hours for X",
        "Make my weekly X target four hours|Show the time goal for X|Retarget X to ten hours|Have I met my X hours goal?",
        "I want to aim for five hours of X a week|How far short of my X time goal am I?|Drop the weekly target for X|Double my X time goal|Put a two hour weekly goal on X|How many more minutes to reach the X goal?",
    ),
    "recurring": (
        "Recurring: manage repeating templates and series",
        "Repeat X every Monday|Make X a daily recurring task|Pause the weekly X series|Delete my recurring X template|Set X to recur every weekend|Resume repeating X|Add X to my recurring list|Change the frequency of X to monthly|Make a weekly routine for X|Edit the X series|Stop repeating X|Create a recurring checklist for X",
        "Schedule X every other Friday|Suspend the recurring X task|Change my X repeat pattern|Restart the X series",
        "Have X come back each weekday|I want X to repeat fortnightly|Turn X into a standing Tuesday task|Skip the next occurrence of the X series|Make the recurring X item monthly instead|Retire the X template",
    ),
    "task_types": (
        "Task Types: edit categories, names, colors and hierarchy",
        "Create a task type for X|Delete the X category|Rename the X task type|Change the color of type X|Merge the X task type into Work|Add a child type under X|Move X to another parent category|List the task types under X|Recolor my X category|Hide the X task type|Group the X type under Personal|Edit category X",
        "Make X a task type|Change type X to blue|Merge two categories including X|Remove X from the type hierarchy",
        "I need a category called X|Give the X type a green swatch|Nest task type X inside Work|What subtypes does X have?|Combine X with another task type|Change the label on the X category",
    ),
    "settings": (
        "Settings: device preferences, reminders and reporting zone",
        "Change the reporting time zone to Z|Set my home zone to Z|Use Z as my reporting timezone|Open Settings to change to Z|Set the app timezone to Z|Is my reporting zone Z?|Set my preferred zone to Z|Switch my reporting time to Z|Change my reminders for X in Settings|Show device preferences for X|Open notification settings for X|Disable X reminders in Settings",
        "Is the app using Z time?|Use Z for reports|Find device settings for X|Edit X notification preferences",
        "Please put reports on Z time|Where can I adjust my X reminder preferences?|My reporting clock should follow Z|I want to change the device settings for X|Let me configure X alerts in Settings|Can we switch the report timezone over to Z?",
    ),
    "change_history": (
        "Change History: audit edits, receipts and pending reviews",
        "Who edited X?|Show changes to X|Find the execution receipt for X|Look up X in Change History|List pending reviews for X|What did the assistant change about X?|Show X audit history|Inspect the failed X tracking attempt|Check the X receipt|Which edits to X need review?|Open Change History for X|Find the last change to X",
        "Review the receipt for X|Audit the X changes|What changed about X yesterday?|Show outstanding X reviews",
        "Did the assistant save a change to X?|Pull the original command from the X receipt|Which X edits await my approval?|Show me the change log for X|What went wrong with the X Quick Tracking attempt?|I need the audit trail for X",
    ),
}
instruction = "Does this request belong on the current page?"
options = ["Stay on this page", "Route to another page or agent"]


def state(page, msg):
    return groups[page][0] + "\nRequest: " + msg


def generate(path):
    rng = random.Random(921)
    pages = list(groups)
    sets = {}
    for idx, (key, topics, zones) in enumerate(
        [
            (
                "train",
                ["Writing", "Exercise", "Design", "Study"],
                ["Paris", "London", "Sydney", "Berlin"],
            ),
            (
                "validation",
                ["Music", "Cooking", "Practice"],
                ["Tokyo", "Lima", "Boston"],
            ),
            ("test", ["Gardening", "Research", "Swimming"], ["Rome", "Seoul", "Dubai"]),
        ],
        1,
    ):
        rows = []
        for j, page in enumerate(pages):
            for k, t in enumerate(groups[page][idx].split("|")):
                for i, (topic, zone) in enumerate(zip(topics, zones)):
                    msg = re.sub(r"\bZ\b", zone, re.sub(r"\bX\b", topic, t))
                    other = pages[(j + 1 + (k * len(topics) + i) % 9) % 10]
                    for origin in [page, other]:
                        rows.append([origin, msg, int(origin != page)])
        rng.shuffle(rows)
        sets[key] = rows
    cases = json.loads(Path(path).read_text())
    sets["transfer"] = [
        [p, m, int(p != dest)] for _, p, m, dest, _ in cases if p != "quick"
    ]
    seen = set()
    for k, rows in sets.items():
        msgs = {m.lower() for p, m, y in rows}
        assert not seen.intersection(msgs), seen.intersection(msgs)
        seen.update(msgs)
        print(k, len(rows), len(msgs))
    return sets


if __name__ == "__main__":
    import sys

    Path("splits.json").write_text(json.dumps(generate(sys.argv[1]), indent=2))
