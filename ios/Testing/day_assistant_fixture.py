"""Script Day's time question on disposable accounts. New User is for Day
tests, Bob is for the iPhone UI journey and Alice tests Reporting Time Zone.

Send "Plan lunch", "Plan lunch tomorrow" or "Plan lunch recovery". The last
one suppresses the save's response stream after FastAPI has committed it.
"Ask about drinks" in Conversation drops only the completion event.
"""

from contextvars import ContextVar
from datetime import date, timedelta
from unittest.mock import patch

from fixture_host import disposable_fixture, prepare_fixture

PORT = 18419
MARKER = {"script": "day-range-v1"}
RECOVERY = "Lunch recovery"
INTERRUPT = "ask about drinks"
ZONES = {f"set reporting time zone to {zone.lower()}": zone for zone in ("UTC", "Asia/Singapore")}
TURN = ContextVar("day_assistant_turn")


def scripted_models():
    from app.services.command_receipts import active_command
    from scripts.presentation_replay import FixtureModel

    # Work from this request, never from a shared sequence counter. Another
    # account or a cancelled question cannot advance the test user's script.
    job = active_command.get()
    body = job.request["body"] if job else TURN.get()
    message = body["message"].strip().lower()
    selection = body.get("selected_range")
    steps = []
    if message == INTERRUPT:
        steps.append(
            {
                "tool": "ask_user",
                "args": {
                    "prompt": "Tea or coffee?",
                    "kind": "single",
                    "options": ["Tea", "Coffee"],
                },
            }
        )
    if selection:
        change = {
            "action": "create_planned_block",
            "name": selection["name"],
            "date": {"kind": "absolute", "date": selection["date"]},
            "task_type_id": None,
            "start_minute": selection["start_minute"],
            "end_minute": selection["end_minute"],
        }
        steps.extend(
            [
                {
                    "tool": "read_activity",
                    "args": {"lane": "both", "when": selection["date"]},
                },
                {"tool": "change_plan", "args": {"change": change}},
            ]
        )
    elif message in ZONES:
        steps.append(
            {
                "tool": "propose_setting",
                "args": {"setting": "reporting_timezone", "timezone": ZONES[message]},
            }
        )
    elif message in {"plan lunch", "plan lunch tomorrow", "plan lunch recovery"}:
        day = date.fromisoformat(body["screen"]["date"])
        if message == "plan lunch tomorrow":
            day += timedelta(days=1)
        draft = {
            "name": RECOVERY if message == "plan lunch recovery" else "Lunch",
            "date": day.isoformat(),
            "start_minute": 720,
            "end_minute": 780,
        }
        steps.append(
            {
                "tool": "ask_user",
                "args": {
                    "prompt": "When is lunch?",
                    "kind": "time_range",
                    "draft": draft,
                },
            }
        )
    answer = (
        "Tea selected."
        if message == "tea" and body.get("reply_to")
        else "Review the change if needed."
    )
    steps.append({"answer": answer})
    return [FixtureModel(steps=steps)]


def serve():
    prepare_fixture(PORT)
    from app.services import assistant_agent
    from fastapi import Response

    from scripts import dev_accounts

    original = dev_accounts.create_app

    def create_app(*, review):
        app = original(review=review)
        dev_accounts.get_settings().openrouter_api_key = "fixture-only"
        lose_confirmation = {"/assistant/planning-proposals", "/assistant/domain-proposals"}
        domain_calls = {}

        @app.get("/ios-day-assistant-fixture")
        def marker():
            return MARKER

        @app.get("/ios-day-assistant-fixture/domain/{proposal_id}")
        def requests_for(proposal_id: str):
            return {"calls": domain_calls.get(proposal_id, [])}

        @app.middleware("http")
        async def select_turn(request, call_next):
            path = request.url.path
            if path.startswith("/assistant/domain-proposals/"):
                proposal_id, _, action = path.removeprefix("/assistant/domain-proposals/").partition("/")
                domain_calls.setdefault(proposal_id, []).append(action or request.method)
            if request.method == "POST" and path.endswith("/confirm"):
                family = path.rsplit("/", 2)[0]
                response = await call_next(request)
                # Drop one committed reply per proposal family, independently of test order.
                if response.status_code == 200 and family in lose_confirmation:
                    lose_confirmation.remove(family)
                    return Response(status_code=503)
                return response
            if not (
                request.method == "POST"
                and path.startswith("/assistant/conversations/")
                and path.endswith("/messages")
            ):
                return await call_next(request)
            body = await request.json()
            token = TURN.set(body)
            try:
                response = await call_next(request)
                if response.status_code != 200:
                    return response
                if body["message"].strip().lower() == INTERRUPT:
                    # Keep the real prompt visible but lose its terminal event.
                    data = b"".join([chunk async for chunk in response.body_iterator])
                    partial, _, _ = data.partition(b"event: completed\n")
                    return Response(content=partial, media_type="text/event-stream")
                if (body.get("selected_range") or {}).get("name") == RECOVERY:
                    # Draining the real stream lets the writer finish normally.
                    # Deliver no events, including the initial run acknowledgement.
                    async for _ in response.body_iterator:
                        pass
                    return Response(media_type="text/event-stream")
                return response
            finally:
                TURN.reset(token)

        return app

    dev_accounts.API_PORT = PORT
    with (
        patch.object(dev_accounts, "create_app", create_app),
        patch.object(assistant_agent, "create_models", scripted_models),
    ):
        dev_accounts.main()


def disposable_day_assistant():
    return disposable_fixture(
        __file__, PORT, "Day Assistant", "/ios-day-assistant-fixture", lambda data: data == MARKER
    )


if __name__ == "__main__":
    try:
        serve()
    except KeyboardInterrupt:
        pass
