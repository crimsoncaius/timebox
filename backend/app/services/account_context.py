from contextvars import ContextVar
from uuid import UUID

from sqlalchemy import Connection, Engine
from sqlalchemy.orm import Session

from app.services.accounts import AccessDenied, planner_session

current_owner: ContextVar[UUID | None] = ContextVar("current_owner", default=None)


def active_planner(connection: Connection | Engine, owner: UUID) -> Session:
    if not isinstance(owner, UUID) or current_owner.get() not in (None, owner):
        raise AccessDenied
    return planner_session(connection, owner)
