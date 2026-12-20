"""End-to-end check for the disposable iPhone fixture. Requires Docker."""

import json
import os
import socket
import subprocess
import sys
import time
from contextlib import closing
from uuid import uuid4

import httpx
import pytest
from fixture import HOST, ROOT, review


def free_pair():
    while True:
        with socket.socket() as proxy, socket.socket() as api:
            proxy.bind((HOST, 0))
            port = proxy.getsockname()[1]
            if port < 65535:
                try:
                    api.bind((HOST, port + 1))
                    return port
                except OSError:
                    pass


@pytest.mark.skipif(os.getenv("TIMEBOX_BATTLE_PLAN_POSTGRES") != "1", reason="requires Docker Postgres")
def test_isolated_replay():
    port = free_pair()
    origin = f"http://{HOST}:{port}"
    command = [sys.executable, str(ROOT / "ios/Testing/fixture.py"), "--port", str(port)]

    def run(*args, check=True):
        return subprocess.run([*command, *args], capture_output=True, check=check, text=True, timeout=20)

    with subprocess.Popen([*command, "serve"]) as runner:
        try:
            deadline = time.monotonic() + 95
            while True:
                assert runner.poll() is None and time.monotonic() < deadline
                try:
                    if httpx.get(origin + "/health", trust_env=False).is_success:
                        break
                except httpx.TransportError:
                    pass
                time.sleep(0.2)
            assert run("serve", check=False).returncode != 0
            run("verify", "--count", "3")
            run("verify", "--profile", "bob", "--count", "1")
            run("verify", "--profile", "new", "--count", "0")
            run("paused")
            assert run("review-day", check=False).returncode != 0
            with closing(review.connect(origin, "alice")) as client:
                assert client.get(review.ACTIVE).status_code == 503
                run("delay")
                before = time.monotonic()
                assert client.get(review.ACTIVE).is_success
                assert time.monotonic() - before >= 3

                task = {
                    "operation_id": str(uuid4()),
                    "title": "Synthetic iPhone Task",
                    "task_id": None,
                    "expected_title": None,
                }
                run("drop")
                assert client.post(review.COMMANDS, json=task).status_code == 504
                # The write succeeded even though its acknowledgement was lost.
                result = run("verify", "--title", task["title"], "--count", "1")
                assert json.loads(result.stdout) == {"profile": "alice", "active": 4, "matches": 1}
                run("healthy")
                receipt = client.post(review.COMMANDS, json=task).raise_for_status().json()
                assert client.post(review.COMMANDS, json=task).json() == receipt
                snapshot = (
                    client.post(
                        review.SNAPSHOT, json={"revision": None, "operations": [task["operation_id"]]}
                    )
                    .raise_for_status()
                    .json()
                )
                assert snapshot["receipts"] == [receipt]
                renamed = "Edited iPhone Task"
                edit = {
                    "task_id": receipt["task_id"],
                    "operation_id": str(uuid4()),
                    "expected_title": task["title"],
                    "title": renamed,
                }
                client.post(review.COMMANDS, json=edit).raise_for_status()
                run("verify", "--title", task["title"], "--count", "0")
                run("verify", "--title", renamed, "--count", "1")
                run("verify", "--profile", "bob", "--title", renamed, "--count", "0")
                mismatch = run("verify", "--title", renamed, "--count", "2", check=False)
                assert mismatch.returncode != 0 and renamed not in mismatch.stdout + mismatch.stderr
            assert run("review-day", "--profile", "bob", check=False).returncode != 0
            added = json.loads(run("review-day").stdout)
            assert added["plans_added"] >= 2 and added["recordings_added"] == 3
            with closing(review.connect(origin, "alice")) as reader:
                reader.headers["X-Timebox-Protocol"] = "activity-online-v1"
                saved = reader.get("/activity").raise_for_status().json()
            assert saved["current"] is None
            assert len(saved["plans"]) == 1 + added["plans_added"]
            assert {r["name"] for r in saved["records"]} == {"Walk in the park", "Review brief", "Tea break"}
            assert all(r["end_at"] for r in saved["records"])
            run("verify", "--title", renamed, "--count", "1")
        finally:
            runner.terminate()
            runner.wait(timeout=40)
    assert runner.returncode == 0
    assert run("healthy", check=False).returncode != 0
