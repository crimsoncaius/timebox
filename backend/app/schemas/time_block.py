from __future__ import annotations

import datetime as dt
from datetime import date, datetime
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.time_block import BlockLane
from app.schemas.task_type import TaskTypeRead


class LinkedTaskRead(BaseModel):
    model_config = ConfigDict(from_attributes=True, use_enum_values=True)

    id: int
    title: str
    status: str
    task_type_id: int | None
    archived_at: datetime | None
    deleted_at: datetime | None


class TimeBlockRead(BaseModel):
    model_config = ConfigDict(from_attributes=True, use_enum_values=True)

    id: int
    google_calendar: dict | None = None
    lane: BlockLane
    task_type_id: int
    task_type: TaskTypeRead
    task_id: int | None = None
    task: LinkedTaskRead | None = None
    name: str | None = None
    note: str | None = None
    planned_block_id: int | None = None
    actual_block_id: int | None = None
    actual_block_ids: list[int] = []
    actual_duration_minutes: float = 0
    start_minute: int | None = Field(None, ge=0, le=1440)
    end_minute: int | None = Field(None, ge=0, le=1440)
    start_at: datetime | None = None
    end_at: datetime | None = None
    start_position: float | None = None
    end_position: float | None = None
    duration_minutes: float | None = None
    minutes_in_day: float | None = None
    created_at: datetime
    updated_at: datetime


class PlannedBlockRead(BaseModel):
    model_config = ConfigDict(from_attributes=True, use_enum_values=True)

    id: int
    day_id: int
    task_type_id: int
    task_id: int | None = None
    name: str | None = None
    note: str | None = None
    start_minute: int = Field(..., ge=0, le=1440)
    end_minute: int = Field(..., ge=0, le=1440)
    actual_block_id: int | None = None
    actual_block_ids: list[int] = []
    actual_duration_minutes: float = 0
    created_at: datetime
    updated_at: datetime


class ActualBlockRead(BaseModel):
    model_config = ConfigDict(from_attributes=True, use_enum_values=True)

    id: int
    task_type_id: int
    task_type: TaskTypeRead
    task_id: int | None = None
    task: LinkedTaskRead | None = None
    name: str | None = None
    note: str | None = None
    planned_block_id: int | None = None
    start_at: datetime
    end_at: datetime | None
    created_at: datetime
    updated_at: datetime

    @field_validator("start_at", "end_at")
    @classmethod
    def expose_instants_as_utc(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=dt.UTC)
        return value.astimezone(dt.UTC)


class ActualBlockStart(BaseModel):
    task_type_id: int | None = None
    task_type_path: str | None = None
    task_id: int | None = None
    name: str | None = Field(None, max_length=500)
    note: str | None = None
    planned_block_id: int | None = None
    start_at: AwareDatetime | None = None

    @field_validator("name", mode="before")
    @classmethod
    def normalize_name(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        return value.strip() or None


class ActualBlockCreate(ActualBlockStart):
    start_at: AwareDatetime
    end_at: AwareDatetime

    @model_validator(mode="after")
    def positive_interval(self):
        if self.end_at <= self.start_at:
            raise ValueError("Actual Block end must be after its start")
        return self


class ActualBlockPatch(BaseModel):
    task_type_id: int | None = None
    task_id: int | None = None
    name: str | None = Field(None, max_length=500)
    note: str | None = None
    start_at: AwareDatetime | None = None
    end_at: AwareDatetime | None = None

    @field_validator("name", mode="before")
    @classmethod
    def normalize_name(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        return value.strip() or None


class ActualBlockRelink(BaseModel):
    planned_block_id: int


class RecordActualAsPlannedRead(BaseModel):
    actual_block: ActualBlockRead
    undo_token: str


class RecordPlannedRequest(BaseModel):
    until: AwareDatetime | None = None
    fingerprint: str | None = None


class RecordActualAsPlannedUndo(BaseModel):
    undo_token: str = Field(..., min_length=1)


class ActualBlockDayProjectionRead(BaseModel):
    """One Day's view of an authoritative Actual Block; never a stored split."""

    actual_block: ActualBlockRead
    date: date
    start_minute: int = Field(..., ge=0, le=1440)
    end_minute: int = Field(..., ge=0, le=1440)
    duration_minutes: int = Field(..., ge=0)
    duration_seconds: float = Field(..., ge=0)
    day_length_minutes: int = 1440


class ActualBlockDayRead(BaseModel):
    date: date
    actual_blocks: list[ActualBlockDayProjectionRead]
    actual_minutes: int


class PlannedBlockCreate(BaseModel):
    lane: Literal[BlockLane.planned] = BlockLane.planned
    task_type_id: int | None = None
    task_type_path: str | None = None
    task_id: int | None = None
    name: str | None = Field(None, max_length=500)
    note: str | None = None
    start_minute: int = Field(..., ge=0, le=1440)
    end_minute: int = Field(..., ge=0, le=1440)

    @field_validator("name", mode="before")
    @classmethod
    def normalize_name(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        return value.strip() or None


class TimeBlockPatch(BaseModel):
    date: dt.date | None = None
    task_type_id: int | None = None
    task_id: int | None = None
    name: str | None = Field(None, max_length=500)
    note: str | None = None
    start_minute: int | None = Field(None, ge=0, le=1440)
    end_minute: int | None = Field(None, ge=0, le=1440)
    start_at: AwareDatetime | None = None
    end_at: AwareDatetime | None = None

    @field_validator("name", mode="before")
    @classmethod
    def normalize_name(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        return value.strip() or None

    @model_validator(mode="after")
    def one_timing_form(self):
        if not {"start_at", "end_at"} & self.model_fields_set:
            return self
        if self.start_at is None or self.end_at is None:
            raise ValueError("Send start_at and end_at together")
        if {"date", "start_minute", "end_minute"} & self.model_fields_set:
            raise ValueError("Send either start_at and end_at or date, start_minute and end_minute")
        if self.end_at <= self.start_at:
            raise ValueError("Planned Block end must be after its start")
        if self.end_at - self.start_at > dt.timedelta(hours=24):
            raise ValueError("A Planned Block can last at most 24 hours")
        return self


class ExpectedBlockTimes(BaseModel):
    timezone: str
    start_at: AwareDatetime
    end_at: AwareDatetime


class DayBlockPatch(TimeBlockPatch):
    # Direct Day writes can guard the interval. This is not a field to persist.
    expected_times: ExpectedBlockTimes | None = Field(default=None, exclude=True)
