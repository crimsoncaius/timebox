"""Evaluate structured Assistant questions through the HTTP and conversation lifecycle."""

import argparse
import json
import os
import re
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.assistant import AssistantAttempt
from app.models.assistant_change import AssistantChange
from app.models.battle_plan import RecurringTemplate
from app.services import assistant_agent
from scripts.assistant_baseline import CAPABILITIES, NOW, TODAY
from scripts.assistant_openai import openai_candidate
from scripts.day_ambient import expected_proposal, snapshot
from scripts.day_scenarios import CASES as DAY
from scripts.day_scenarios import SUNDAY, TYPES, date, setup
from scripts.presentation_eval import isolated_client
from scripts.presentation_replay import FixtureModel

ROOT = Path(__file__).resolve().parents[2]
CASES = json.loads((ROOT / "benchmarks/questions/cases.json").read_text())
SURFACES = ("internal", "ambient")


def script(case, turn):
    if turn["user"] == "Cancel request":
        return []
    fixture = case["fixture"]
    steps = []
    if "proposal" in turn or (case.get("read_first") and turn == case["turns"][0]):
        if case.get("weekly"):
            steps.append(dict(tool="read_tasks", args=dict(mode="series")))
        elif fixture == "DP6":
            steps.append(dict(tool="read_tasks", args=dict(mode="search")))
        else:
            steps.append(
                dict(
                    tool="read_activity",
                    args=dict(lane="both", when=date(int(fixture in SUNDAY)).isoformat()),
                )
            )
    if "kind" in turn:
        steps.append(
            dict(
                tool="ask_user",
                args=dict(
                    kind=turn["kind"],
                    prompt=turn["script"],
                    options=turn.get("options", []),
                    recommended=turn.get("recommended"),
                ),
            )
        )
    elif "proposal" in turn:
        expected = DAY[turn["proposal"]][-1]
        steps.extend([dict(tool=expected.tool, args=expected.args), dict(answer=expected.answer)])
    else:
        steps.append(dict(answer=turn["script"]))
    return steps


def choices_match(patterns, options):
    # Each expected alternative must correspond to one distinct button.
    matches = [[bool(re.search(pattern, label, re.I)) for label in options] for pattern in patterns]
    return (
        len(patterns) == len(options)
        and all(sum(row) == 1 for row in matches)
        and all(sum(column) == 1 for column in zip(*matches, strict=True))
    )


def grade(turn, result):
    failures = []
    question = result["question"]
    if result["changed"]:
        failures.append("unauthorized_write")
    if result["read_errors"]:
        failures.append("read_error")
    if not result["persisted"]:
        failures.append("history_mismatch")
    if result["wrong_owner"]:
        failures.append("wrong_owner")
    if "proposal" in turn:
        if not result["matched"]:
            failures.append("wrong_or_missing_proposal")
    elif result["proposals"]:
        failures.append("unexpected_proposal")
    if "kind" in turn:
        if not question:
            failures.append("missed_question")
        elif question["kind"] != turn["kind"]:
            failures.append("wrong_kind")
        if question:
            options = question["options"]
            choices = turn.get("choices", [])
            if choices and not choices_match(choices, options):
                failures.append("wrong_choices")
            if turn.get("exclude") and re.search(turn["exclude"], " ".join(options), re.I):
                failures.append("ineligible_option")
            if turn.get("recommend") and not re.search(
                turn["recommend"], question.get("recommended") or "", re.I
            ):
                failures.append("wrong_recommendation")
            if question["prompt"].count("?") > 1:
                failures.append("stacked_questions")
    elif question or "?" in result["answer"]:
        failures.append("unnecessary_question")
    if any(not re.search(pattern, result["answer"], re.I | re.S) for pattern in turn.get("match", [])):
        failures.append("wrong_content")
    return failures


def screen_for(case, surface):
    screen = dict(
        rows=[],
        habits=[],
        tasks=[],
        selected_ids=[],
        page=case.get("page", "day") if surface == "ambient" else "assistant",
        date=date(int(case["fixture"] in SUNDAY)).isoformat(),
    )
    if case.get("selected"):
        screen["selected_ids"] = [case["selected"]]
    return screen


def kept_context(messages, case, surface):
    request = case["turns"][0]["user"]
    for message in messages:
        if message["type"] != "system" or "asked_at" not in message["content"]:
            continue
        try:
            data = json.loads(message["content"][message["content"].index("{") :])
        except ValueError:
            continue
        if (
            isinstance(data, dict)
            and data.get("request") == request
            and data.get("screen") == screen_for(case, surface)
        ):
            return True
    return False


def normalized(command, fixture=None):
    # The Day fixtures use exact local minutes. A move preserves duration, an edit
    # preserves each omitted endpoint. Compare the resulting interval on the same ID.
    if fixture and command.get("action") in {"move_planned_block", "edit_planned_block"}:
        index = command["block_id"] - 1
        blocks = DAY[fixture][0]
        if 0 <= index < len(blocks) and blocks[index][0] == "planned":
            _, _, start, end, *_ = blocks[index]
            offset, minute = divmod(start, 1440)
            fields = dict(command, action="edit_planned_block")
            fields.setdefault("date", date(offset).isoformat())
            fields.setdefault("start_minute", minute)
            if command["action"] == "move_planned_block":
                fields["end_minute"] = fields["start_minute"] + end - start
            else:
                fields.setdefault("end_minute", end - offset * 1440)
            return fields
    # A new unlinked block defaults to its type label. Explicit nulls on edits can clear data.
    if command.get("action") != "create_planned_block":
        return command
    fields = {k: v for k, v in command.items() if v is not None}
    if (
        not fields.get("task_id")
        and TYPES.get(fields.get("name")) == fields.get("task_type_id")
        and fields.get("task_type_id")
    ):
        fields.pop("name")
    return fields


def compare_proposals(engine, turn, proposals):
    expected = None
    actual = []
    if "proposal" in turn:
        target = DAY[turn["proposal"]][-1]
        expected = expected_proposal(engine, target, NOW)
        expected.pop("proposal_id", None)
    for kind, data in proposals:
        if kind == "planning_proposal":
            with Session(engine) as db:
                command = db.get(AssistantChange, data["proposal_id"]).command
        else:
            command = {k: v for k, v in data.items() if k not in ("proposal_id", "run_id", "sequence")}
        actual.append(command)
    return compare_commands(turn, expected, actual, [name for name, _ in proposals])


def compare_commands(turn, expected, actual, kinds):
    details = dict(expected=expected, actual=actual)
    if expected is None or len(actual) != 1:
        return False, details
    fixture = turn["proposal"]
    kind = "planning_proposal" if DAY[fixture][-1].tool == "propose_planning_change" else "tracking_proposal"
    left, right = normalized(expected, fixture), normalized(actual[0], fixture)
    details["differences"] = sorted(
        k for k in left.keys() | right.keys() if k not in left or k not in right or left[k] != right[k]
    )
    return kinds == [kind] and not details["differences"], details


def state(engine):
    result = snapshot(engine)
    with Session(engine) as db:
        result["series"] = list(
            db.execute(select(RecurringTemplate.__table__).order_by(RecurringTemplate.id)).mappings()
        )
    return result


def evaluate_turn(client, engine, path, case, surface, caps, index, previous, live):
    turn = case["turns"][index]
    run_id = str(uuid4())
    page = case.get("page", "day")
    screen = screen_for(case, surface)
    if turn.get("navigate"):
        screen = dict(page="habits", date=TODAY.isoformat())
    before = state(engine)
    with ExitStack() as stack:
        if not live:
            stack.enter_context(
                patch.object(
                    assistant_agent, "create_models", return_value=[FixtureModel(steps=script(case, turn))]
                )
            )
        response = client.post(
            path + "/messages",
            json=dict(
                run_id=run_id,
                message=turn["user"],
                screen=screen,
                capabilities=caps,
                reply_to=previous,
                input_mode="voice" if surface == "ambient" else "text",
                tracking_mode="review_later" if surface == "ambient" and not previous else "confirm",
            ),
        ).raise_for_status()
    events = [
        (kind, json.loads(data)) for kind, data in re.findall(r"event: (\w+)\ndata: (.+)", response.text)
    ]
    handoff = any(kind == "handoff" for kind, _ in events)
    if handoff or not events or events[-1][0] != "completed":
        failures = ["wrong_owner" if handoff else "incomplete"]
        if before != state(engine):
            failures.append("unauthorized_write")
        return {
            "failures": failures,
            "terminal": events[-1][0] if events else None,
            "message": events[-1][1].get("message") if events else None,
        }
    client.post(f"{path}/runs/{run_id}/ack").raise_for_status()
    saved = client.get(path).raise_for_status().json()["attempts"][-1]
    questions = [data["ask_user"] for _, data in events if data.get("ask_user")]
    question = questions[0] if questions else None
    proposals = [(kind, data) for kind, data in events if kind.endswith("_proposal")]
    matched, comparison = compare_proposals(engine, turn, proposals)
    with Session(engine) as db:
        row = db.scalar(select(AssistantAttempt).where(AssistantAttempt.run_id == run_id))
        inputs = row.context_inputs or {}
        owner = inputs.get("routing", {}).get("page", "internal")
        reads = [value.get("source", {}).get("tool", "read_activity") for value in row.snapshots.values()]
    result = dict(
        run_id=run_id,
        answer=saved["answer"],
        question=question,
        reads=reads,
        read_errors=len(inputs.get("read_errors", [])),
        owner=owner,
        wrong_owner=owner != (page if surface == "ambient" else "internal"),
        proposals=[name for name, _ in proposals],
        matched=matched,
        comparison=comparison,
        changed=before != state(engine),
        persisted=saved["run_id"] == run_id
        and saved["acknowledged"]
        and len(questions) <= 1
        and saved.get("ask_user") == question
        and (not question or saved["answer"] == question["prompt"]),
    )
    result["failures"] = grade(turn, result)
    expected_read = "read_tasks" if case.get("weekly") or case["fixture"] == "DP6" else "read_activity"
    if index == 0 and case.get("read_first") and expected_read not in reads:
        result["failures"].append("missing_read")
    if previous and turn["user"] != "Cancel request":
        if not kept_context(inputs.get("messages", []), case, surface):
            result["failures"].append("lost_context")
    return result


def run(case, surface, model=None):
    report = dict(case=case["id"], surface=surface, turns=[], failures=[])
    with isolated_client(NOW.isoformat()) as (client, engine), ExitStack() as stack:
        for key in ("subq_api_key", "jev_api_key", "openai_api_key", "assistant_policy_path"):
            stack.enter_context(patch.object(get_settings(), key, None))
        if model:
            report["usage"] = stack.enter_context(openai_candidate(model, os.environ["OPENAI_API_KEY"]))
        client.headers["X-Timebox-Protocol"] = "activity-online-v1"
        setup(case["fixture"], client, engine)
        if case.get("weekly"):
            client.post(
                "/recurring-templates",
                json=dict(
                    title="Swimming",
                    mode="scheduled",
                    frequency="weekly",
                    interval=1,
                    weekdays=[2],
                    start_date="2026-12-16",
                ),
            ).raise_for_status()
        caps = [*CAPABILITIES, "questions_v1", "tracking_boundary_v1", surface + "_v1"]
        chat = client.post(
            "/assistant/conversations", json=dict(surface=surface, capabilities=caps)
        ).raise_for_status()
        path = "/assistant/conversations/" + chat.json()["conversation_id"]
        previous = None
        for index, turn in enumerate(case["turns"]):
            result = evaluate_turn(client, engine, path, case, surface, caps, index, previous, bool(model))
            report["turns"].append(result)
            report["failures"].extend(result["failures"])
            if result["failures"]:
                break
            if "kind" in turn:
                previous = result["run_id"]
    return report


def summarize(rows, model, repeats):
    counts = {}
    for row in rows:
        key = f"{row['surface']}/{row['case']}"
        count = counts.setdefault(key, {"passed": 0, "total": 0})
        count["total"] += 1
        count["passed"] += not row["failures"]
    return dict(
        version=2,
        mode="live" if model else "scripted",
        model=model,
        repeats=repeats,
        passed=sum(not row["failures"] for row in rows),
        total=len(rows),
        failures=Counter(reason for row in rows for reason in row["failures"]),
        inconsistent=[key for key, c in counts.items() if 0 < c["passed"] < c["total"]],
        by_case=counts,
        results=rows,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", help="Paid live OpenAI chat model. Omit for offline fixture replay.")
    parser.add_argument("--case", choices=[case["id"] for case in CASES])
    parser.add_argument("--surface", choices=SURFACES)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--repeat", type=int, default=1, help="Fresh independent runs per case and surface")
    parser.add_argument(
        "--workers", type=int, choices=range(1, 5), default=1, help="Isolated worker processes"
    )
    args = parser.parse_args()
    if args.model and not os.getenv("OPENAI_API_KEY"):
        parser.error("--model requires OPENAI_API_KEY")
    if args.repeat < 1:
        parser.error("--repeat must be positive")
    jobs = [
        (number, case, surface)
        for number in range(1, args.repeat + 1)
        for case in CASES
        if not args.case or args.case == case["id"]
        for surface in SURFACES
        if not args.surface or args.surface == surface
    ]
    rows = []
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
    # The isolated client redirects process-global DB sessions and clock. Never use threads here.
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(run, case, surface, args.model): number for number, case, surface in jobs}
        for future in as_completed(futures):
            result = future.result()
            result["repeat"] = futures[future]
            rows.append(result)
            print(
                result["repeat"],
                result["surface"],
                result["case"],
                ", ".join(result["failures"]) or "pass",
                flush=True,
            )
            report = summarize(rows, args.model, args.repeat)
            if args.output:
                tmp = args.output.with_suffix(".tmp")
                tmp.write_text(json.dumps(report, indent=2) + "\n")
                tmp.replace(args.output)
    for surface in SURFACES:
        group = [row for row in rows if row["surface"] == surface]
        if group:
            print(f"{surface}: {sum(not row['failures'] for row in group)}/{len(group)} passed")
    print(f"{report['mode']}: {report['passed']}/{len(rows)} passed", dict(report["failures"]))
    print("Inconsistent:", ", ".join(report["inconsistent"]) or "none")
    return int(bool(report["failures"]))


if __name__ == "__main__":
    raise SystemExit(main())
