import re

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.multi_user import google_identity
from app.services.accounts import GoogleIdentity
from scripts import dev_accounts


@pytest.fixture
def dev_client():
    app = FastAPI()

    @app.get("/identity")
    def identity(account: GoogleIdentity = Depends(google_identity)):
        return account

    dev_accounts.install_dev_auth(app, dev_accounts.fixture_profiles())
    with TestClient(app) as client:
        yield client


def issue(client, profile):
    response = client.post("/auth/v1/token?grant_type=dev", json={"profile": profile})
    assert response.status_code == 200
    pair = response.json()
    assert pair["token_type"] == "bearer"
    assert isinstance(pair["expires_in"], int) and pair["expires_in"] > 0
    assert all(re.fullmatch(r"[A-Za-z0-9_-]+", pair[key]) for key in ("access_token", "refresh_token"))
    return pair


def refresh(client, token):
    return client.post("/auth/v1/token?grant_type=refresh_token", json={"refresh_token": token})


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def test_fixed_profiles_keep_separate_identities_for_one_run(dev_client):
    identities = {}
    for profile in ("alice", "bob", "new", "alice"):
        pair = issue(dev_client, profile)
        response = dev_client.get("/identity", headers=bearer(pair["access_token"]))
        assert response.status_code == 200
        account = response.json()
        assert account["email"] == f"{profile}@example.invalid"
        assert account.pop("authenticated_at")
        assert account == identities.setdefault(profile, account)
    assert len({account["supabase_id"] for account in identities.values()}) == 3


@pytest.mark.parametrize(
    "payload",
    [
        {"profile": "unknown"},
        {"profile": "00000000-0000-0000-0000-000000000001"},
        {"profile": "alice", "supabase_id": "00000000-0000-0000-0000-000000000001"},
        {"profile": ["alice"]},
    ],
)
def test_rejects_unrecognized_profile_requests(dev_client, payload):
    response = dev_client.post("/auth/v1/token?grant_type=dev", json=payload)
    assert response.status_code == 400
    assert response.json() == {"error_code": "unknown_profile"}


def test_regular_requests_require_an_active_access_token(dev_client, monkeypatch):
    now = 100.0
    monkeypatch.setattr(dev_accounts, "monotonic", lambda: now)
    pair = issue(dev_client, "alice")
    for headers in ({}, {"Authorization": "Basic fixture"}, bearer("unknown"), bearer(pair["refresh_token"])):
        response = dev_client.get("/identity", headers=headers)
        assert response.status_code == 401
        assert response.headers["WWW-Authenticate"] == "Bearer"

    headers = bearer(pair["access_token"])
    assert dev_client.get("/identity", headers=headers).status_code == 200
    now += pair["expires_in"]
    assert dev_client.get("/identity", headers=headers).status_code == 401
    assert refresh(dev_client, pair["refresh_token"]).status_code == 200


def test_refresh_rotates_both_tokens_and_rejects_replay(dev_client):
    previous = issue(dev_client, "bob")
    identity = dev_client.get("/identity", headers=bearer(previous["access_token"])).json()
    response = refresh(dev_client, previous["refresh_token"])
    assert response.status_code == 200
    current = response.json()
    assert current["access_token"] != previous["access_token"]
    assert current["refresh_token"] != previous["refresh_token"]
    assert dev_client.get("/identity", headers=bearer(current["access_token"])).json() == identity
    assert dev_client.get("/identity", headers=bearer(previous["access_token"])).status_code == 401
    for invalid_token in ("unknown", previous["refresh_token"], current["access_token"], None):
        invalid = refresh(dev_client, invalid_token)
        assert invalid.status_code == 400
        assert invalid.json() == {"error_code": "refresh_token_not_found"}


def test_local_logout_revokes_the_requested_pair(dev_client):
    first = issue(dev_client, "alice")
    second = issue(dev_client, "alice")
    logout = "/auth/v1/logout?scope=local"
    assert dev_client.post(logout).status_code == 401
    assert dev_client.post(logout, headers=bearer(first["refresh_token"])).status_code == 401
    assert dev_client.post(logout, headers=bearer(first["access_token"])).status_code == 204
    assert dev_client.get("/identity", headers=bearer(first["access_token"])).status_code == 401
    invalid = refresh(dev_client, first["refresh_token"])
    assert invalid.status_code == 400
    assert invalid.json() == {"error_code": "refresh_token_not_found"}
    assert dev_client.get("/identity", headers=bearer(second["access_token"])).status_code == 200
    assert refresh(dev_client, second["refresh_token"]).status_code == 200
