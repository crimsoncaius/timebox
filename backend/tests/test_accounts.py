import datetime as dt
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier
from unittest.mock import Mock
from uuid import uuid4
from zoneinfo import ZoneInfoNotFoundError

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import get_engine
from app.models.account import Account, Invitation
from app.services import accounts
from app.services.accounts import AccessDenied, GoogleIdentity, sign_in

NOW = dt.datetime(2026, 12, 12, tzinfo=dt.UTC)
EMAIL = "test+planner@example.org"
ZONE = "Asia/Singapore"


@pytest.fixture
def user(monkeypatch):
    monkeypatch.setattr(accounts, "utc_now", lambda: NOW)
    identifier = str(uuid4())
    return {
        "id": identifier,
        "email": EMAIL,
        "email_confirmed_at": NOW.isoformat(),
        "identities": [
            {
                "id": "google-one",
                "user_id": identifier,
                "provider": "google",
                "identity_data": {"sub": "google-one", "email": EMAIL.upper(), "email_verified": True},
            }
        ],
    }


@pytest.fixture
def identity(user):
    from uuid import UUID

    return replace(GoogleIdentity.from_authenticated_user(user, UUID(user["id"])), authenticated_at=NOW)


def invite(issued_at=NOW):
    with Session(get_engine()) as db, db.begin():
        db.add(Invitation(email=EMAIL, issued_at=issued_at))


@pytest.mark.parametrize(
    "field", ["provider", "user_id", "id", "sub", "email", "email_verified", "linked", "unconfirmed", "token"]
)
def test_provider_mismatch(user, identity, field):
    google = user["identities"][0]
    user["user_metadata"] = google["identity_data"].copy()
    if field == "linked":
        user["identities"].append(google)
    elif field == "unconfirmed":
        del user["email_confirmed_at"]
    elif field in google:
        google[field] = "different"
    elif field != "token":
        google["identity_data"][field] = "true"
    with pytest.raises(AccessDenied):
        GoogleIdentity.from_authenticated_user(user, uuid4() if field == "token" else identity.supabase_id)


@pytest.mark.parametrize("age", [None, dt.timedelta(days=30), dt.timedelta(seconds=-1)])
def test_requires_current_invitation(identity, age):
    if age is not None:
        invite(NOW - age)
    initialize = Mock()
    with Session(get_engine()) as db, pytest.raises(AccessDenied):
        sign_in(db, identity, ZONE, initialize)
    initialize.assert_not_called()


def test_provision_once_and_reject_rebinding(identity):
    invite(NOW - dt.timedelta(days=30, microseconds=-1))
    initialize = Mock()
    with Session(get_engine()) as db:
        owner = sign_in(db, identity, ZONE, initialize)
        assert owner != identity.supabase_id
        assert sign_in(db, identity, "UTC", initialize) == owner
        for other in [
            replace(identity, subject="other"),
            replace(identity, supabase_id=uuid4()),
            GoogleIdentity(uuid4(), "other", EMAIL),
        ]:
            with pytest.raises(AccessDenied):
                sign_in(db, other, ZONE, initialize)
        changed = replace(identity, email="new@example.org")
        assert sign_in(db, changed, "UTC", initialize) == owner
        initialize.assert_called_once_with(db, owner, ZONE)
        assert db.get(Invitation, EMAIL) is None
        assert db.get(Account, owner).email == changed.email


@pytest.mark.parametrize("status", ["suspended", "pending_deletion"])
def test_inactive_account_cannot_redeem_new_invitation(identity, status):
    invite()
    with Session(get_engine()) as db:
        owner = sign_in(db, identity, ZONE, Mock())
        with db.begin():
            db.get(Account, owner).status = status
        invite()
        with pytest.raises(AccessDenied):
            sign_in(db, identity, ZONE, Mock())
        assert db.get(Invitation, EMAIL) is not None


def test_initialization_failure_keeps_invitation(identity):
    invite()
    with Session(get_engine()) as db:
        with pytest.raises(ZoneInfoNotFoundError):
            sign_in(db, identity, "Not/AZone", Mock())
        with pytest.raises(RuntimeError):
            sign_in(db, identity, ZONE, Mock(side_effect=RuntimeError))
        assert db.scalar(select(Account)) is None
        assert db.get(Invitation, EMAIL) is not None


@pytest.mark.parametrize("same_identity", [True, False])
def test_concurrent_redemption(identity, same_identity):
    if get_engine().dialect.name != "postgresql":
        pytest.skip("Row locks require PostgreSQL")
    invite()
    initialize = Mock()
    barrier = Barrier(2, timeout=10)

    def redeem(candidate):
        with Session(get_engine()) as db:
            barrier.wait()
            try:
                return sign_in(db, candidate, ZONE, initialize)
            except AccessDenied:
                return None

    other = identity if same_identity else GoogleIdentity(uuid4(), "two", EMAIL, NOW)
    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(redeem, [identity, other]))
    initialize.assert_called_once()
    with Session(get_engine()) as db:
        owner = db.scalars(select(Account)).one().id
        assert results.count(owner) == (2 if same_identity else 1)
        assert results.count(None) == (0 if same_identity else 1)
        assert db.get(Invitation, EMAIL) is None
