from __future__ import annotations

import datetime as dt

from sqlalchemy import JSON, BigInteger, Boolean, DateTime, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class PushBinding(Base):
    __tablename__ = "push_bindings"
    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    stamp: Mapped[str] = mapped_column(String(64))


class AssistantDevice(Base):
    __tablename__ = "assistant_devices"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    binding: Mapped[str] = mapped_column(String(36))
    platform: Mapped[str] = mapped_column(String(10))
    address: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    registered_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    seen_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    active_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    overrides: Mapped[dict | None] = mapped_column(JSON)
    copies: Mapped[dict] = mapped_column(JSON, default=dict)


class AssistantNotification(Base):
    """Attention metadata only. The current attempt remains the authority for effects."""

    __tablename__ = "assistant_notifications"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    run_id: Mapped[str | None] = mapped_column(String(36), unique=True)
    event: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    delivery: Mapped[dict | None] = mapped_column(JSON)
    delivered_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    previous_run_id: Mapped[str | None] = mapped_column(String(36))
    version: Mapped[int] = mapped_column(BigInteger, default=0)
    state: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    read_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    dismissed_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))


class AssistantCommand(Base):
    """Submission identity survives loss of the stream, client and worker."""

    __tablename__ = "assistant_commands"
    __table_args__ = (Index("ix_assistant_commands_queue", "status", "accepted_at"),)

    run_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    conversation_id: Mapped[str | None] = mapped_column(String(36))
    request: Mapped[dict] = mapped_column(JSON)
    accepted_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    timezone: Mapped[str] = mapped_column(Text)
    cursor: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(16), default="queued")
    owner: Mapped[str | None] = mapped_column(String(96))
    lease_expires_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    stop_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    delivery: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    delivered_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)
    events: Mapped[list | None] = mapped_column(JSON(none_as_null=True))


class AssistantPreferences(Base):
    __tablename__ = "assistant_preferences"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    mode: Mapped[str] = mapped_column(String(16))
    notifications: Mapped[dict | None] = mapped_column(JSON)
    preview: Mapped[str] = mapped_column(String(10), default="summary", server_default="summary")
    categories: Mapped[list] = mapped_column(JSON)
    paused_until: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(BigInteger)


class AssistantConversation(Base):
    __tablename__ = "assistant_conversations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    surface: Mapped[str] = mapped_column(String(12), nullable=False, server_default="internal")
    capabilities: Mapped[list] = mapped_column(JSON, nullable=False)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    resumed_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    ask_before: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    archived_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    deleted_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    context_summary: Mapped[str | None] = mapped_column(Text)
    summarized_through: Mapped[int | None] = mapped_column(Integer)


class AssistantAttempt(Base):
    __tablename__ = "assistant_attempts"
    __table_args__ = (Index("ix_assistant_attempts_conversation_id_id", "conversation_id", "id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(36), unique=True)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("assistant_conversations.id"), nullable=False)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    answer: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="running")
    acknowledged: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    model: Mapped[str] = mapped_column(Text, nullable=False)
    snapshots: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    # Historical single-card records are dictionaries; multi-card records keep ordered lists.
    displayed_plan: Mapped[dict | list | None] = mapped_column(JSON, nullable=True)
    tracking_proposal: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    tracking_mode: Mapped[str] = mapped_column(String(16), nullable=False, default="confirm", server_default="confirm")
    tracking_result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text)
    context_inputs: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Run lease (ADR 0023): the worker generating a running attempt, until when
    # it is presumed alive, and a stop request any worker may record.
    owner: Mapped[str | None] = mapped_column(String(96))
    lease_expires_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    stop_requested_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class AssistantAmbientTurn(Base):
    __tablename__ = "assistant_ambient_turns"

    run_id: Mapped[str] = mapped_column(ForeignKey("assistant_attempts.run_id"), primary_key=True)
    origin_id: Mapped[str] = mapped_column(ForeignKey("assistant_conversations.id"), index=True)
    quick_request_id: Mapped[str | None] = mapped_column(ForeignKey("assistant_attempts.run_id"), unique=True)
    screen: Mapped[dict] = mapped_column(JSON)
    day_undo: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    destination: Mapped[str | None] = mapped_column(String(16))


class AssistantQuery(Base):
    __tablename__ = "assistant_queries"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("assistant_conversations.id"), nullable=False, index=True)
    evidence: Mapped[dict] = mapped_column(JSON, nullable=False)


class AssistantTrackingReview(Base):
    __tablename__ = "assistant_tracking_reviews"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("assistant_attempts.run_id"), nullable=False, unique=True)
    operation_id: Mapped[str] = mapped_column(String(36), nullable=False, unique=True)
    receipt: Mapped[dict] = mapped_column(JSON, nullable=False)
    reviewed_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    reviewed_revision: Mapped[str | None] = mapped_column(String(64))


class AssistantQueryCursor(Base):
    __tablename__ = "assistant_query_cursors"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    query_id: Mapped[str] = mapped_column(ForeignKey("assistant_queries.id"), nullable=False)
    offset: Mapped[int] = mapped_column(Integer, nullable=False)


class QuickTrackingFailure(Base):
    __tablename__ = "quick_tracking_failures"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    device_id: Mapped[str] = mapped_column(String(36), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    data: Mapped[dict] = mapped_column(JSON, nullable=False)
    dismissed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)


class QuickTrackingDiagnostic(Base):
    __tablename__ = "quick_tracking_diagnostics"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    attempt_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    data: Mapped[dict] = mapped_column(JSON, nullable=False)
    expires_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)


class AssistantTaskProposal(Base):
    __tablename__ = "assistant_task_proposals"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    operation_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("assistant_conversations.id"), index=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("assistant_attempts.run_id"), index=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="draft")
    review: Mapped[dict] = mapped_column(JSON, nullable=False)
    guards: Mapped[dict] = mapped_column(JSON, nullable=False)
    source_completed_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    receipt: Mapped[dict | None] = mapped_column(JSON)
    undo_operation_id: Mapped[str | None] = mapped_column(String(36), unique=True)
    undo_token: Mapped[str | None] = mapped_column(Text)
    undo_receipt: Mapped[dict | None] = mapped_column(JSON)
    events: Mapped[list] = mapped_column(JSON, nullable=False, default=list)


class AssistantTaskSubmission(Base):
    __tablename__ = "assistant_task_submissions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    proposal_id: Mapped[str] = mapped_column(ForeignKey("assistant_task_proposals.id"), index=True)
    operation_id: Mapped[str] = mapped_column(String(36), nullable=False)
    state: Mapped[str] = mapped_column(String(24), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(80))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
