from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from app.schemas.task_type import TaskTypeRead
from app.schemas.time_block import ActualBlockRead


class Calibration(BaseModel):
    model_config = ConfigDict(extra="forbid")
    server_at: AwareDatetime
    offset_ms: float = Field(allow_inf_nan=False)


class EffectiveTime(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Later reconciliation adds explicit ranges without conflating them with action_at.
    mode: Literal["server_now", "instant", "range"]
    at: AwareDatetime | None = None
    end: AwareDatetime | None = None


class CheckInEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["candidate", "observe", "confirm", "delivery", "notification_dismiss"]
    generation: str | None = None
    rearm: int = Field(default=0, ge=0)
    question_id: str | None = None
    enabled: bool | None = None
    threshold_minutes: int | None = Field(default=None, ge=15, le=480)
    capability: Literal["supported", "unsupported", "approximate"] = "unsupported"
    permission: Literal["granted", "denied", "prompt", "unavailable"] = "unavailable"
    observed: Literal["active", "idle", "locked", "unknown"] = "unknown"
    coverage_start: AwareDatetime | None = None
    coverage_end: AwareDatetime | None = None


class RecordingRevision(BaseModel):
    """The other edge, links and revision of the Block named by target_source and target_start_at."""

    model_config = ConfigDict(extra="forbid")
    end_at: AwareDatetime
    updated_at: datetime  # ActualBlockRead can return a naive UTC timestamp on SQLite.
    reporting_timezone: str = Field(min_length=1, max_length=100)
    task_id: int | None
    planned_block_id: int | None


class ActivityCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_id: UUID
    device_id: str = Field(min_length=1, max_length=100, pattern=r"^[\x20-\x7E]+$")
    sequence: int = Field(gt=0, le=2147483647)
    action_at: AwareDatetime
    calibration: Calibration
    base_cursor: int = Field(ge=0)
    effective: EffectiveTime
    target_id: int | None = None
    predecessor_id: UUID | None = None
    clear_fields: list[Literal["name", "note"]] = []
    target_source: str | None = None
    target_start_at: AwareDatetime | None = None
    expected_recording: RecordingRevision | None = Field(default=None, exclude_if=lambda v: v is None)
    kind: Literal["start", "switch", "stop", "add", "edit", "delete", "check_in", "undo_switch", "move_boundary"]
    undo_operation_id: UUID | None = None
    quick_tracking_id: UUID | None = None
    # Live Quick clients can distinguish submission from the durable local save.
    quick_journaled_at: AwareDatetime | None = Field(default=None, exclude_if=lambda v: v is None)
    assistant_proposal_id: str | None = Field(default=None, min_length=1, max_length=100)
    check_in: CheckInEvent | None = None
    selection_snapshot: bool = False
    # A Notes save must fail closed on servers that only understand range edits.
    current_note_only: bool = False
    # Only for an unsent Stop separated from a permanently rejected history change.
    stop_if_unchanged: bool = False
    task_type_id: int | None = None
    task_type_path: str | None = None
    name: str | None = Field(default=None, max_length=500)
    note: str | None = None
    task_id: int | None = None
    planned_block_id: int | None = None


class ActivityAcknowledgement(BaseModel):
    operation_id: str
    outcome: str
    effective_at: AwareDatetime | None


class ActivitySnapshot(BaseModel):
    protocol: Literal["activity-online-v1"] = "activity-online-v1"
    offline_ready: bool = True
    switch_history_ready: bool = True
    # Start accepts an earlier instant with switch-style replacement and Undo.
    start_history_ready: bool = True
    cursor: int
    server_at: AwareDatetime
    reporting_timezone_initialized: bool = False
    reporting_timezone: str
    full_snapshot: bool = True
    current: ActualBlockRead | None
    records: list[ActualBlockRead]
    task_types: list[TaskTypeRead] = []
    plans: list[dict] = []
    tombstones: list[int] = []
    provenance: dict[int, str] = {}
    operation_outcomes: dict[str, dict[str, str]] = {}
    coverage: list[dict] = []
    acknowledgement: ActivityAcknowledgement | None = None
    check_in: dict = {}
    plan_now_revision: str | None = None
    plan_now_undo: str | None = None


class PlanNowRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_id: UUID
    revision: str = Field(min_length=1, max_length=64)
    current_id: int | None = None
    effective_at: AwareDatetime
    minutes: int = Field(ge=1, le=90)
    task_type_id: int | None = None
    task_type_path: str | None = None
    task_id: int | None = None
    name: str | None = Field(default=None, max_length=500)
    replace_plan_ids: list[int] = Field(default_factory=list, max_length=1000)


class ReportingTimezone(BaseModel):
    timezone: str = Field(min_length=1, max_length=100)
