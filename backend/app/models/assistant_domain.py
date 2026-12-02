"""Server-confirmed and device-applied Assistant proposals outside Tasks (ADR 0028)."""
from __future__ import annotations

import datetime as dt

from sqlalchemy import JSON, DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class AssistantDomainProposal(Base):
    __tablename__ = "assistant_domain_proposals"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("assistant_conversations.id"), index=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("assistant_attempts.run_id"), index=True)
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    applier: Mapped[str] = mapped_column(String(8), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    review: Mapped[dict] = mapped_column(JSON, nullable=False)
    guards: Mapped[dict] = mapped_column(JSON, nullable=False)
    receipt: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    decided_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
