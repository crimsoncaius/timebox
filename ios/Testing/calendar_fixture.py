"""Disposable iPhone Calendar test. Only Google's HTTP transport is simulated."""

import json
import sys
from datetime import UTC, datetime, timedelta
from functools import partial
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs
from uuid import uuid4

import httpx
from fixture_host import disposable_fixture, prepare_fixture

PORT = 18436
SCRIPT = "calendar-move-v1"
MARKER = "/ios-calendar-fixture"
REDIRECT = "https://calendar.example.invalid/google-calendar/callback"


class Google:
    """Two conflicting meetings and one import. Reject only the first move."""

    def __init__(self):
        self.day = (datetime.now(UTC) + timedelta(days=2)).date().isoformat()
        self.events = {}
        self.attempts = 0
        for name, hour in (("Review", 3), ("Overlap", 3), ("Standup", 7)):
            self.events[name] = {
                "id": name,
                "summary": name,
                "etag": "original",
                "organizer": {"self": True},
                "start": {"dateTime": f"{self.day}T{hour:02}:00:00Z"},
                "end": {"dateTime": f"{self.day}T{hour + 1:02}:00:00Z"},
            }

    def respond(self, request):
        from app.services.google_calendar_source import MOVE_SCOPE, SCOPES

        if str(request.url) == "https://oauth2.googleapis.com/token":
            assert request.method == "POST"
            fields = parse_qs(request.content.decode())
            if fields["grant_type"] == ["authorization_code"]:
                assert fields["redirect_uri"] == [REDIRECT] and fields["code_verifier"]
                (grant,) = fields["code"]
            else:
                assert fields["grant_type"] == ["refresh_token"]
                (grant,) = fields["refresh_token"]
            assert grant in ("read", "moves")
            scopes = [*SCOPES, MOVE_SCOPE] if grant == "moves" else SCOPES
            return httpx.Response(
                200,
                json={
                    "access_token": grant,
                    "refresh_token": grant,
                    "scope": " ".join(scopes),
                },
            )
        assert request.url.host == "www.googleapis.com"
        assert request.headers["Authorization"] in ("Bearer read", "Bearer moves")
        path = request.url.path
        if request.method == "GET" and path == "/calendar/v3/users/me/calendarList":
            return httpx.Response(
                200,
                json={
                    "items": [
                        {"id": "primary", "primary": True, "accessRole": "owner", "summary": "Fixture"},
                    ]
                },
            )
        events = "/calendar/v3/calendars/primary/events"
        if request.method == "GET" and path == events:
            return httpx.Response(200, json={"items": list(self.events.values())})
        assert path == events + "/Review"
        event = self.events["Review"]
        if request.method == "GET":
            return httpx.Response(200, json=event)
        assert request.method == "PATCH"
        assert request.headers["Authorization"] == "Bearer moves"
        assert request.headers["If-Match"] == event["etag"]
        assert dict(request.url.params) == {"sendUpdates": "all"}
        change = json.loads(request.content)
        assert change.keys() == {"start", "end"}  # Local metadata never leaves Timebox.
        self.attempts += 1
        if self.attempts == 1:
            return httpx.Response(403)
        event.update(change, etag="moved")
        return httpx.Response(200, json=event)


def serve(run: str):
    prepare_fixture(PORT)
    from app.services import google_calendar_source
    from cryptography.fernet import Fernet

    from scripts import dev_accounts

    google = Google()
    original = dev_accounts.create_app

    def create_app(*, review):
        app = original(review=review)
        settings = dev_accounts.get_settings()
        settings.google_client_id = "fixture"
        settings.google_client_secret = "synthetic"
        settings.google_redirect_uri = REDIRECT
        settings.google_token_key = Fernet.generate_key().decode()

        @app.get(MARKER)
        def status():
            return {
                "script": SCRIPT,
                "run": run,
                "day": google.day,
                "attempts": google.attempts,
                "start": google.events["Review"]["start"]["dateTime"],
            }

        return app

    dev_accounts.API_PORT = PORT
    # Preserve the real token exchange, event normalization, and PATCH headers.
    # Only this module receives the in-process transport.
    client = partial(httpx.Client, transport=httpx.MockTransport(google.respond), trust_env=False)
    with (
        client() as token_client,
        patch.object(dev_accounts, "create_app", create_app),
        patch.object(
            google_calendar_source,
            "httpx",
            SimpleNamespace(
                Client=client,
                post=token_client.post,
                HTTPError=httpx.HTTPError,
            ),
        ),
    ):
        dev_accounts.main()


def disposable_calendar():
    run = uuid4().hex
    return disposable_fixture(__file__, PORT, "Calendar", MARKER, lambda data: data.get("run") == run, run)


if __name__ == "__main__":
    try:
        serve(sys.argv[1] if len(sys.argv) > 1 else uuid4().hex)
    except KeyboardInterrupt:
        pass
