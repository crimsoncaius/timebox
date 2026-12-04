"""Shared input types and effects advertised by the Timebox tools."""

from datetime import date, timedelta
from typing import Annotated, Literal

from mcp.types import ToolAnnotations
from pydantic import BaseModel, ConfigDict, Field

Id = Annotated[int, Field(gt=0)]
Minute = Annotated[int, Field(ge=0, le=1440)]
Name = Annotated[str, Field(min_length=1, max_length=200)]
Title = Annotated[str, Field(min_length=1, max_length=500)]
Month = Annotated[str, Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")]
Priority = Literal["low", "medium", "high"]

READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
ADD = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)
CHANGE = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False)


class Fields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    def body(self):
        """Forward explicit nulls, leaving omitted fields under backend control."""
        return self.model_dump(mode="json", exclude_unset=True)


class DayOffset(Fields):
    """A calendar day relative to Today in Timebox's Reporting Time Zone."""

    day_offset: int = Field(strict=True, description="Calendar days from Today: -1 yesterday, 0 today, 1 tomorrow.")

    def resolve(self, today: date) -> date:
        try:
            return today + timedelta(days=self.day_offset)
        except OverflowError:
            raise ValueError("The day offset falls outside the supported calendar.") from None


Day = date | DayOffset
