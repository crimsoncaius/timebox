import base64
import datetime as dt
import json
import secrets

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from standardwebhooks.webhooks import Webhook

from app.api.routes.signup_hook import include_signup_hook
from app.core.time import utc_now
from app.db.session import get_engine
from app.models.account import Invitation

PATH = "/auth/before-user-created"
EMAIL = "invited@example.invalid"


@pytest.mark.parametrize("secret", ["", "v1,whsec_!!!", "v1,whsec_YWJj"])
def test_invalid_hook_configuration(secret):
    with pytest.raises(RuntimeError, match="SUPABASE_SIGNUP_HOOK_SECRET"):
        include_signup_hook(FastAPI(), secret)


def test_only_signed_google_events_with_a_live_invitation_pass():
    key = secrets.token_bytes(32)
    app = FastAPI()
    include_signup_hook(app, "v1,whsec_" + base64.b64encode(key).decode())
    client = TestClient(app)
    event = {
        "metadata": {"name": "before-user-created"},
        "user": {
            "email": EMAIL.upper(),
            "app_metadata": {"provider": "google"},
            "user_metadata": {"provider": "google"},
            "is_anonymous": False,
        },
    }

    def send(age=0, suffix=b""):
        timestamp = utc_now() - dt.timedelta(seconds=age)
        data = json.dumps(event).encode()
        headers = {
            "webhook-id": "fixture",
            "webhook-timestamp": str(int(timestamp.timestamp())),
            "webhook-signature": Webhook(key).sign("fixture", timestamp, data),
        }
        return client.post(PATH, content=data + suffix, headers=headers)

    assert send().status_code == 403
    with Session(get_engine()) as db:
        invitation = Invitation(email=EMAIL, issued_at=utc_now() - dt.timedelta(days=30))
        db.add(invitation)
        db.commit()
        assert send().status_code == 403
        invitation.issued_at = utc_now()
        db.commit()
        assert client.post(PATH, json=event).status_code == 401
        assert send(age=360).status_code == 401
        assert send(suffix=b" ").status_code == 401
        assert send().json() == {}
        assert send().json() == {}
        event["user"]["app_metadata"]["provider"] = "email"
        assert send().status_code == 403
        event["user"]["app_metadata"]["provider"] = "google"
        db.delete(invitation)
        db.commit()
        assert send().status_code == 403
