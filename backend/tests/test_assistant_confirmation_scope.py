"""Scoped admission for Assistant confirmations and bookkeeping (ADR 0023)."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.activity_admission import admission
from app.db.scoped_admission import conversation_scope, scoped_admission
from app.db.session import get_engine
from app.models.assistant import AssistantTaskProposal
from app.models.battle_plan import Task
from app.services import assistant_storage
from app.services import assistant_task_operations as ops
from tests.test_assistant_task_operations import confirm, draft, patch, task

postgres = pytest.mark.skipif(get_engine().dialect.name != "postgresql", reason="Real PostgreSQL concurrency")


def proposal_row(proposal):
    with Session(get_engine()) as db:
        return db.get(AssistantTaskProposal, proposal["proposal_id"])


def test_only_creation_sets_confirm_without_exclusive_admission():
    tid = task()
    creation = draft([{"op": "create_task", "ref": "p", "title": "New"},
                      {"op": "add_subtask", "ref": "s", "parent": {"ref": "p"}, "title": "Step"}])
    assert ops.row_scoped(proposal_row(creation))
    for operations in ([patch(tid, title="Renamed")], [{"op": "complete_now", "target": {"id": tid}}],
                       [{"op": "add_subtask", "ref": "s", "parent": {"id": tid}, "title": "Step"}]):
        assert not ops.row_scoped(proposal_row(draft(operations)))


def hold(monkeypatch, name, title):
    """Pause the confirmation whose domain step targets ``title`` until released."""
    held, release = Event(), Event()
    original = getattr(ops, name)

    def paused(db, *args, **kwargs):
        body = args[0] if name == "create_task" else args[1]
        if getattr(body, "title", None) == title:
            held.set()
            assert release.wait(15)
        return original(db, *args, **kwargs)

    monkeypatch.setattr(ops, name, paused)
    return held, release


@postgres
def test_scope_locks_exclude_only_the_same_conversation():
    engine = get_engine()
    with scoped_admission(engine, [conversation_scope("a")], timeout=1):
        with ThreadPoolExecutor(1) as pool:
            def enter(scope):
                with scoped_admission(engine, [conversation_scope(scope)], timeout=0.2):
                    return True
            assert pool.submit(enter, "b").result(timeout=5)
            with pytest.raises(TimeoutError):
                pool.submit(enter, "a").result(timeout=5)


@postgres
def test_unrelated_creation_confirmations_and_writers_run_concurrently(monkeypatch):
    first = draft([{"op": "create_task", "ref": "p", "title": "Held"}])
    second = draft([{"op": "create_task", "ref": "p", "title": "Concurrent"}])
    streaming = draft([{"op": "create_task", "ref": "p", "title": "Other"}], completed=False)
    held, release = hold(monkeypatch, "create_task", "Held")
    with ThreadPoolExecutor(3) as pool:
        blocked = pool.submit(confirm, first)
        assert held.wait(10)
        # Mid-commit of the first set: another conversation's confirmation,
        # an ordinary writer and a streaming checkpoint all proceed.
        code, result = pool.submit(confirm, second).result(timeout=10)
        assert code == 200 and result["status"] == "applied"

        def ordinary_writer():
            with admission(get_engine(), timeout=2):
                return True
        assert pool.submit(ordinary_writer).result(timeout=10)
        pool.submit(assistant_storage.capture, streaming["originating_run_id"], "Streaming", {}, None).result(timeout=10)
        assert not blocked.done()
        release.set()
        assert blocked.result(timeout=10)[0] == 200


@postgres
def test_same_conversation_waits_and_never_fences_an_inflight_submission(monkeypatch):
    p = draft([{"op": "create_task", "ref": "p", "title": "Held"}])
    sid = str(uuid4())
    held, release = hold(monkeypatch, "create_task", "Held")
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(confirm, p, sid)
        assert held.wait(10)
        monkeypatch.setattr(ops, "TASK_ADMISSION_SECONDS", 0.2)
        # Before scoping, a status request could only be admitted after commit;
        # now it waits on the conversation and stays inconclusive (HTTP 202).
        with pytest.raises(TimeoutError):
            ops.statuses([{"operation_id": p["operation_id"], "submission_id": sid}])
        monkeypatch.setattr(ops, "TASK_ADMISSION_SECONDS", 5)
        duplicate = pool.submit(confirm, p, sid)
        release.set()
        code, result = first.result(timeout=10)
        assert code == 200 and duplicate.result(timeout=10)[1]["receipt"] == result["receipt"]
    status = ops.statuses([{"operation_id": p["operation_id"], "submission_id": sid}])["operations"][0]
    assert status["submission"]["state"] == "applied"


@postgres
def test_review_sensitive_commit_still_excludes_ordinary_writers(monkeypatch):
    tid = task()
    p = draft([patch(tid, title="Reviewed")])
    held, release = hold(monkeypatch, "patch_task", "Reviewed")
    with ThreadPoolExecutor(2) as pool:
        confirmation = pool.submit(confirm, p)
        assert held.wait(10)

        def ordinary_writer():
            with admission(get_engine(), timeout=0.2):
                return True
        with pytest.raises(TimeoutError):
            pool.submit(ordinary_writer).result(timeout=5)
        release.set()
        assert confirmation.result(timeout=10)[0] == 200


@postgres
def test_escalation_timeout_after_claim_is_a_conclusive_retryable_rollback(monkeypatch):
    tid = task()
    p = draft([patch(tid, title="Reviewed")])
    sid = str(uuid4())
    admitted, release = Event(), Event()

    def ordinary_writer():
        with admission(get_engine()):
            admitted.set()
            assert release.wait(10)

    with ThreadPoolExecutor(1) as pool:
        writer = pool.submit(ordinary_writer)
        assert admitted.wait(5)
        monkeypatch.setattr(ops, "TASK_ADMISSION_SECONDS", 0.1)
        code, result = confirm(p, sid)
        release.set()
        writer.result(timeout=5)
    assert code == 503 and result["submission"]["state"] == "rolled_back"
    with Session(get_engine()) as db:
        assert db.scalar(select(Task.title).where(Task.id == tid)) == "Report"
    status = ops.statuses([{"operation_id": p["operation_id"], "submission_id": sid}])["operations"][0]
    assert status["submission"]["state"] == "rolled_back" and status["status"] == "pending"
    monkeypatch.setattr(ops, "TASK_ADMISSION_SECONDS", 5)
    assert confirm(p)[1]["status"] == "applied"
