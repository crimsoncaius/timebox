"""Exercise command identity and lease fencing with two synthetic accounts."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace
from uuid import uuid4

import sqlalchemy as sa
from fastapi import HTTPException

from app.core.config import get_settings
from app.db.session import get_engine
from app.models.account import Account
from app.services import assistant_notifications as inbox
from app.services import assistant_storage
from app.services import command_receipts as receipts
from app.services.account_context import current_owner
from app.services.accounts import AccessDenied
from scripts.check_account_cutover import disposable_database
from scripts.dev_accounts import fixture_profiles, prepare_database


def race_group_undo(race):
    """Submit one real two-task change, then reverse it from competing sessions."""
    from app.core.time import utc_now
    from app.models.battle_plan import Task
    from app.services import assistant_day, assistant_reviews, assistant_task_operations
    from app.services.assistant_db import assistant_session
    from app.services.assistant_task_intents import ProposeTaskChangesArgs

    protocol = "activity-online-v1"
    chat = assistant_storage.ensure_current([], surface="ambient")
    key = str(uuid4())
    body = dict(run_id=key, capabilities=["ambient_v1"], message="Create two tasks", screen=dict(page="day"))
    receipts.accept(key, chat, body, protocol)
    job = receipts.claim()
    assert job.run_id == key
    token = receipts.claim_token.set(job.owner)
    try:
        assistant_storage.begin(chat, key, body["message"], "fixture", owner=job.owner, screen=body["screen"])
        assistant_storage.select_owner(chat, key, job.owner, "day", {})
        assistant_reviews.configure(key, "review_later")
        names = ["Undo race one", "Undo race two"]
        args = ProposeTaskChangesArgs.model_validate(
            {"operations": [dict(op="create_task", ref=f"t{i}", title=name) for i, name in enumerate(names)]}
        )
        assistant_task_operations.propose(args, chat, key, utc_now(), job.timezone)
        saved = assistant_day.finish(key, {}, None, protocol, job.cursor)
        assert saved and saved["undo_available"]
        receipts.finish(job, [])
    finally:
        receipts.claim_token.reset(token)
    query = sa.select(Task).where(Task.title.in_(names))
    with assistant_session(get_engine()) as db:
        assert len(list(db.scalars(query.where(Task.deleted_at.is_(None))))) == 2
    outcomes = race(lambda: assistant_reviews.undo_run(key, protocol))
    assert all(row["status"] == "undone" for row in outcomes)
    with assistant_session(get_engine()) as db:
        assert len(list(db.scalars(query.where(Task.deleted_at.is_not(None))))) == 2


def race_delivery(race, job, bob):
    """Only one worker can send. A new login invalidates even an outstanding claim."""
    from unittest.mock import patch

    from app.services import assistant_delivery as delivery
    from app.services import assistant_push

    device = dict(installation=uuid4(), binding=uuid4(), platform="android")

    def change(action, **options):
        return delivery.change(delivery.DeviceChange(**device, action=action, **options))

    with (
        patch.object(delivery, "enabled", return_value=True),
        patch.object(assistant_push, "configured", return_value=True),
    ):
        change("join")
        change("enable", address={"token": "a" * 64})
        change("away")
        receipts.finish(job, [], "Interrupted")
        leases = race(lambda: delivery.claim(lambda _: True))
        (lease,) = [value for batch in leases for value in batch]
        assert lease[2].data["id"] == job.run_id and delivery.current(lease)
        token = current_owner.set(bob)
        try:
            device["binding"] = uuid4()
            change("join")
            change("enable", address={"token": "a" * 64})
            assert not delivery.current(lease)
            assert not inbox.snapshot()["items"]
        finally:
            current_owner.reset(token)
        assert not delivery.current(lease)
        delivery.complete(lease, "accepted")
        assert not receipts.get(job.run_id).delivered_at
        assert not delivery.claim(lambda _: True)


def exercise(admin, runtime):
    profiles = fixture_profiles()
    alice = prepare_database(admin, runtime, profiles)
    with admin.connect() as connection:
        bob = connection.scalar(sa.select(Account.id).where(Account.email == profiles["bob"].email))
    assert alice and bob and alice != bob
    get_settings().database_url = runtime.url.render_as_string(hide_password=False)
    get_engine.cache_clear()
    key, chat = str(uuid4()), str(uuid4())
    body = {"message": "Check my plan", "run_id": key, "capabilities": []}
    current_owner.set(alice)
    assistant_storage.create(chat, [])
    barrier = Barrier(2)

    def race(action):
        def enter():
            current_owner.set(alice)
            barrier.wait(timeout=10)
            return action()

        with ThreadPoolExecutor(max_workers=2) as pool:
            return list(pool.map(lambda _: enter(), range(2)))

    first, second = race(lambda: receipts.accept(key, chat, body, None))
    assert first.accepted_at == second.accepted_at
    assert len(receipts.receipts()) == 1
    one, two = race(inbox.snapshot)
    assert one == two
    (item,) = one["items"]
    assert item["id"] == key and item["section"] == "running" and not item["unread"]
    workers = race(receipts.claim)
    assert sum(bool(job) for job in workers) == 1
    winner = next(job for job in workers if job)
    current_owner.set(bob)
    assert not inbox.snapshot()["items"]
    try:
        inbox.act("stop", [SimpleNamespace(id=key, version=item["version"])], None, None, None)
    except HTTPException as exc:
        assert exc.status_code == 409
    else:
        raise AssertionError("Cross-planner notification action succeeded")
    assert not receipts.receipts() and not receipts.request_stop(key)
    try:
        receipts.get(key)
    except HTTPException as exc:
        assert exc.status_code == 404
    else:
        raise AssertionError("Receipt leaked to another planner")
    assistant_storage.create(chat, [])
    receipts.accept(key, chat, dict(body, message="Bob"), None)
    assert receipts.request_stop(key)
    (stopped,) = inbox.snapshot()["items"]
    assert stopped["title"] == "Bob" and stopped["status"] == "stopped"
    inbox.act("clear", [SimpleNamespace(id=key, version=stopped["version"])], None, None, None)
    assert not inbox.snapshot()["items"] and receipts.receipts(key)["status"] == "stopped"
    current_owner.set(alice)
    assert receipts.receipts(key)["status"] == "running"
    assert inbox.snapshot()["items"][0]["title"] == body["message"]
    race_group_undo(race)
    keys = [str(uuid4()) for _ in range(4)]
    for run, text in zip(
        keys, ["Create Japan Trip", "Add flights to it", "Read today", "Check tomorrow"], strict=True
    ):
        receipts.accept(run, chat, dict(body, run_id=run, message=text), None)
    admitted = race(receipts.claim)
    assert {job.run_id for job in admitted} == {keys[0], keys[2]}
    assert not any(race(receipts.claim))
    assert receipts.get(keys[1]).status == receipts.get(keys[3]).status == "queued"
    race_delivery(race, next(job for job in admitted if job.run_id == keys[2]), bob)
    assert [job.run_id for job in race(receipts.claim) if job] == [keys[3]]
    assert receipts.get(keys[1]).status == "queued"
    with admin.begin() as connection:
        connection.execute(sa.update(Account).where(Account.id == alice).values(status="suspended"))
    try:
        receipts.renew(winner)
    except AccessDenied:
        pass
    else:
        raise AssertionError("A suspended account renewed its lease")
    finally:
        current_owner.set(None)
        with admin.begin() as connection:
            connection.execute(sa.update(Account).where(Account.id == alice).values(status="active"))
    print(
        "Two Postgres sessions accepted one duplicate once and enforced three live leases while skipping blocked work. Grouped Undo, single delivery, account switching, isolation and suspension passed."
    )


if __name__ == "__main__":
    with disposable_database() as engines:
        exercise(*engines)
