"""Shared input types and effects advertised by the Timebox tools."""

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
