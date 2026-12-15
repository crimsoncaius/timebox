import json
import random
import re
import sys
from pathlib import Path

from data import generate, groups

sets = generate(sys.argv[1])
rng = random.Random(73)
pages = list(groups)
names = [
    "Day",
    "Habits",
    "Battle Plan",
    "Calendar",
    "Trends",
    "Time Goals",
    "Recurring Tasks",
    "Task Types",
    "Settings",
    "Change History",
]
aliases = [
    "daily planner",
    "habit tracker",
    "project list",
    "Chronicle",
    "time analytics",
    "goals",
    "repeating tasks",
    "task categories",
    "preferences",
    "edit log",
]
extra = [
    "Log X until 3|Clock out of X|What am I doing next after X|Start an X session now|Reserve tomorrow morning for X|Extend X by ten minutes|What is on my agenda after X|Reschedule X to noon|Track X|Add X to today’s timeline",
    "Mark X as a habit I did|How long is my X streak|Log a habit completion for X|Give me a tick for X|I did my X habit|Undo the tick on X|Have I missed X lately|Count my X habit for Monday|Check off X|My X habit is done",
    "Add X to my task list|Set up an X project|What are my outstanding X tasks|Mark the X task complete|New task called X|Add a dependency to the X task|Reorder tasks in X|What is due for project X|Change X project status|Add X as a subtask",
    "Look back at my X records last spring|Find the day I logged X in March|View the X entry in my calendar|Pull the calendar up for X|What did I do on X day last August|Show old X sessions in Chronicle|Review last Tuesday’s X blocks|Which blocks did I record on X day in January|When was X on my calendar|Find last year’s calendar entries for X",
    "How do my X hours compare over time|Compare X across years|Is time on X increasing|Show an X time breakdown over six months|How has my X usage evolved|Plot X for each month|Show the statistics for X this quarter|Analyze my X time over five weeks|Compare X averages by weekday|Make a graph of X hours",
    "Give me a daily X time budget|Am I on track for my X hours goal|I need a time goal for X|Set a target of three hours for X|What percentage of my X goal is left|How close am I to my X quota in hours|Adjust X goal duration|Cut my X target by an hour|Show my goals for X|Remove my weekly hours goal for X",
    "Automate a monthly X task|Set up X every second Sunday|I need a recurring X series|Cancel future repeats of X|Generate X each morning|Skip one X recurrence|Bring back the X template|Repeat the X task every year|What repeats for X|Modify the repeating schedule for X",
    "Create a category named X|Change the icon of the X task type|Rename type X|Pick a new color for X tasks in Task Types|Move X under the Health category|List children of X in the type tree|Remove the X task type|Add a type called X|Combine X and Fitness task types|Set the X category color to teal",
    "Turn off notifications for X|Edit the alert preferences for X|Set my reporting clock to Z|Change the default zone to Z|Use Z local time for reports|Enable the X reminder|Mute the X reminder on this device|Switch timezone to Z|Set Z as the home timezone|Show reminder preferences for X",
    "Did my X edit go through|Review changes relating to X|What updates did you make to X|Why did the X edit fail|Check the receipt for X|Who made the X change|Show pending X approvals|Inspect the X command log|Audit the updates to X|See if the X change is pending",
]
topics = [
    "Yoga",
    "Piano",
    "Cycling",
    "Drawing",
    "Running",
    "Meditation",
    "French",
    "Walking",
    "Coding",
    "Singing",
    "Journaling",
    "Climbing",
]
zones = [
    "Oslo",
    "Madrid",
    "Dublin",
    "Prague",
    "Amsterdam",
    "Bangkok",
    "Vienna",
    "Brisbane",
    "Taipei",
    "Perth",
    "Toronto",
    "Auckland",
]
prefix = ["", "Please ", "Could you ", "Can you ", "I need you to ", "Hey, "]
excluded = {m.lower() for rows in sets.values() for _, m, _ in rows}


def add(page, msg):
    if msg.lower() in excluded:
        return
    excluded.add(msg.lower())
    other = rng.choice([p for p in pages if p != page])
    sets["train"].extend([[page, msg, 0], [other, msg, 1]])


for i, page in enumerate(pages):
    for t in (groups[page][1] + "|" + extra[i]).split("|"):
        for k in rng.sample(range(12), 10):
            msg = re.sub(r"\bX\b", topics[k], re.sub(r"\bZ\b", zones[k], t))
            add(page, rng.choice(prefix) + msg)
    for target in [names[i], aliases[i], names[i] + " page"]:
        for t in [
            "Open",
            "Show",
            "Go to",
            "Head to",
            "Get me to",
            "Pull up",
            "Bring up",
            "Switch over to",
            "Jump to",
            "I want to see",
            "Let me see",
            "Display",
            "Navigate to",
            "I need",
            "Please load",
            "Can we look at",
            "Can you show me",
            "Please switch to",
            "Return to",
            "Can we go to",
        ]:
            add(page, t + " " + target)
for x in topics:
    for a, b in [
        ("Log X", "tick my X habit"),
        ("Create an X project", "set a weekly X time goal"),
        ("Compare X time by month", "show the X habit streak"),
        ("Update my X reminder", "start timing X"),
    ]:
        msg = (a + " and " + b).replace("X", x)
        for page in rng.sample(pages, 2):
            sets["train"].append([page, msg, 1])
rng.shuffle(sets["train"])
print(len(sets["train"]), len({m for _, m, _ in sets["train"]}))
Path("splits.json").write_text(json.dumps(sets, indent=2))
