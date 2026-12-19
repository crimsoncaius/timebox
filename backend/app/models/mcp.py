from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import JSON, DateTime, ForeignKey, false
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class MCPClient(Base):
    __tablename__ = "mcp_clients"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    name: Mapped[str]
    redirects: Mapped[list[str]] = mapped_column(JSON)


class MCPRequest(Base):
    __tablename__ = "mcp_requests"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    account_id: Mapped[UUID | None] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    client_id: Mapped[UUID] = mapped_column(ForeignKey("mcp_clients.id"))
    redirect_uri: Mapped[str]
    challenge: Mapped[str]
    resource: Mapped[str]
    state: Mapped[str | None]
    write_requested: Mapped[bool]
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class MCPGrant(Base):
    __tablename__ = "mcp_grants"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    account_id: Mapped[UUID] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    client_id: Mapped[UUID] = mapped_column(ForeignKey("mcp_clients.id"))
    redirect_uri: Mapped[str]
    challenge: Mapped[str]
    resource: Mapped[str]
    can_write: Mapped[bool]
    write_paused: Mapped[bool] = mapped_column(server_default=false())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    access_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    code_hash: Mapped[str | None] = mapped_column(unique=True)
    access_hash: Mapped[str | None] = mapped_column(unique=True)
    planner_hash: Mapped[str | None] = mapped_column(unique=True)
    refresh_hash: Mapped[str | None] = mapped_column(unique=True)

    @property
    def scope(self) -> str:
        return "timebox timebox.write" if self.can_write else "timebox"
