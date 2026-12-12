"""Session boundary for Assistant workers, streams and Quick Tracking."""

from sqlalchemy import Connection, Engine
from sqlalchemy.orm import Session

from app.services.account_context import active_planner, current_owner
from app.services.accounts import AccessDenied


def assistant_session(bind: Engine | Connection, *, autoflush=True, expire_on_commit=True) -> Session:
    owner = current_owner.get()
    db = Session(bind) if owner is None else active_planner(bind, owner)
    db.autoflush = autoflush
    db.expire_on_commit = expire_on_commit
    return db


def maintain_assistants() -> None:
    """Run retryable maintenance for one active account, never the legacy database."""
    from app.services.assistant_storage import recover_interrupted
    from app.services.quick_tracking_failures import cleanup

    if current_owner.get() is None:
        raise AccessDenied
    try:
        recover_interrupted()
    finally:
        cleanup()
