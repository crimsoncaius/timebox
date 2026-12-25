"""Correct and replay a synthetic set after the local workout browser journey."""

import asyncio
import json
import os
import sys
from contextlib import closing
from importlib import import_module
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "plugins/timebox"))
from server import create_server


async def review():
    os.environ.update(
        TIMEBOX_MCP_MODE="legacy",
        TIMEBOX_API_URL="http://127.0.0.1:18371",
        TIMEBOX_API_KEY="",
    )
    synthetic = os.environ.get("WORKOUT_REVIEW_DEV") == "1"
    if synthetic:
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
        origin = "http://127.0.0.1:18054"
        with closing(import_module("review-battle-plan").connect(origin, "alice")) as client:
            os.environ.update(
                TIMEBOX_MCP_MODE="benchmark",
                TIMEBOX_API_URL=origin,
                TIMEBOX_MCP_BENCHMARK_TOKEN=client.headers["Authorization"].removeprefix("Bearer "),
            )
    server = create_server(local_http=synthetic)

    async def call(name, **arguments):
        result = await server.call_tool(name, arguments)
        return json.loads(result[0].text)

    data = await call("read_workouts")
    earlier, later = sorted(data["workouts"].values(), key=lambda w: w["start"])[-2:]
    assert earlier["name"] == later["name"] == "Push"
    assert earlier["status"] == later["status"] == "finished"
    first = earlier["exercises"][0]
    assert first["id"] == "bench" and first["metrics"]["volume"] == 1890
    assert later["exercises"][0]["metrics"]["volume"] == 2030
    correction = dict(
        operation_id=str(uuid4()),
        revision=data["revision"],
        action="edit",
        workout=earlier["id"],
        exercise="bench",
        set_id=first["sets"][1]["id"],
        sets=[dict(weight=70, reps=10)],
    )
    for _ in range(2):
        updated = await call("record_workout", **correction)
        assert updated["revision"] == data["revision"] + 1
        saved = updated["workouts"][earlier["id"]]["exercises"][0]
        assert len(saved["sets"]) == 3 and saved["metrics"]["volume"] == 1960
    print("MCP correction and replay saved three sets at 1960 kg.")


if __name__ == "__main__":
    asyncio.run(review())
