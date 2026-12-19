"""Model-facing tools for saved calendar data and confirmed planning changes."""
import asyncio
import json

from langchain_core.tools import tool

from app.core.config import get_settings
from app.db.session import get_engine
from app.services import assistant_calendar, assistant_changes, task_type_recommendation, task_type_service
from app.services.assistant_db import assistant_session
from app.services.assistant_limits import TASK_READ_TIMEOUT
from app.services.assistant_plan_changes import CreatePlannedBlock
from app.services.assistant_presentation import snapshot
from app.services.assistant_specialists import DayActions, DayPlanning, PlanSequence

PROMPT = """
Use read_google_calendar for current Google Calendar sync status, Calendar Import Conflicts and Excluded Calendar Occurrences.
It reads saved state without syncing. Read each relevant date or page, and do not present these snapshots as cards.
Use the google_calendar field on read_activity to distinguish Google-linked Planned Blocks. Google owns their Block Name and interval.
"""

PROPOSAL_PROMPT = """
Use propose_planning_change for an explicit Planned Block, Google Calendar, Project or Task Type mutation. Advisory requests need only reads.
Resolve saved IDs with read_activity, read_google_calendar, read_tasks or read_task_choices. Ask if identities or destructive choices are ambiguous.
Call the proposal tool for a supported, unambiguous request. Propose one change alone after reads, then use only the final answer.
Use commit_plan to schedule one to 20 saved, incomplete, unblocked Tasks across one or more dates in the same proposal.
For named tasks, first use read_tasks to resolve their IDs and check that they are incomplete and unblocked.
To inspect occupied time, read_activity accepts lane="planned", group_by="blocks" and one date, such as when="tomorrow".
Provide every requested placement with a date, start and end. The proposal validates all placements together.
Scheduling does not require changing status. For other requests to combine independent planning changes,
explain the one-change limit instead of proposing only part.
Planned Block date intents use kind absolute/day_offset/weekday. Times are wall-clock minutes from midnight; 1440 is end of day.
Use move_planned_block to preserve duration. edit_planned_block can resize, rename, link/unlink, change the Task Type or set a Supporting Note.
Use append_note when asked to add to the note and note when asked to replace or clear it. Preserve new note wording verbatim.
Omit fields the user did not mention. Only read existing notes on explicit request.
For make_room, use the fresh calendar read; get a decision for each blocking Planned Block or competing occurrence before proposing.
Use move_planned_block for a requested Google-linked move. The proposal checks eligibility and requires online confirmation to update the source event in Google Calendar. If event moves require consent, direct the user to Google Calendar in Timebox Settings. Leaving out a future Google-linked block excludes that occurrence at its current interval.
Projects are flat. Reparent a Task Type by renaming to the full destination path. An existing destination requires explicit intent to merge permanently.
For Task Type deletion, ask how to handle referencing Blocks, and whether referencing Tasks and series should become Unset.
A valid proposal only offers online confirmation. Never claim success unless planning_outcomes_v1 has an applied receipt.
"""


@tool("read_google_calendar", args_schema=assistant_calendar.ReadCalendarArgs)
async def read_google_calendar_tool(**arguments):
    """Read saved Google sync status, Calendar Import Conflicts, excluded occurrences, and conflicting Planned Blocks."""
    try:
        args = assistant_calendar.ReadCalendarArgs.model_validate(arguments)
        async with asyncio.timeout(TASK_READ_TIMEOUT):
            return snapshot(await asyncio.to_thread(assistant_calendar.read_calendar, args))
    except (ValueError, OverflowError) as error:
        return {"error": f"Invalid calendar read: {error}"}
    except Exception:
        return {"error": "Saved Google Calendar state could not be verified. Please retry."}


def validation_message(error):
    return json.dumps({"error": "Invalid arguments: " + "; ".join(e["msg"] for e in error.errors())})


read_google_calendar_tool.handle_validation_error = validation_message


def resolve_block_type(change: CreatePlannedBlock) -> tuple[CreatePlannedBlock, bool]:
    """Return the resolved block and whether the user must review the Task Type."""
    if not change.name or change.task_id is not None or "task_type_id" in change.model_fields_set:
        return change, False
    with assistant_session(get_engine()) as db:
        candidates = [(row.id, row.name) for row in task_type_service.list_task_types(db)]
    result = task_type_recommendation.recommend(change.name, candidates, get_settings())
    if result.task_type_id is None:
        # A failed lookup cannot establish that the name has no suitable match.
        return change, result.reason in {"unavailable", "invalid_response"}
    return change.model_copy(update={"task_type_id": result.task_type_id}), True


def proposal_tool(context, schema=assistant_changes.ProposePlanningChangeArgs):
    @tool(assistant_changes.TOOL_NAME, args_schema=schema.model_json_schema(),
          response_format="content_and_artifact")
    async def propose_planning_change(**arguments):
        """Prepare one plan, calendar, project, task type or recurring series change for explicit online confirmation."""
        try:
            args = schema.model_validate(arguments)
        except ValueError:
            return json.dumps({"error": "Invalid planning change. Supply the required fields for one supported action."}), None
        try:
            change = args.change
            review_type = False
            if isinstance(args, (DayPlanning, DayActions)):
                changes = change.changes if isinstance(change, PlanSequence) else [change]
                for i, item in enumerate(changes):
                    if isinstance(item, CreatePlannedBlock):
                        changes[i], needs_review = await asyncio.to_thread(resolve_block_type, item)
                        review_type |= needs_review
                if not isinstance(change, PlanSequence):
                    change = changes[0]
            result = await asyncio.to_thread(assistant_changes.propose, change, context["conversation_id"],
                                             context["run_id"], context["sent_at"], context["zone"],
                                             review_type=review_type and isinstance(args, DayActions))
            if isinstance(args, DayActions):
                return json.dumps({"title": result["title"], "status": "awaiting_server_checks"}), result
            return json.dumps({"title": result["title"], "requires_confirmation": True}), result
        except (ValueError, OverflowError) as error:
            return json.dumps({"error": str(error)}), None
        except Exception:
            return json.dumps({"error": "The proposal could not be saved or verified."}), None

    return propose_planning_change
