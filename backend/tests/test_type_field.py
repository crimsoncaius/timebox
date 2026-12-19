from tests.test_activity_reconciliation import make, send, tracking  # noqa: F401
from app.services import task_type_inference as inference


def preview(client, name):
    response = client.post("/task-types/recommendation", json={"name": name, "automatic": True})
    assert response.is_success, response.text
    return response.json()


def test_preview_is_read_only_and_save_reuses_it(client, monkeypatch):
    monkeypatch.setattr(inference, "classify", lambda *_: ("exercise/running", []))
    assert preview(client, "Trail run")["new_path"] == "exercise/running"
    assert not any(t["name"].startswith("exercise") for t in client.get("/task-types").json())
    assert client.post("/tasks", json={"title": "Trail run", "task_type_id": None}).json()["task_type_id"] is None
    assert not any(t["name"].startswith("exercise") for t in client.get("/task-types").json())
    saved = client.post("/tasks", json={"title": "Trail run"}).json()
    types = {t["name"]: t["id"] for t in client.get("/task-types").json()}
    assert saved["task_type_id"] == types["exercise/running"]
    assert client.patch(f"/tasks/{saved['id']}", json={"title": "Walk"}).json()["task_type_id"] == saved["task_type_id"]


def test_save_before_preview_and_manual_override(client, monkeypatch):
    kind = client.post("/task-types", json={"name": "reading"}).json()["id"]
    other = client.post("/task-types", json={"name": "training"}).json()["id"]
    monkeypatch.setattr(inference, "classify", lambda *_: (_ for _ in ()).throw(AssertionError()))
    assert client.post("/tasks", json={"title": "Reading"}).json()["task_type_id"] == kind
    assert client.post("/tasks", json={"title": "Reading", "task_type_id": other}).json()["task_type_id"] == other
    assert client.post("/tasks", json={"title": "Reading", "task_type_id": None}).json()["task_type_id"] is None


def test_tracking_and_planning_materialize_the_preview_only_on_save(tracking, monkeypatch):
    monkeypatch.setattr(inference, "classify", lambda *_: ("exercise", []))
    preview(tracking, "Morning jog")
    start = make(tracking.get("/activity").json(), "start", 10, name="Morning jog")
    saved = send(tracking, start)
    assert saved["current"]["task_type"]["name"] == "exercise"
    assert send(tracking, start)["current"]["task_type_id"] == saved["current"]["task_type_id"]
    switched = send(tracking, make(saved, "switch", 11, sequence=2, name="Other", task_type_id=None))
    assert switched["current"]["task_type"]["name"] == "unspecified"
    day = tracking.post("/days/2026-09-10/blocks", json={
        "lane": "planned", "name": "Exercise", "start_minute": 720, "end_minute": 750})
    assert day.json()["planned_blocks"][0]["task_type_id"] == saved["current"]["task_type_id"]


def test_manual_path_rolls_back_on_failed_save(client):
    body = {"lane": "planned", "name": "Read", "start_minute": 480, "end_minute": 540}
    assert client.post("/days/2026-09-10/blocks", json=body).is_success
    assert not client.post("/days/2026-09-10/blocks", json={**body, "task_type_path": "books/fiction"}).is_success
    assert not any(t["name"].startswith("books") for t in client.get("/task-types").json())
    task = client.post("/tasks", json={"title": "Read", "task_type_path": "books/fiction"}).json()
    assert task["task_type_id"] == next(t["id"] for t in client.get("/task-types").json() if t["name"] == "books/fiction")


def test_deferred_result_cannot_override_a_later_clear(client, monkeypatch):
    from concurrent.futures import Future
    from types import SimpleNamespace

    jobs = []
    def hold(function, *args):
        jobs.append(lambda: function(*args))
        done = Future()
        done.set_result(None)
        return done

    monkeypatch.setattr(inference, "get_settings", lambda: SimpleNamespace(openai_api_key="stub"))
    monkeypatch.setattr(inference._pool, "submit", hold)
    monkeypatch.setattr(inference, "classify", lambda *_: ("exercise", []))
    first = client.post("/tasks", json={"title": "Run uphill"}).json()
    second = client.post("/tasks", json={"title": "Run indoors"}).json()
    assert first["task_type_id"] is None and second["task_type_id"] is None
    assert client.patch(f"/tasks/{first['id']}", json={"task_type_id": None}).is_success
    assert len(jobs) == 2
    jobs[0]()
    assert not any(t["name"] == "exercise" for t in client.get("/task-types").json())
    jobs[1]()
    kind = next(t["id"] for t in client.get("/task-types").json() if t["name"] == "exercise")
    assert client.patch(f"/tasks/{second['id']}", json={"title": "Renamed"}).json()["task_type_id"] == kind
