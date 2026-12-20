"""Run an isolated, fault-injectable Timebox Dev account API for iPhone Simulator."""

import argparse
import json
import os
import signal
import socket
import subprocess
import sys
import time
from contextlib import closing
from datetime import datetime, timedelta
from importlib import import_module
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx

ROOT = Path(__file__).resolve().parents[2]
HOST = "127.0.0.1"
sys.path.insert(0, str(ROOT / "scripts"))
review = import_module("review-battle-plan")


def set_mode(control: Path, mode: str):
    # A concurrent request must see a complete mode, even during a switch.
    with NamedTemporaryFile(dir=control.parent, mode="w", delete=False) as temp:
        temp.write(mode)
    Path(temp.name).replace(control)


def wait_for_api(api: subprocess.Popen):
    deadline = time.monotonic() + 90
    with httpx.Client(base_url=review.ORIGIN, timeout=1, trust_env=False) as client:
        while api.poll() is None and time.monotonic() < deadline:
            try:
                if client.get("/health").is_success:
                    return
            except httpx.TransportError:
                pass
            time.sleep(0.2)
    raise SystemExit("The disposable API did not start. Check Docker and the backend dependencies.")


def serve(port: int, control: Path):
    for candidate in (port, port + 1):
        with socket.socket() as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind((HOST, candidate))
            except OSError:
                raise SystemExit(f"Port {candidate} unavailable. Choose another pair with --port.") from None

    # The existing Dev launcher owns the disposable Postgres container. Deliver
    # one interrupt to it during shutdown so its cleanup can finish.
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    sys.stdout.reconfigure(line_buffering=True)
    os.environ["TIMEBOX_PROXY_PORT"] = str(port)
    launcher = f"""
from scripts import dev_accounts
dev_accounts.API_PORT = {port + 1}
try:
    dev_accounts.main()
except KeyboardInterrupt:
    pass
"""
    with subprocess.Popen(
        [sys.executable, "-c", launcher],
        cwd=ROOT / "backend",
        start_new_session=True,
        env=dict(
            os.environ,
            DATABASE_URL="sqlite:///:memory:",
            TIMEBOX_BATTLE_PLAN_SYNC="1",
            TIMEBOX_BATTLE_PLAN_WRITES="1",
            LOCAL_CHATGPT="false",
            OPENAI_API_KEY="", OPENROUTER_API_KEY="", SUBQ_API_KEY="", JEV_API_KEY="",
            ASSISTANT_TRACE_ENDPOINT="",
        ),
    ) as api:
        try:
            wait_for_api(api)
            control.parent.mkdir(parents=True, exist_ok=True)
            try:
                with control.open("x") as file:
                    file.write("healthy")
            except FileExistsError:
                raise SystemExit(
                    f"Control file already exists at {control}. Choose another --port."
                ) from None
            try:
                print(f"Timebox Dev for iPhone Simulator at http://{HOST}:{port}")
                review.proxy(control)
            finally:
                control.unlink(missing_ok=True)
        finally:
            if api.poll() is None:
                api.send_signal(signal.SIGINT)


def verify(profile: str, title: str | None, count: int | None):
    # Read the committed state directly through a separate authenticated session.
    with closing(review.connect(review.ORIGIN, profile)) as client:
        tasks = client.get(review.ACTIVE).raise_for_status().json()["items"]
    matches = [task for task in tasks if title is None or task["title"] == title]
    print(json.dumps({"profile": profile, "active": len(tasks), "matches": len(matches)}))
    if count is not None and len(matches) != count:
        raise SystemExit(f"Expected {count} matching Tasks, found {len(matches)}.")


def review_day():
    """Fill only vacant intervals in Alice's disposable planner, through the public account API."""
    with closing(review.connect(review.ORIGIN, "alice")) as client:
        client.headers["X-Timebox-Protocol"] = "activity-online-v1"
        if client.get("/account").raise_for_status().json()["email"] != "alice@example.invalid":
            raise SystemExit("This action requires the synthetic Alice account.")
        snapshot = client.get("/activity").raise_for_status().json()
        now = datetime.fromisoformat(snapshot["server_at"]).astimezone(ZoneInfo(snapshot["reporting_timezone"]))
        anchor = now.replace(minute=0, second=0, microsecond=0)
        if snapshot["current"]:
            raise SystemExit("Leave Alice’s Current Activity in place. Try again after tracking stops.")

        def vacant(rows, start, end):
            return all(
                datetime.fromisoformat(row["end_at"]) <= start or datetime.fromisoformat(row["start_at"]) >= end
                for row in rows
            )

        planned = recorded = 0
        for offset, minutes, name, note in [
            (-90, 40, "Morning walk", "Take the park loop"),
            (-45, 45, "Read project brief", "Flag open questions for the team"),
            (0, 60, "Weekly planning", "Choose three priorities"),
            (70, 65, "Design review", "Review the navigation sketches"),
            (145, 30, "Team catch-up", "Agree on next steps"),
        ]:
            start = anchor + timedelta(minutes=offset)
            end = start + timedelta(minutes=minutes)
            if start.date() != end.date() or not vacant(snapshot["plans"], start, end):
                continue
            client.post(f"/days/{start.date()}/blocks", json={
                "name": name, "note": note, "task_type_id": None,
                "start_minute": start.hour * 60 + start.minute, "end_minute": end.hour * 60 + end.minute,
            }).raise_for_status()
            planned += 1

        device = "simulator-review-" + str(uuid4())
        for offset, minutes, name in [(-85, 35, "Walk in the park"), (-45, 30, "Review brief"), (-15, 15, "Tea break")]:
            start = anchor + timedelta(minutes=offset)
            end = start + timedelta(minutes=minutes)
            if not vacant(snapshot["records"], start, end):
                continue
            command = {
                "operation_id": str(uuid4()), "device_id": device, "sequence": recorded + 1, "kind": "add",
                "base_cursor": snapshot["cursor"], "action_at": snapshot["server_at"],
                "calibration": {"server_at": snapshot["server_at"], "offset_ms": 0},
                "effective": {"mode": "range", "at": start.isoformat(), "end": end.isoformat()},
                "name": name, "task_type_id": None,
            }
            snapshot = client.post("/activity/commands", json=command).raise_for_status().json()
            if snapshot["acknowledgement"]["outcome"] != "applied":
                raise SystemExit("The recording changed. Refresh Alice's Day before continuing.")
            recorded += 1
    print(json.dumps({"profile": "alice", "plans_added": planned, "recordings_added": recorded}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["serve", "verify", "review-day", *review.MODES])
    parser.add_argument("--port", type=int, default=18056, help="Proxy port. API uses the following port.")
    parser.add_argument("--profile", choices=["alice", "bob", "new"], default="alice")
    parser.add_argument("--title", help="Only count Tasks with this exact synthetic title.")
    parser.add_argument("--count", type=int, help="Fail if the match count differs.")
    args = parser.parse_args()
    if not 1024 <= args.port <= 65534:
        parser.error("Choose a port between 1024 and 65534.")
    review.ORIGIN = f"http://{HOST}:{args.port + 1}"
    control = ROOT / "artifacts" / "ios" / f"mode-{args.port}"
    if args.action == "serve":
        serve(args.port, control)
    elif not control.exists():
        parser.error("Start this checkout's fixture with serve and the same --port first.")
    elif args.action == "verify":
        verify(args.profile, args.title, args.count)
    elif args.action == "review-day":
        if args.profile != "alice" or control.read_text().strip() != "healthy":
            parser.error("Review Day requires Alice and a healthy fixture.")
        review_day()
    else:
        set_mode(control, args.action)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
