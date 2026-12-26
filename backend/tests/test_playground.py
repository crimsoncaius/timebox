import asyncio
import json
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from scripts.playground.__main__ import app
from scripts.playground.runtime import Base, Experiment, copy_planner, get_settings, price, run, seed
from scripts.presentation_replay import FixtureModel

DAY = dict(page="day", date="2026-10-08", selected_ids=["planned_block:1"])


def test_scripted_trace():
    trace = run(Experiment(message="Read my day", screen=DAY, demo=True))
    assert trace["status"] == "completed"
    assert [r["name"] for r in trace["rows"] if r["kind"] == "tool"] == ["read_activity"]
    models = [r for r in trace["rows"] if r["kind"] == "model"]
    assert len(models) == 2
    assert all(0 <= m["ttft"] <= m["end"] - m["start"] + 0.001 for m in models)
    assert [task["label"] for task in trace["screen"]["tasks"]] == ["Fix calendar export", "Review pull request"]
    assert "planned_block:1" in json.dumps(models[0])
    assert not models[0]["usage"]
    assert [r["details"]["accepted"] for r in trace["rows"] if r["kind"] == "router"] == [{"stay": "stay"}]


def test_day_can_save_a_meeting_in_the_sample_planner():
    change = dict(
        action="create_planned_block",
        date=dict(kind="day_offset", days=0),
        start_minute=1371,
        end_minute=1411,
        name="meeting",
        task_type_id=None,
    )
    model = FixtureModel(
        steps=[
            dict(tool="read_activity", args=dict(when="today", lane="planned")),
            dict(tool="change_plan", args=dict(change=change)),
            dict(answer="Awaiting server checks."),
        ]
    )
    with patch("scripts.playground.runtime.FixtureModel", return_value=model):
        trace = run(Experiment(message="Plan meeting today at 22:51 for 40 minutes", screen=DAY, demo=True))
    assert trace["status"] == "completed"
    receipt = dict(trace["events"])["tracking_result"]
    assert receipt["status"] == "recorded" and receipt["undo_available"]
    assert "22:51–23:31" in receipt["message"]


@pytest.mark.parametrize("destination", ["day", "habits", "internal"])
def test_provider_usage_and_routing(monkeypatch, destination):
    started = set()
    all_started = asyncio.Event()

    async def fake(request):
        body = json.loads(request.content)
        if request.url.host == "api.subq.ai":
            stage = "redirect" if "destination" in body["questions"] else "stay"
            started.add(stage)
            if len(started) == 2:
                all_started.set()
            await asyncio.wait_for(all_started.wait(), 2)
            if destination == "day" and stage != "stay":
                await asyncio.Future()
            values = {
                "stay": "stay" if destination == "day" else "route",
                "destination": destination,
                "action": "act",
                "day": "none",
            }
            return httpx.Response(200, json={"answers": {
                q: {"choice": values[q], "confidence": 0.93, "type": "choice"} for q in body["questions"]
            }})
        assert body["model"] == "candidate"
        events = [
            dict(choices=[dict(delta={"content": '{"presentation":"none"}\nDone'}, finish_reason="stop")]),
            dict(
                choices=[],
                usage=dict(
                    prompt_tokens=100, prompt_tokens_details=dict(cached_tokens=40), completion_tokens=10
                ),
            ),
        ]
        return httpx.Response(
            200, text="".join("data: " + json.dumps(e) + "\n" for e in events) + "data: [DONE]\n"
        )

    original = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: original(transport=httpx.MockTransport(fake), **kw)
    )
    with (
        patch.object(get_settings(), "openai_api_key", "fake-secret"),
        patch.object(get_settings(), "subq_api_key", "fake-secret"),
    ):
        trace = run(
            Experiment(
                message="What is next?",
                screen=DAY,
                model="candidate",
                rates=(2, 1, 5),
                history=[dict(role="user", content="prior request")],
                instructions="Answer briefly",
            )
        )
    assert trace["status"] == "completed"
    model = next(r for r in trace["rows"] if r["kind"] == "model")
    assert model["usage"] == dict(input=100, cached=40, output=10, usd=0.00021)
    decisions = {r["details"]["stage"]: r for r in trace["rows"] if r["kind"] == "router"}
    assert set(decisions) == {"stay", "redirect"}
    assert max(r["start"] for r in decisions.values()) <= min(r["end"] for r in decisions.values())
    assert max(r["end"] for r in decisions.values()) <= model["start"]
    if destination == "day":
        assert decisions["stay"]["details"]["accepted"] == {"stay": "stay"}
        assert decisions["redirect"]["status"] == "cancelled"
    else:
        assert decisions["stay"]["details"]["accepted"] == {"stay": "route"}
        assert decisions["redirect"]["details"]["accepted"] == {
            "destination": destination, "action": "act", "day": "none",
        }
    assert model["details"]["page"] == destination
    assert len([r for r in trace["rows"] if r["kind"] == "model"]) == 1
    assert "fake-secret" not in json.dumps(trace)
    assert "prior request" in json.dumps(model)
    assert "Answer briefly" in json.dumps(model)
    assert price(dict(input_tokens=2, output_tokens=3), (None, None, None))["usd"] is None


def test_isolation(tmp_path):
    url = "sqlite:///" + str(tmp_path / "source.sqlite")
    source = create_engine(url)
    target = create_engine("sqlite://")
    for engine in (source, target):
        Base.metadata.create_all(engine)
    seed(source)
    copy_planner(url, target)
    with target.begin() as db:
        assert db.scalar(text("select count(*) from tasks")) > 0
        db.execute(text("delete from tasks"))
    with source.connect() as db:
        assert db.scalar(text("select count(*) from tasks")) > 0
    from app.services import assistant_ambient

    with (
        patch.object(assistant_ambient, "decide", return_value=assistant_ambient.Route("habits", True)),
        patch.object(get_settings(), "database_url", url),
        patch.object(get_settings(), "subq_api_key", "scripted"),
    ):
        result = run(Experiment(message="Open Habits", source="planner", screen=DAY))
        assert result["status"] == "completed"
        assert any(r["name"] == "navigation habits" for r in result["rows"])
    with source.connect() as db:
        assert db.scalar(text("select count(*) from assistant_attempts")) == 0
    source.dispose()
    target.dispose()


def test_local_only():
    client = TestClient(app, base_url="http://localhost")
    assert client.post("/run", json={}).status_code == 403
    assert client.get("/", headers={"host": "elsewhere.example"}).status_code == 400
    with pytest.raises(ValueError, match="scripted"):
        run(Experiment(message="test", demo=True, source="planner", screen=DAY))


@pytest.mark.parametrize(
    "message,action", [("Take me to habits page", "navigate"), ("Show me yesterday's habits", "yesterday")]
)
def test_navigation_uses_all_decisions_without_a_chat_call(monkeypatch, message, action):
    async def request(payload, timeout):
        questions = payload["questions"]
        if "destination" in questions:
            assert "day" not in questions["destination"]["criteria"]
            assert "destination" not in payload["state"]
        values = {"stay": "route", "destination": "habits", "action": "navigate",
                  "day": "none" if action == "navigate" else action}
        return {"answers": {q: {"type": "choice", "choice": values[q], "confidence": 0.97} for q in questions}}

    monkeypatch.setattr(get_settings(), "subq_api_key", "fake")
    monkeypatch.setattr(get_settings(), "openai_api_key", None)
    monkeypatch.setattr(get_settings(), "openrouter_api_key", None)
    monkeypatch.setattr("app.ai.decisions.send", request)
    trace = run(Experiment(message=message, screen=DAY, router_usd=0.001))
    rows = trace["rows"]
    assert [r["kind"] for r in rows] == ["setup", "router", "router", "event"]
    accepted = {r["details"]["stage"]: r["details"]["accepted"] for r in rows[1:3]}
    assert accepted == {"stay": {"stay": "route"}, "redirect": {
        "destination": "habits", "action": "navigate", "day": "none" if action == "navigate" else action}}
    assert sum(r.get("usd", 0) for r in rows) == 0.002
    assert [kind for kind, _ in trace["events"]] == ["started", "navigation", "completed"]
    assert trace["events"][1][1]["page"] == "habits"
    assert ("date" in trace["events"][1][1]) == (action == "yesterday")
