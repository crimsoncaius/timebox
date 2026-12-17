"""Exercise the disposable Dev server as a second client, or fault the emulator's connection."""

import argparse
import asyncio
import json
import math
import os
import re
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from uuid import uuid4

import httpx

ORIGIN = "http://127.0.0.1:18055"
SNAPSHOT = "/sync/battle-plan/snapshot"
COMMANDS = "/sync/battle-plan/commands"
ACTIVE = "/tasks?state=active"
MODES = ("healthy", "paused", "hold", "delay", "ack", "echo", "drop")


def connect(origin, profile):
    client = httpx.Client(base_url=origin, trust_env=False, timeout=15)
    token = client.post(
        "/auth/v1/token?grant_type=dev", json={"profile": profile}
    ).raise_for_status()
    client.headers["Authorization"] = "Bearer " + token.json()["access_token"]
    client.post("/auth/session", json={"timezone": "Asia/Singapore"}).raise_for_status()
    return client


def summarize(path):
    text = path.read_text()
    samples = defaultdict(list)
    for metric, series in re.findall(r"(\w+) us=([0-9,]+)", text):
        samples[metric].extend(int(value) / 1000 for value in series.split(","))
    print(
        path,
        "completed:",
        text.count("OK (1 test)"),
        "failed:",
        text.count("FAILURES!!!"),
    )
    for metric, values in samples.items():
        values.sort()
        median, high = (
            values[math.ceil(len(values) * quantile) - 1] for quantile in (0.5, 0.95)
        )
        print(f"{metric}: n={len(values)} p50={median:.1f} ms p95={high:.1f} ms")


def measure(name, request, count=50):
    durations, sizes = [], []
    for _ in range(count):
        start = time.perf_counter_ns()
        try:
            responses = request()
            sizes.append(
                sum(len(response.raise_for_status().content) for response in responses)
            )
            durations.append(round((time.perf_counter_ns() - start) / 1e6, 2))
        except httpx.HTTPError as error:
            print(type(error).__name__)
    ordered = sorted(durations)
    print(
        json.dumps(
            {
                "name": name,
                "ms": durations,
                "bytes": sizes,
                "failures": count - len(ordered),
                "p50": ordered[math.ceil(len(ordered) * 0.50) - 1] if ordered else None,
                "p95": ordered[math.ceil(len(ordered) * 0.95) - 1] if ordered else None,
            }
        )
    )


def benchmark(client, candidate, *, window=False):
    tasks = client.get(ACTIVE).raise_for_status().json()["items"]
    print(
        json.dumps(
            {
                "tasks": len(tasks),
                "projects": len(client.get("/projects").raise_for_status().json()),
                "types": len(client.get("/task-types").raise_for_status().json()),
            }
        )
    )
    if candidate:
        snapshot = (
            client.post(SNAPSHOT, json={"revision": None, "operations": [], "window": window})
            .raise_for_status()
            .json()
        )
        assert snapshot["tasks"]["items"] == tasks
        if window:
            assert len(snapshot["days"]) == 8
            print(json.dumps({"days": len(snapshot["days"]), "blocks": sum(len(day["time_blocks"]) for day in snapshot["days"])}))
        for revision in (None, snapshot["revision"]):

            def pull(checkpoint=revision):
                response = client.post(
                    SNAPSHOT, json={"revision": checkpoint, "operations": [], "window": window}
                )
                assert (response.raise_for_status().json()["tasks"] is None) == (
                    checkpoint is not None
                )
                return [response]

            measure("replacement" if revision is None else "unchanged", pull)
    else:
        with ThreadPoolExecutor(max_workers=3) as pool:
            measure(
                "original",
                lambda: list(
                    pool.map(client.get, [ACTIVE, "/projects", "/task-types"])
                ),
            )


def replay(client):
    title = f"Review {uuid4().hex[:8]}"
    task_id = previous = None
    for suffix in ("", " edited", " final"):
        command = {
            "operation_id": str(uuid4()),
            "title": title + suffix,
            "task_id": task_id,
            "expected_title": previous,
        }
        receipt = client.post(COMMANDS, json=command).raise_for_status().json()
        assert task_id is None or receipt["task_id"] == task_id
        assert client.post(COMMANDS, json=command).raise_for_status().json() == receipt
        assert (
            client.post(
                COMMANDS, json=dict(command, title="Different intent")
            ).status_code
            == 409
        )
        snapshot = client.post(
            SNAPSHOT, json={"revision": None, "operations": [command["operation_id"]]}
        )
        assert snapshot.raise_for_status().json()["receipts"] == [receipt]
        task_id, previous = receipt["task_id"], command["title"]
        print(json.dumps(receipt))
    active = client.get(ACTIVE).raise_for_status().json()["items"]
    assert [
        (row["id"], row["title"]) for row in active if row["title"].startswith(title)
    ] == [(task_id, previous)]
    print("Verified one Task:", previous)


def seed_large(client):
    """Top up a disposable Dev planner. Existing sample rows stay at the front."""
    def rows():
        return client.get(ACTIVE).raise_for_status().json()["items"]

    tasks = rows()
    prefix = "Planner scale "
    if len(tasks) > 500 or sum(len(row["subtasks"]) for row in tasks) > 1000:
        raise ValueError("Use a smaller Dev fixture. This command only adds rows.")
    for index in range(len(tasks), 500):
        client.post("/tasks", json={
            "title": f"{prefix}{index}", "description": "Detail " * 40,
        }).raise_for_status()
    tasks = rows()
    parents = [row for row in tasks if row["title"].startswith(prefix)]
    remaining = 1000 - sum(len(row["subtasks"]) for row in tasks)
    if remaining and not parents:
        raise ValueError("No synthetic parent rows available. Start with fewer than 500 Tasks.")
    for index in range(remaining):
        parent = parents[index % len(parents)]
        client.post("/tasks", json={
            "title": f"Step {1001 - remaining + index}", "parent_id": parent["id"],
        }).raise_for_status()
    tasks = rows()
    counts = len(tasks), sum(len(row["subtasks"]) for row in tasks)
    if counts != (500, 1000):
        raise RuntimeError(f"Unexpected fixture counts {counts}")
    print("Verified 500 Tasks and 1,000 Subtasks")


def proxy(control):
    import uvicorn
    from fastapi import FastAPI, Request, Response

    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)

    @app.api_route("/{route:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def forward(request: Request, route: str):
        path = request.url.path
        mode = control.read_text().strip() if control.exists() else "healthy"
        covered = path in (
            COMMANDS,
            SNAPSHOT,
            "/tasks",
            "/projects",
            "/task-types",
        ) or path.startswith("/tasks/")
        if (
            covered
            and mode == "paused"
            or path == COMMANDS
            and mode == "hold"
            or path == SNAPSHOT
            and mode == "drop"
        ):
            print(
                json.dumps(
                    {"at": time.time(), "path": path, "mode": mode, "blocked": True}
                ),
                flush=True,
            )
            return Response(status_code=503)
        headers = {
            key: value
            for key, value in request.headers.items()
            if key not in ("host", "connection", "accept-encoding")
        }
        async with httpx.AsyncClient(trust_env=False, timeout=30) as client:
            result = await client.request(
                request.method,
                ORIGIN + path,
                params=request.query_params,
                content=await request.body(),
                headers=headers,
            )
        event = {
            "mode": mode,
            "at": time.time(),
            "path": path if covered else "other",
            "method": request.method,
            "status": result.status_code,
            "size": len(result.content),
        }
        if result.is_success and path in (COMMANDS, SNAPSHOT):
            payload = result.json()
            event["revision"] = payload["revision"]
            if path == COMMANDS:
                event["task_id"] = payload["task_id"]
                event["operation"] = payload["operation_id"][:8]
            else:
                event["receipts"] = len(payload["receipts"])
                event["window"] = (
                    "delta" if payload.get("delta") else "full" if payload["tasks"] else "unchanged"
                )
        if covered and (
            mode == "delay"
            or mode == "echo"
            and path == COMMANDS
            or mode == "ack"
            and path == SNAPSHOT
        ):
            await asyncio.sleep(3)
        dropped = path == COMMANDS and mode == "drop" and result.is_success
        event.update(sent=time.time(), dropped=dropped)
        print(json.dumps(event), flush=True)
        if dropped:
            return Response(status_code=504)
        return Response(
            result.content,
            status_code=result.status_code,
            media_type=result.headers.get("content-type"),
        )

    uvicorn.run(app, host="127.0.0.1", port=int(os.getenv("TIMEBOX_PROXY_PORT", "18054")), access_log=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        choices=[
            "proxy",
            "summarize",
            "baseline",
            "candidate",
            "window",
            "seed-large",
            "replay",
            "list",
            "rename",
            "trash",
            *MODES,
        ],
    )
    parser.add_argument("logs", nargs="*", type=Path)
    parser.add_argument("--profile", choices=["alice", "bob", "new"], default="alice")
    parser.add_argument("--control", type=Path, default=Path("artifacts/sync369/mode"))
    parser.add_argument("--task", type=int)
    parser.add_argument("--title")
    args = parser.parse_args()
    if args.action == "summarize":
        if not args.logs:
            parser.error("Supply the instrumentation log paths")
        for path in args.logs:
            summarize(path)
        return
    if args.logs:
        parser.error("Only summarize accepts log paths")
    if args.action in MODES:
        args.control.parent.mkdir(exist_ok=True, parents=True)
        temporary = args.control.with_suffix(".tmp")
        temporary.write_text(args.action)
        temporary.replace(args.control)
        return
    if args.action == "proxy":
        proxy(args.control)
        return
    with closing(
        connect(
            "http://127.0.0.1:18054" if args.action == "baseline" else ORIGIN,
            args.profile,
        )
    ) as client:
        if args.action in ("baseline", "candidate", "window"):
            benchmark(client, args.action != "baseline", window=args.action == "window")
        elif args.action == "seed-large":
            seed_large(client)
        elif args.action == "replay":
            replay(client)
        elif args.action == "list":
            for row in client.get(ACTIVE).raise_for_status().json()["items"]:
                print(row["id"], row["title"])
        else:
            if not args.task or args.action == "rename" and not args.title:
                parser.error("Supply --task and, for rename, --title")
            path = f"/tasks/{args.task}"
            response = (
                client.patch(path, json={"title": args.title})
                if args.action == "rename"
                else client.delete(path)
            )
            print(response.raise_for_status().status_code, time.time())


if __name__ == "__main__":
    main()
