"""Run the native client checks against fresh, synthetic, loopback-only accounts."""

import os
import re
import subprocess
import sys
import time
from contextlib import closing, contextmanager

import httpx
from assistant_fixture import disposable_assistant
from calendar_fixture import disposable_calendar
from day_assistant_fixture import disposable_day_assistant
from fixture import HOST, ROOT, review
from quick_fixture import disposable_quick

FIXTURE = [sys.executable, str(ROOT / "ios/Testing/fixture.py")]


@contextmanager
def disposable(port: int):
    control = ROOT / "artifacts/ios" / f"mode-{port}"
    if control.exists():
        raise SystemExit(f"Another fixture owns {control}. Leave it running and wait for that run to finish.")
    # Only stop the process launched here. The fixture refuses a busy port and
    # owns the lifetime of its backend and disposable Postgres container.
    with subprocess.Popen([*FIXTURE, "serve", "--port", str(port)], start_new_session=True) as server:
        try:
            deadline = time.monotonic() + 100
            with httpx.Client(base_url=f"http://{HOST}:{port}", trust_env=False, timeout=2) as client:
                while True:
                    if server.poll() is not None or time.monotonic() >= deadline:
                        raise SystemExit(f"Failed to start the fixture on {port}.")
                    try:
                        if control.is_file() and client.get("/health").is_success:
                            break
                    except httpx.TransportError:
                        pass
                    time.sleep(0.25)
            yield
        finally:
            if server.poll() is None:
                server.terminate()
            server.wait(timeout=60)


def check_counts(alice: int, port: int = 18290):
    for profile, count in (("alice", alice), ("bob", 1), ("new", 0)):
        subprocess.run([*FIXTURE, "verify", "--port", str(port), "--profile", profile, "--count", str(count)], check=True)


def check_planner(port: int = 18290):
    with closing(review.connect(f"http://{HOST}:{port + 1}", "alice")) as client:
        client.headers["X-Timebox-Protocol"] = "activity-online-v1"
        snapshot = client.post(
            "/sync/battle-plan/snapshot?incremental=true",
            json={"revision": None, "window": True, "operations": []},
        ).raise_for_status().json()
    tasks = snapshot["tasks"]["items"]
    added = [t for t in tasks if t["title"].startswith("Share samples ")]
    if len(added) != 1 or [s["title"] for s in added[0]["subtasks"]] != ["Pack labels"]:
        raise SystemExit("Expected one Task with its restored Subtask from the account UI test.")
    weekly = next(task for task in tasks if task["title"] == "Draft weekly plan")
    times = [
        (block["start_minute"], block["end_minute"])
        for day in snapshot["days"]
        for block in day["time_blocks"]
        if block["lane"] == "planned" and block["task_id"] == weekly["id"]
    ]
    if times != [(545, 605)]:
        raise SystemExit("Expected one moved Planned Block with its original Task link.")
    print("Verified the new Task, restored Subtask and linked 09:05–10:05 Planned Block in a fresh session.")


def check_focus(port: int = 18290):
    with closing(review.connect(f"http://{HOST}:{port + 1}", "bob")) as client:
        client.headers["X-Timebox-Protocol"] = "activity-online-v1"
        snapshot = client.get("/activity").raise_for_status().json()
    records = snapshot["records"]
    if (
        snapshot["current"] is not None or len(records) != 1
        or records[0]["name"] != "Check sample labels" or not records[0]["end_at"]
        or records[0]["note"] != "Sent for review"
    ):
        raise SystemExit("Expected one stopped recording after entering and exiting Focus.")
    print("Verified one stopped recording and its Focus note from a fresh session.")


def check_typed_handoff():
    with closing(review.connect(f"http://{HOST}:18419", "alice")) as client:
        client.headers["X-Timebox-Protocol"] = "activity-online-v1"
        snapshot = client.get("/activity").raise_for_status().json()
        conversations = client.get("/assistant/conversations").raise_for_status().json()["items"]
        questions = []
        for conversation in conversations:
            path = f"/assistant/conversations/{conversation['conversation_id']}"
            attempts = client.get(path).raise_for_status().json()["attempts"]
            questions.extend(turn for turn in attempts if turn["question"] == "What is next?")
    if (
        len(questions) != 1 or questions[0]["status"] != "completed"
        or questions[0]["answer"] != "Review the change if needed."
    ):
        raise SystemExit("Expected one completed Assistant reply to the typed Quick Tracking question.")
    if snapshot["current"] is not None or snapshot["records"]:
        raise SystemExit("The typed Assistant question must not start or save a recording.")
    print("Verified one typed Quick Tracking handoff and no recording in a fresh session.")


def check_day_undo():
    # Bob belongs to the dock UI journey on this server. Check both committed
    # actions so an empty Day alone cannot pass for a successful Undo.
    with closing(review.connect(f"http://{HOST}:18419", "bob")) as client:
        client.headers["X-Timebox-Protocol"] = "activity-online-v1"
        records = client.get("/account/export").raise_for_status().json()["records"]
    history = [item for item in records["change_history"] if item["source"] == "assistant"]
    if records["time_blocks"] or [item["summary"] for item in history] != [
        "Added Planned Block “Lunch”", "Removed Planned Block “Lunch”",
    ]:
        raise SystemExit("Expected exactly one Assistant addition, its removal and an empty Day.")
    details = history[0]["details"]
    if not details or history[1]["details"] != details or not re.match(
        r"Time \d{4}-\d{2}-\d{2} 12:05 to 13:05\.", details[0]
    ):
        raise SystemExit("The Assistant save and Undo must refer to the edited 12:05–13:05 interval.")
    print("Verified the edited Lunch interval and Undo from a fresh session.")


def main():
    if not os.environ.get("SIMULATOR_ID"):
        raise SystemExit("Choose an isolated iPhone Simulator with SIMULATOR_ID.")
    with (
        disposable(18290),
        disposable(18266),
        disposable(18268),
        disposable_assistant(),
        disposable_calendar(),
        disposable_day_assistant(),
        disposable_quick(),
    ):
        check_counts(3)
        subprocess.run(
            [str(ROOT / "ios/verify.sh")],
            cwd=ROOT,
            env=dict(
                os.environ,
                TIMEBOX_TRACKING_FIXTURE="1",
                TIMEBOX_DAY_FIXTURE="1",
                TEST_RUNNER_TIMEBOX_DAY_FIXTURE="1",
                TEST_RUNNER_TIMEBOX_ACCOUNT_FIXTURE="1",
                TEST_RUNNER_TIMEBOX_ASSISTANT_FIXTURE="1",
                TEST_RUNNER_TIMEBOX_CALENDAR_FIXTURE="1",
                TEST_RUNNER_TIMEBOX_DAY_ASSISTANT_FIXTURE="1",
                TEST_RUNNER_TIMEBOX_QUICK_FIXTURE="1",
            ),
            check=True,
        )
        check_counts(4)
        check_planner()
        check_focus()
        check_day_undo()
        check_typed_handoff()


if __name__ == "__main__":
    main()
