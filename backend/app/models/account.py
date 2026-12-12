from __future__ import annotations

import datetime as dt
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, DateTime, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class Account(Base):
    __tablename__ = "accounts"
    __table_args__ = (
        CheckConstraint("status IN ('active', 'suspended', 'pending_deletion')", name="ck_account_status"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    supabase_id: Mapped[UUID] = mapped_column(unique=True)
    google_subject: Mapped[str] = mapped_column(Text, unique=True)
    email: Mapped[str] = mapped_column(Text, unique=True)
    status: Mapped[str] = mapped_column(Text, default="active")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))


class Invitation(Base):
    __tablename__ = "account_invitations"

    email: Mapped[str] = mapped_column(Text, primary_key=True)
    issued_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
