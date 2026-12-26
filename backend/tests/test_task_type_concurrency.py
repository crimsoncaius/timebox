"""Branch changes must include a child created by an earlier writer."""
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db.activity_admission import admission
from app.db.session import get_engine
from app.schemas.task_type import TaskTypeCreate
from app.services.task_type_service import create_task_type
from tests.test_task_type_merge import category
from tests.test_task_types_api import deletion_preview


@pytest.mark.parametrize("rename", [True, False], ids=["rename", "delete"])
def test_pending_first_child_survives_parent_change(client, rename):
    engine = get_engine()
    if engine.dialect.name != "postgresql":
        pytest.skip("Requires concurrent transactions")
    parent = category(client, "office")
    path = f"/task-types/{parent}"
    token = deletion_preview(client, parent)["preview_token"]
    with ThreadPoolExecutor(1) as pool:
        with admission(engine) as writer, Session(writer) as db:
            create_task_type(db, TaskTypeCreate(name="office/reading"), commit=False)
            if rename:
                change = pool.submit(client.patch, path, json={"name": "focus"})
            else:
                change = pool.submit(client.delete, path, params={"preview_token": token})
            deadline = time.monotonic() + 5
            while not change.done() and not db.scalar(text("""
                SELECT EXISTS (SELECT 1 FROM pg_locks
                               WHERE NOT granted AND pg_backend_pid() = ANY(pg_blocking_pids(pid)))
            """)):
                assert time.monotonic() < deadline
                time.sleep(0.01)
            db.commit()
        result = change.result(timeout=10)
    names = {row["name"] for row in client.get("/task-types").json()}
    if rename:
        assert result.status_code == 200
        assert names == {"focus", "focus/reading"}
    else:
        assert result.status_code in (409, 412)
        assert names == {"office", "office/reading"}
