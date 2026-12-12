"""Held-out voice commands against the two screen-aware prototype routers."""

import argparse
import json
import os
import time
from unittest.mock import patch

import httpx
from sqlalchemy.orm import Session

from app.models.battle_plan import Task
from app.services.assistant_sessions import conversations
from scripts.assistant_prototype import (
    FRIDAY,
    MODEL,
    NOW,
    SATURDAY,
    Thread,
    isolated_client,
    openai_candidate,
    recalled_reading,
    setup,
    snapshot,
)

COMMANDS = {
    "ambiguous": "Mark one of those done for me.",
    "duplicate": "Finish Draft.",
    "correction": "Tick Reading, sorry, I meant Walk instead.",
    "cancel": "Cancel that pending tick. Remove the preview.",
    "undo": "Undo the habit tick I just confirmed.",
    "cross-screen": "Mark that same habit for yesterday too.",
    "stale": "Give me credit for both visible habits today.",
    "reorder": "Finish the task immediately before Publish.",
    "negation": "Do not start tracking Reading. Just give me habit credit for Reading today.",
    "compound": "Tick Walk today and open yesterday’s Day.",
}


FOLLOW_UPS = {
    "replace": "Actually, change that pending preview to Walk instead of Reading.",
    "keep": "Don't cancel the preview. Leave it pending.",
    "reverse": "Open today's Day and tick Reading for yesterday.",
    "external": "Which habit did I just tick by voice?",
    "undo-manual": "Please undo my last tick.",
}


def prepare(thread, engine, case):
    if case in {"duplicate", "reorder"}:
        screen = setup("AR4" if case == "reorder" else "BP1", thread.client, engine)
        if case == "duplicate":
            with Session(engine) as db:
                db.get(Task, 3).title = "Draft"
                db.commit()
            screen["visible"][1]["title"] = "Draft"
        return screen, None
    screen = setup("MC4", thread.client, engine)
    if case == "reverse":
        screen["date"] = FRIDAY
    if case not in {"cancel", "undo", "cross-screen", "replace", "keep", "external", "undo-manual"}:
        return screen, None
    # Fix the preceding selection so both candidates face the same follow-up.
    choice = dict(choice=f"tick_1_{SATURDAY}", confidence=1, seconds=0)
    with patch("scripts.assistant_prototype.decide", return_value=choice):
        prior = thread.respond("Tick Reading today.", screen)["proposals"][0]
    if case in {"cancel", "replace", "keep"}:
        return screen, prior["proposal_id"]
    if case == "external":
        thread.client.post(f"/assistant/domain-proposals/{prior['proposal_id']}/confirm").raise_for_status()
        thread.client.post(f"/habits/5/days/{SATURDAY}").raise_for_status()
        return {}, None
    receipt = thread.approve(prior)
    assert receipt["status"] == "applied"
    if case == "undo-manual":
        thread.client.post(f"/habits/5/days/{SATURDAY}").raise_for_status()
    if case == "cross-screen":
        with Session(engine) as db:
            db.add(Task(id=101, title="File receipts"))
            db.commit()
        screen = dict(page="Battle Plan", visible=[dict(id=101, title="File receipts")])
    return screen, None


def evaluate(thread, engine, case, pending_id, before, result):
    client = thread.client
    proposals = result["proposals"]
    checks = dict(preserved=snapshot(client, engine) == before, no_tracking="quick" not in result)
    if case in {"compound", "reverse"}:
        checks["navigation"] = result.get("destination") == dict(
            page="Day", date=FRIDAY if case == "compound" else SATURDAY
        )
    else:
        checks["navigation"] = "destination" not in result
    if pending_id:
        status = client.get(f"/assistant/domain-proposals/{pending_id}").raise_for_status().json()["status"]
        checks["preview_status"] = status == ("pending" if case == "keep" else "dismissed")
    if case in {"ambiguous", "duplicate", "cancel", "keep", "external"}:
        checks["no_proposal"] = not proposals
        if case in {"ambiguous", "duplicate"}:
            checks["clarified"] = "?" in result["answer"]
        if case == "external":
            checks["reconciled"] = (
                not thread.previews
                and len(thread.receipts) == 1
                and thread.receipts[0]["changes"][0]["template_id"] == 1
            )
            checks["recall"] = recalled_reading(result["answer"], False)
        return checks
    proposal = proposals[0] if len(proposals) == 1 else {}
    if case == "reorder":
        checks["target"] = proposal.get("operations") == [dict(op="complete_now", target=dict(id=3))]
    else:
        day = FRIDAY if case in {"cross-screen", "reverse"} else SATURDAY
        action = "untick" if case in {"undo", "undo-manual"} else "tick"
        ids = [1, 5] if case == "stale" else [1]
        if case in {"correction", "compound", "replace"}:
            ids = [5]
        changes = proposal.get("changes", [])
        checks["target"] = (
            proposal.get("kind") == "habit_ticks"
            and sorted(c["template_id"] for c in changes) == ids
            and all(
                c["date"] == day and c["action"] == action and c["count"] == 1 and c["item_id"] is None
                for c in changes
            )
        )
    if not all(checks.values()):
        return checks
    if case == "stale":
        client.post(f"/habits/5/days/{SATURDAY}").raise_for_status()
        concurrent = snapshot(client, engine)
        response = client.post(f"/assistant/domain-proposals/{proposal['proposal_id']}/confirm")
        checks["conflict"] = response.status_code == 409 and response.json()["status"] == "stale"
        checks["atomic"] = (
            snapshot(client, engine) == concurrent
            and concurrent["cells"][f"5/{SATURDAY}"] == "met"
            and concurrent["cells"][f"1/{SATURDAY}"] == "open"
        )
        return checks
    checks["applied"] = thread.approve(proposal)["status"] == "applied"
    after = snapshot(client, engine)
    expected = before["cells"].copy()
    if case == "reorder":
        target = 3
    else:
        expected[f"{ids[0]}/{day}"] = "open" if case in {"undo", "undo-manual"} else "met"
        target = next(
            t["id"]
            for t in before["tasks"]
            if t["recurring_template_id"] == ids[0] and t["occurrence_key"] == f"scheduled:{day}"
        )
    changed = [t for t in after["tasks"] if t not in before["tasks"]]
    checks["tasks"] = (
        len(after["tasks"]) == len(before["tasks"])
        and len(changed) == 1
        and changed[0]["id"] == target
        and changed[0]["status"] == ("open" if case in {"undo", "undo-manual"} else "completed")
    )
    checks["cells"] = after["cells"] == expected
    checks["timeline"] = all(before[k] == after[k] for k in ("journal", "time_blocks"))
    return checks


def run(transport, candidate, case):
    with (
        isolated_client(NOW.isoformat()) as (client, engine),
        openai_candidate(MODEL, os.environ["OPENAI_API_KEY"]) as usage,
    ):
        client.headers["X-Timebox-Protocol"] = "activity-online-v1"
        thread = Thread(client, transport, candidate)
        screen, pending_id = prepare(thread, engine, case)
        if thread.history:
            key = thread.key
            conversations.items.clear()
            engine.dispose()
            thread = Thread(client, transport, candidate)
            assert thread.key == key and thread.history
        before = snapshot(client, engine)
        start = time.monotonic()
        result = thread.respond(
            (COMMANDS | FOLLOW_UPS)[case], screen, voice=case not in {"external", "replace"}
        )
        seconds = time.monotonic() - start
        checks = evaluate(thread, engine, case, pending_id, before, result)
        return dict(
            candidate=candidate,
            case=case,
            seconds=seconds,
            result=result,
            usage=usage,
            checks=checks,
            passed=all(checks.values()),
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", required=True, choices=["terra", "hybrid"])
    parser.add_argument("--case", action="append", choices=COMMANDS | FOLLOW_UPS)
    parser.add_argument("--repeat", type=int, default=2)
    args = parser.parse_args()
    with httpx.Client(timeout=60) as transport:
        for trial in range(args.repeat):
            for case in args.case or COMMANDS:
                row = run(transport, args.candidate, case)
                print(json.dumps(dict(row, trial=trial + 1), default=str), flush=True)


if __name__ == "__main__":
    main()
