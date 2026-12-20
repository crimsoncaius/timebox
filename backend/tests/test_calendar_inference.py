"""Synthetic imports only. Provider jobs are drained explicitly after commit."""
import datetime as dt

import pytest

from app.core.config import get_settings
from app.models.activity import ActivityState
from app.models.time_block import TimeBlock
from app.schemas.task_type import TaskTypeCreate
from app.services import google_calendar as calendar
from app.services import task_type_recommendation as recommendations
from app.services.task_type_service import create_task_type
from tests.test_agent_inference import pending_jobs  # noqa: F401
from tests.test_google_calendar import NOW, db, event, sync  # noqa: F401


@pytest.fixture
def social(db):
    return create_task_type(db, TaskTypeCreate(name="social")).id


@pytest.fixture
def calls(monkeypatch, social):
    requests = []
    monkeypatch.setattr(get_settings(), "subq_api_key", "synthetic")

    def recommend(name, candidates, settings, **kwargs):
        requests.append((name, candidates, kwargs))
        return recommendations.Recommendation(reason="recommended", task_type_id=social, confidence=.95)

    monkeypatch.setattr(recommendations, "recommend", recommend)
    return requests


def test_local_matches_and_preferences_survive_resync(db, social, pending_jobs, calls):
    db.add(ActivityState(id=1, type_preferences={
        "catch up": {"id": social, "path": "social"}, "skip me": {"skip": True},
    }))
    db.flush()
    events = [event("Social"), event("Catch up", 11), event("Skip me", 12), event("Busy", 13)]
    sync(db, events)
    db.commit()
    assert not pending_jobs
    rows = {row.data["name"]: row for row in calendar.occurrences(db)}
    for name, row in rows.items():
        block = db.get(TimeBlock, row.block_id)
        assert block.task_type_id == row.task_type_id
        assert (row.task_type_id == social) == (name in {"Social", "Catch up"})
    calendar.apply_command(db, {"kind": "metadata", "id": rows["Social"].id, "task_type_id": None}, NOW)
    sync(db, events)
    db.commit()
    assert db.get(TimeBlock, rows["Social"].block_id).task_type.name == "unspecified"
    assert not pending_jobs


def test_repeated_title_uses_one_post_commit_call_and_respects_local_clear(db, social, pending_jobs, calls):
    events = [event("Lunch", 10), event("Lunch", 12, uid="other")]
    events[1]["id"] = "second"
    sync(db, events)
    assert not pending_jobs
    db.commit()
    assert len(pending_jobs) == 1
    keep, clear = calendar.occurrences(db)
    calendar.apply_command(db, {"kind": "metadata", "id": clear.id, "note": "Private", "task_type_id": None}, NOW)
    db.commit()
    pending_jobs.pop()()
    db.expire_all()
    assert calls == [("Lunch", [(social, "social")], {"trace_input": False})]
    assert keep.task_type_id == db.get(TimeBlock, keep.block_id).task_type_id == social
    assert db.get(TimeBlock, clear.block_id).task_type.name == "unspecified"
    assert clear.note == "Private"
    sync(db, events)
    db.commit()
    assert not pending_jobs


@pytest.mark.parametrize("change", ["rollback", "rename", "start", "exclude", "catalog"])
def test_stale_google_import_never_calls_provider(db, social, calls, pending_jobs, monkeypatch, change):
    sync(db, [event("Lunch")])
    if change == "rollback":
        db.rollback()
        assert not pending_jobs
        return
    db.commit()
    row = calendar.occurrences(db)[0]
    if change == "rename":
        sync(db, [dict(event("Lunch"), summary="Work")])
    elif change == "start":
        monkeypatch.setattr("app.core.time.utc_now", lambda: NOW + dt.timedelta(days=2))
    elif change == "exclude":
        calendar.apply_command(db, {"kind": "exclude", "id": row.id}, NOW)
    else:
        create_task_type(db, TaskTypeCreate(name="work"))
    db.commit()
    pending_jobs.pop()()
    assert not calls


def test_selection_preview_does_not_infer_but_confirmation_does(db, social, calls, pending_jobs):
    calendar.ingest(db, {"shared": [event("Lunch")]}, NOW)
    db.commit()
    command = {"kind": "select", "selected": ["shared"]}
    with db.begin_nested() as preview:
        calendar.apply_command(db, command, NOW)
        preview.rollback()
    db.rollback()
    assert not pending_jobs
    with db.begin_nested():
        calendar.apply_command(db, command, NOW)
    assert not pending_jobs
    db.commit()
    pending_jobs.pop()()
    assert len(calls) == 1
    assert calendar.occurrences(db)[0].task_type_id == social


@pytest.mark.parametrize("outcome", ["edited", "unavailable", "uncertain"])
def test_in_flight_edit_and_abstention_keep_import_neutral(db, social, pending_jobs, monkeypatch, outcome):
    from app.schemas.time_block import TimeBlockPatch
    from app.services import day_service

    monkeypatch.setattr(get_settings(), "subq_api_key", "synthetic")
    sync(db, [event("Dinner")])
    db.commit()
    row, = calendar.occurrences(db)
    block = db.get(TimeBlock, row.block_id)
    ran = []

    def recommend(*args, **kwargs):
        ran.append(True)
        if outcome == "unavailable":
            raise TimeoutError
        if outcome == "uncertain":
            return recommendations.Recommendation(reason="low_confidence")
        day_service.patch_time_block(db, block.day, block.id, TimeBlockPatch(task_type_id=None, note="Keep me"))
        db.commit()
        return recommendations.Recommendation(reason="recommended", task_type_id=social, confidence=.97)

    monkeypatch.setattr(recommendations, "recommend", recommend)
    pending_jobs.pop()()
    db.expire_all()
    assert ran == [True]
    assert block.task_type.name == "unspecified"
    assert row.task_type_id == block.task_type_id
    if outcome == "edited":
        assert block.note == "Keep me"
