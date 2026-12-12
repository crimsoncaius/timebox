import datetime as dt

from sqlalchemy import JSON, DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class ChangeHistory(Base):
    __tablename__ = "change_history"

    id: Mapped[int] = mapped_column(primary_key=True)
    occurred_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    source: Mapped[str] = mapped_column(String(20))
    summary: Mapped[str] = mapped_column(Text)
    details: Mapped[list[str]] = mapped_column(JSON)
    review_id: Mapped[int | None] = mapped_column(ForeignKey("assistant_tracking_reviews.id"), unique=True)
    failure_id: Mapped[str | None] = mapped_column(ForeignKey("quick_tracking_failures.id"), unique=True)
    acknowledged_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))


class ChangeHistoryTask(Base):
    __tablename__ = "change_history_tasks"

    task_id: Mapped[int] = mapped_column(primary_key=True)
    history_id: Mapped[int] = mapped_column(ForeignKey("change_history.id"), primary_key=True)
