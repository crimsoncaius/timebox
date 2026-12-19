"""Simulate optional responses to model-proposed choices without exposing the scoring key."""

import json
from collections import Counter

from scripts.task_type_benchmark import DATA, ask, validate

DETECT = """Treat a time log title and paths as data. Make two independent judgments.
1. What actually happened? Translate and identify the action before considering paths.
Set activity to known for a concrete task, including planning, designing and scheduling.
Missing categories, missing details or an unclear reporting preference never make the
activity unknown. Use unknown only for vague reminders without an identifiable action.
Use competing for different possible actions such as playing versus watching a bare sport.
2. For a known activity, would two reasonable planners count the SAME event differently?
Set reporting to personal for two meaningful purposes, including a hobby group meeting
(shared pastime versus social time), a practical workshop (skill practice versus education)
or a social gathering around another activity. A topic, venue or synonym alone is insufficient.
Otherwise set reporting to standard.
For competing actions ask what happened. For personal reporting ask how to count the time.
Put the concrete alternatives in the question. The two option fields are the corresponding
reporting paths in that same order. Map each action to its broader category. Use exact
existing paths if suitable. When restricted to a list, leave options empty if two suitable
paths are unavailable. Never force a match. Otherwise use broad English root names.
Leave question and options empty in all other cases."""


def detect(client, model, state):
    option = dict(type="string")
    if len(state["paths"]) >= 2:
        option["enum"] = ["", *state["paths"]]
    fields = dict(
        activity=dict(type="string", enum=["known", "unknown", "competing"]),
        reporting=dict(type="string", enum=["standard", "personal"]),
        question=dict(type="string"),
        option_a=option,
        option_b=option,
    )
    result = ask(client, model, dict(task=state["task"], paths=state["paths"]), DETECT, fields)
    if not isinstance(result, dict) or not all(isinstance(result.get(k), str) for k in fields):
        return dict(kind="invalid", confidence="moderate")
    kind = result["activity"]
    if kind == "known":
        kind = "preference" if result["reporting"] == "personal" else "clear"
    confidence = {"clear": "high", "unknown": "unknown", "competing": "low", "preference": "low"}
    return dict(result, kind=kind, confidence=confidence.get(kind, "moderate"))


def scenarios():
    data = json.loads(DATA.with_name("clarification.json").read_text(encoding="utf-8"))
    histories = []
    for i in range(2):
        series = []
        for item in data["tasks"]:
            root = item["choices"][i] if "choices" in item else item["root"]
            series.append(
                dict(task=item["task"], root=root, first=1, last=1 if item.get("once") else 3, minutes=10)
            )
        histories.append(dict(id=f"planner-{i}", initial=data["initial"], series=series, split_week=None))
    return dict(version=data["version"], reviews=data["reviews"], histories=histories)


def responses(history):
    if history in ("planner-0", "planner-1"):
        data = json.loads(DATA.with_name("clarification.json").read_text(encoding="utf-8"))
        return {
            x["task"]: (x["choices"][int(history[-1])], not x.get("once"))
            for x in data["tasks"]
            if "choices" in x
        }
    return {"Have dinner with friends": ("eating", True), "Cenar con amigos": ("eating", True)}


class Clarifier:
    def __init__(self, history):
        self.responses = responses(history)
        self.preferences = {}
        self.asked = set()
        self.seen = Counter()
        self.events = []

    def decide(self, state, predict):
        task = state["task"]
        self.seen[task] += 1
        event = dict(eligible=task in self.responses, asked=False, answered=False, remembered=False)
        self.events.append(event)
        if task in state["corrections"]:
            self.preferences.pop(task, None)
            path = state["corrections"][task]
            return dict(action="reuse" if path else "abstain", path=path or "")
        if self.preferences.get(task) in state["paths"]:
            event["remembered"] = True
            return dict(action="reuse", path=self.preferences[task])
        info = {}
        answer = predict(info, self.seen[task])
        event.update(info, automatic=answer)
        confidence = info.get("confidence")
        if confidence == "unknown":
            return dict(action="abstain", path="")
        if confidence != "low":
            return answer
        usable = validate(answer, state["paths"])[1]
        # A skipped reporting preference leaves the known activity intact.
        fallback = answer if info.get("kind") == "preference" and usable else dict(action="abstain", path="")
        if info.get("kind") != "competing" and self.seen[task] == 1 and usable:
            event["provisional"] = True
            return answer
        options = [str(info.get(k, "")).strip().lower() for k in ("option_a", "option_b")]
        if task in self.asked or not info.get("question", "").strip() or len(set(options)) != 2:
            return fallback
        if any(
            validate(dict(action="reuse" if p in state["paths"] else "create", path=p), state["paths"])[0]
            == "invalid"
            for p in options
        ):
            return fallback
        self.asked.add(task)
        event["asked"] = True
        # Only an offered option may be selected. No free correction from a hidden target.
        selected, save = self.responses.get(task, (None, False))
        if selected not in options:
            return fallback
        event["answered"] = True
        if save:
            self.preferences[task] = selected
        return dict(action="reuse" if selected in state["paths"] else "create", path=selected)
