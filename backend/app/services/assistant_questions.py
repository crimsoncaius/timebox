"""A question ends a response. A reply starts a fresh, independently validated run."""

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
