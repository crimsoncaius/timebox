"""Offline regressions for the evaluation-only continuous thread."""

from unittest.mock import patch

import pytest
from sqlalchemy import select

from app.models.assistant_domain import AssistantDomainProposal
from app.services.assistant_sessions import conversations
from scripts.assistant_challenge import prepare
from scripts.assistant_prototype import NOW, SATURDAY, Thread, isolated_client, snapshot


@pytest.fixture
def prototype(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "fixture")
    with isolated_client(NOW.isoformat()) as (client, engine):
        client.headers["X-Timebox-Protocol"] = "activity-online-v1"
        yield Thread(client, None, "terra"), engine


def test_concurrent_confirmation_retires_replacement(prototype):
    thread, engine = prototype
    screen, key = prepare(thread, engine, "cancel")

    def confirm_during_decision(*args):
        thread.client.post(f"/assistant/domain-proposals/{key}/confirm").raise_for_status()
        return dict(choice=f"replace:tick_5_{SATURDAY}", seconds=0)

    with patch("scripts.assistant_prototype.decide", side_effect=confirm_during_decision):
        result = thread.respond("Change that preview to Walk.", screen)
    assert not result["proposals"] and not thread.previews
    with engine.connect() as db:
        assert sorted(db.scalars(select(AssistantDomainProposal.status))) == ["applied", "dismissed"]
    assert [receipt["id"] for receipt in thread.receipts] == [key]
    assert snapshot(thread.client, engine)["cells"][f"5/{SATURDAY}"] == "open"


def test_reopen_and_retry_undo_preserves_manual_tick(prototype):
    thread, engine = prototype
    screen, _ = prepare(thread, engine, "undo-manual")
    with patch("scripts.assistant_prototype.summarize", return_value=[dict(summary="Earlier activity")]):
        for index in range(6):
            thread.remember(str(index))
    conversations.items.clear()
    engine.dispose()
    restored = Thread(thread.client, None, "terra")
    assert restored.key == thread.key and restored.summary == "Earlier activity"
    assert restored.history == thread.history and restored.receipts == thread.receipts
    proposal = restored.respond("Undo my last tick.", screen)["proposals"][0]
    assert restored.approve(proposal)["status"] == "applied"
    assert restored.approve(proposal)["status"] == "applied"
    assert len(restored.receipts) == 2
    cells = snapshot(thread.client, engine)["cells"]
    assert cells[f"1/{SATURDAY}"] == "open" and cells[f"5/{SATURDAY}"] == "met"
