"""Two drafts of one name, and the choice each person was shown."""

import pytest

from app.services import task_type_inference as inference
from tests.test_type_field import preview


@pytest.fixture(autouse=True)
def fresh_previews():
    inference._previews.clear()
    yield
    inference._previews.clear()


def names(client):
    return {t["name"]: t["id"] for t in client.get("/task-types").json()}


@pytest.mark.parametrize("second", ["work", "research"])
def test_a_canceled_draft_cannot_replace_the_type_shown_on_another(client, monkeypatch, second):
    writing = client.post("/task-types", json={"name": "writing"}).json()["id"]
    research = client.post("/task-types", json={"name": "research"}).json()["id"]
    replies = iter([writing, research if second == "research" else second])
    monkeypatch.setattr(inference, "classify", lambda *_: (next(replies), []))
    before = names(client)
    shown = preview(client, "Write abstract")["task_type_id"]
    preview(client, "write  abstract")
    # The form sends the default it displays.
    saved = client.post("/tasks", json={"title": "Write abstract", "task_type_id": shown}).json()
    assert saved["task_type_id"] == writing
    # A client that names no choice receives neither draft's proposal.
    assert client.post("/tasks", json={"title": "Write abstract"}).json()["task_type_id"] is None
    assert names(client) == before


def test_agreeing_previews_still_fill_an_unanswered_save(client, monkeypatch):
    monkeypatch.setattr(inference, "classify", lambda *_: ("exercise", []))
    assert preview(client, "Trail run") == preview(client, "Trail run")
    saved = client.post("/tasks", json={"title": "Trail run"}).json()
    assert saved["task_type_id"] == names(client)["exercise"]


def test_a_displayed_new_path_is_created_once(client, monkeypatch):
    replies = iter(["writing", "work"])
    monkeypatch.setattr(inference, "classify", lambda *_: (next(replies), []))
    path = preview(client, "Write abstract")["new_path"]
    preview(client, "Write abstract")
    saved = client.post("/tasks", json={"title": "Write abstract", "task_type_path": path}).json()
    assert saved["task_type_id"] == names(client)["writing"]
    assert "work" not in names(client)
