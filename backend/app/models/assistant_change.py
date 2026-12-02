from sqlalchemy import JSON, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class AssistantChange(Base):
    __tablename__ = "assistant_changes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("assistant_attempts.run_id"), unique=True)
    proposal: Mapped[dict] = mapped_column(JSON)
    command: Mapped[dict] = mapped_column(JSON)
    guard: Mapped[str] = mapped_column(String(64))
    receipt: Mapped[dict | None] = mapped_column(JSON, nullable=True)
