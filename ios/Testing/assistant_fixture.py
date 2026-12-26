"""Run the iPhone Assistant journey on a disposable Dev API with a scripted chat model.

For AccountUITests/testReopeningConnectedAssistantsReloadsGrants, start a separate
fresh instance with TIMEBOX_ASSISTANT_PORT=18387. Run just that UI test with
TEST_RUNNER_TIMEBOX_ASSISTANT_UI_PORT=18387. ExternalAssistantFixtureTests can
use TEST_RUNNER_TIMEBOX_ASSISTANT_PORT in its own run. The default is 18376.
"""

import os
from contextvars import ContextVar
from datetime import timedelta
from typing import Annotated
from unittest.mock import patch
from uuid import UUID, uuid4

import httpx
from fixture_host import HOST, disposable_fixture, prepare_fixture

PORT = 18376
MARKER = {"script": "create-task-v1"}


def install_connector(app):
    """Keep disposable MCP tokens inside this loopback process."""
    from app.core.time import today_in_tz, utc_now
    from app.multi_user import interactive_identity
    from app.services import change_history
    from fastapi import Depends, HTTPException, Request
    from scripts.dev_accounts import TIMEZONE
    from tests.test_mcp_auth import issue

    clients = {}

    @app.post("/ios-assistant-fixture/connector/{step}")
    def exercise(step: str, request: Request, identity: Annotated[object, Depends(interactive_identity)]):
        if identity.email != "bob@example.invalid":
            raise HTTPException(403)
        with httpx.Client(base_url=f"http://{HOST}:{PORT}", trust_env=False, timeout=10) as api:
            if step == "connect" and not clients:
                user = {"Authorization": request.headers["authorization"]}
                for role in ("reader", "writer"):
                    clients[role], _, _ = issue(api, user=user, write=role == "writer")
                return {"connected": True}
            if not {"reader", "writer"}.issubset(clients):
                raise HTTPException(409)
            if step == "reconnect" and "new" not in clients:
                user = {"Authorization": request.headers["authorization"]}
                clients["new"], _, _ = issue(api, user=user)
                return {"connected": True}
            if step == "access":
                return {role: api.get("/tasks", headers=headers).status_code for role, headers in clients.items()}
            if step == "write":
                response = {}
                for role, headers in clients.items():
                    result = api.post("/tasks", headers=headers, json={"title": "Read the proofs"})
                    response[role] = result.status_code
                    if result.status_code == 201:
                        response["task_id"] = result.json()["id"]
                return response
            if step == "blocks":
                # Keep three consecutive additions in one history minute.
                day = today_in_tz(TIMEZONE)
                with patch.object(change_history, "utc_now", return_value=utc_now()):
                    for start, label in ((660, "Write"), (540, "Read"), (600, "Plan")):
                        api.post(
                            f"/days/{day}/blocks",
                            headers=clients["writer"],
                            json={"name": label, "start_minute": start, "end_minute": start + 30, "task_type_id": None},
                        ).raise_for_status()
                return {"date": day.isoformat()}
        raise HTTPException(400)


def seed_alice(owner: UUID) -> int:
    """Record a real, finished Assistant interval in Alice's planner."""
    from zoneinfo import ZoneInfo

    from app.core.time import utc_now
    from app.services import assistant_reviews as reviews
    from app.services import assistant_storage as storage
    from app.services.account_context import current_owner
    from scripts.dev_accounts import TIMEZONE

    now = utc_now()
    # Keep start and stop in one completed reporting day, even near midnight.
    start = (now.astimezone(ZoneInfo(TIMEZONE)) - timedelta(days=1)).replace(
        hour=10, minute=0, second=0, microsecond=0
    )
    token = current_owner.set(owner)
    try:
        category = reviews.listing()["task_types"][0]
        conversation = str(uuid4())
        storage.create(conversation, ["tracking_proposal_v1"])
        for action, at, question in (
            ("track", start, "Start reading at ten"),
            ("stop", start + timedelta(minutes=30), "Stop reading at ten thirty"),
        ):
            cursor = reviews.activity_cursor()
            run = str(uuid4())
            storage.begin(conversation, run, question, "fixture")
            reviews.configure(run, "review_later")
            proposal = {
                "proposal_id": str(uuid4()),
                "action": action,
                "task_types": [{"id": category["id"], "path": category["name"]}],
                "block_name": "Reading",
                "at": at.isoformat(),
                "proposed_at": now.isoformat(),
                "expires_at": (now + timedelta(minutes=15)).isoformat(),
                "reporting_timezone": TIMEZONE,
            }
            storage.capture(run, "", {}, None, "completed", proposal=proposal)
            receipt = reviews.execute_run(
                run, expected_cursor=cursor, day=True, protocol="activity-online-v1"
            )
            if receipt["status"] != "recorded":
                raise RuntimeError(f"Recording fixture failed: {receipt.get('message')}")
            if action == "track":
                review_id = receipt["review_id"]
        return review_id
    finally:
        current_owner.reset(token)


def serve():
    prepare_fixture(
        PORT,
        TIMEBOX_OAUTH_ISSUER="https://api.example.test",
        TIMEBOX_MCP_PUBLIC_URL="https://mcp.example.test/mcp",
        TIMEBOX_MCP_CONSENT_URL="https://app.example.test/",
        TIMEBOX_MCP_REDIRECT_URIS="https://client.example.test/return",
    )
    from app.services import assistant_agent, command_receipts, task_type_inference
    from fastapi.responses import JSONResponse
    from tests.test_assistant_loop import answer, call
    from tests.test_assistant_tracking import scripted

    from scripts import dev_accounts

    classified = []
    tracking = ContextVar("fixture_tracking", default=False)

    def classify(name, paths):
        if name != "Pack the iPhone fixture":
            return None, []
        classified.append(name)
        return "preparation", []

    def models():
        # Same model boundary as the backend's task stream tests. FastAPI,
        # tools, eligibility, SSE, confirmation and receipts are all real.
        job = command_receipts.active_command.get()
        if (job.request["body"]["message"] == "Start packing a case" if job else tracking.get()):
            return [scripted(call("propose_tracking", {
                "action": "track", "task_type_paths": ["preparation"], "block_name": "Pack a case"
            }), answer())]
        operation = {
            "op": "create_task",
            "ref": "pack",
            "title": "Pack the iPhone fixture",
        }
        return [
            scripted(
                call("propose_task_changes", {"operations": [operation]}), answer()
            )
        ]

    original = dev_accounts.create_app

    def create_app(*, review):
        app = original(review=review)
        install_connector(app)
        # Dev uses Alice as the administrator. Its runtime engine is ready now.
        review_id = seed_alice(UUID(os.environ["TIMEBOX_ADMIN_ACCOUNT_ID"]))
        lose_reply = True
        lose_tracking = True

        @app.middleware("http")
        async def simulate_interruption(request, call_next):
            nonlocal lose_reply, lose_tracking
            if request.method == "POST" and request.url.path.endswith("/messages"):
                body = await request.json()
                token = tracking.set(body.get("message") == "Start packing a case")
                try:
                    return await call_next(request)
                finally:
                    tracking.reset(token)
            response = await call_next(request)
            if (
                lose_tracking and request.method == "POST" and response.status_code == 200
                and request.url.path == "/activity/commands"
            ):
                lose_tracking = False
                return JSONResponse({"detail": "Fixture lost the activity reply."}, status_code=503)
            if (
                lose_reply and request.method == "POST" and response.status_code == 200
                and request.url.path == f"/assistant/reviews/{review_id}/correct-event"
            ):
                # The transaction committed, but the phone receives no receipt.
                lose_reply = False
                return JSONResponse({"detail": "Fixture lost the correction reply."}, status_code=503)
            return response

        # The send route checks provider availability before calling the model.
        dev_accounts.get_settings().openrouter_api_key = "fixture-only"

        @app.get("/ios-assistant-fixture")
        def fixture_marker():
            return MARKER

        @app.get("/ios-assistant-fixture/inference")
        def classification_calls():
            return {"calls": len(classified)}

        return app

    dev_accounts.API_PORT = PORT
    with (
        patch.object(dev_accounts, "create_app", create_app),
        patch.object(assistant_agent, "create_models", models),
        patch.object(task_type_inference, "classify", classify),
    ):
        dev_accounts.main()


def disposable_assistant():
    return disposable_fixture(
        __file__, PORT, "Assistant", "/ios-assistant-fixture", lambda data: data == MARKER
    )


if __name__ == "__main__":
    PORT = int(os.environ.get("TIMEBOX_ASSISTANT_PORT", PORT))
    try:
        serve()
    except KeyboardInterrupt:
        pass
