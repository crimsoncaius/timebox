"""A question ends a response. A reply starts a fresh, independently validated run."""

from datetime import date as LocalDate
from typing import Annotated, Literal

from langchain_core.tools import tool
from pydantic import BaseModel, Field, StringConstraints, model_validator

Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]


class Question(BaseModel, extra="forbid"):
    prompt: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    kind: Literal["single", "multiple", "rank", "text", "date", "time", "duration"]
    options: list[Label] = Field(default_factory=list, max_length=8)
    recommended: Label | None = None

    @model_validator(mode="after")
    def validate_choices(self):
        if self.kind in ("single", "multiple", "rank") and len(self.options) < 2:
            raise ValueError("Give at least two choices")
        if any(option in ("Cancel request", "Skip this question") for option in self.options):
            raise ValueError("Skip and cancel are provided by the client")
        if len(set(o.casefold() for o in self.options)) != len(self.options):
            raise ValueError("Give distinct choices")
        if self.recommended and self.recommended not in self.options:
            raise ValueError("Recommend one of the choices")
        return self


class DraftRange(BaseModel, extra="forbid"):
    name: Label
    date: LocalDate
    start_minute: int = Field(strict=True, ge=0, lt=1440)
    end_minute: int = Field(strict=True, ge=1, le=1440)

    @model_validator(mode="after")
    def ordered(self):
        if self.end_minute <= self.start_minute:
            raise ValueError("A draft must end after it starts on the same day")
        return self


class DayQuestion(Question):
    kind: Literal["single", "multiple", "rank", "text", "date", "time", "duration", "time_range"]
    draft: DraftRange | None = None

    @model_validator(mode="after")
    def validate_draft(self):
        if (self.kind == "time_range") != (self.draft is not None) or (self.draft and self.options):
            raise ValueError("Only time_range takes a draft and it replaces options")
        return self


RANGE_PROMPT = """
For a new Planned Block with a known activity and date, use ask_user kind time_range when the
start or end is missing, or the user wants an editable draft. This replaces duration or time
questions for scheduling. Read the destination plan first. Supply draft with name, ISO date,
start_minute and end_minute (local minutes from midnight, ending by 1440). Preserve stated times.
Suggest a free interval for missing details, defaulting to an hour when possible. For today prefer
future times. Use a short prompt and no options. This is a preview only. Keep ordinary single-choice
options for conflicts. When the user submits exact times, recheck and schedule the selected range.
Never use time_range for recorded activity, recurring plans or edits to existing blocks.
"""


@tool(args_schema=Question)
def ask_user(**kwargs):
    """Ask one focused question and wait. Supply concise options, optionally recommending one by exact label."""
    return kwargs


PROMPT = """
Whenever you need clarification, you MUST call ask_user alone. Never substitute a plain-text
question or promise to ask later. If asked to ask a question now, call it on this turn.
Before proposing a change, ask when the answer materially changes the result. For a recurring
edit with unclear scope, offer a single choice between one occurrence and the whole series.
When scope or target is already clear from the request or selection, proceed without asking.
Read available data first. Resolve ambiguity about targets, missing times, intent, scope, conflicts
and classification. Use reasonable low-risk defaults. Ask one short question at a time.
Use single for yes/no, multiple for a subset, rank for priorities, duration for minutes.
Offer distinct, self-contained labels grounded in real choices. Never request authorization with
this tool. An answer supplies information only. Verify current records before proposing a change.
If the user skips, use a safe default or explain what remains unresolved. Respect topic changes.
"""
