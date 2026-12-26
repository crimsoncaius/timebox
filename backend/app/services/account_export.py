from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.time import utc_now
from app.db.base import Base
from app.models.activity import ActivityState
from app.models.google_calendar import GoogleCalendarConnection
from app.services.reporting import reporting_settings

EXPORT_FIELDS = {
    "days": "id date created_at updated_at",
    "projects": "id name position created_at updated_at",
    "task_types": "id name is_merged merged_into_id created_at updated_at",
    "tasks": (
        "id parent_id project_id task_type_id recurring_template_id occurrence_key checklist_item_id "
        "recurrence_kind quota_period_start quota_period_end expected_sessions session_index "
        "recurrence_overrides_json title description ready_to_plan is_blocked blocking_reason status "
        "checked completed_at completion_precision completion_local_date completion_timezone "
        "last_non_completed_status urgency importance deadline_date deadline_at reminder_at "
        "reminder_delivered_at reminder_skipped_at position archived_at deleted_at created_at updated_at"
    ),
    "time_blocks": (
        "id day_id lane task_type_id task_id name note activity_source planned_block_id "
        "start_minute end_minute start_at end_at created_at updated_at"
    ),
    "recurring_templates": (
        "id task_type_id title description mode status frequency interval weekdays_json month_day quota_count "
        "start_date generation_start_date end_date cycle_limit keep_unfinished_overdue track_as_habit "
        "position urgency importance paused_at ended_at preplanning_mode created_at updated_at"
    ),
    "recurring_checklist_items": "id template_id title position track_as_habit",
    "recurring_preplanning_slots": (
        "id slot_key template_id position weekday start_minute end_minute created_at updated_at removed_at"
    ),
    "recurrence_occurrences": (
        "id template_id occurrence_key cycle_start cycle_end task_id suppressed skipped structurally_protected created_at"
    ),
    "recurring_planned_block_realizations": "id occurrence_id slot_id slot_key planned_block_id state created_at updated_at",
    "time_goals": "id task_type_id unit interval start_date end_date created_at updated_at",
    "time_goal_targets": "goal_id effective_date minutes",
    "google_calendar_occurrences": "id block_id task_type_id task_id note",
    "change_history": "id occurred_at source summary details acknowledged_at",
    "change_history_tasks": "task_id history_id",
    "assistant_conversations": "id created_at resumed_at closed_at",
    "assistant_attempts": "id conversation_id question answer status acknowledged created_at updated_at",
}


def export_planner(db: Session) -> dict:
    records = {}
    for name, fields in EXPORT_FIELDS.items():
        table = Base.metadata.tables[name]
        statement = select(*(table.c[field] for field in fields.split())).order_by(*table.primary_key)
        records[name] = [dict(row) for row in db.execute(statement).mappings()]
    state = db.get(ActivityState, 1)
    if state and state.workouts:
        from app.services import workouts
        records["workouts"] = workouts.snapshot(db, export=True)
    # Only resolved choices belong to the export, not pending questions
    # or any internal inference metadata.
    preferences = {}
    for name, choice in ((state.type_preferences if state else None) or {}).items():
        if choice.get("skip"):
            preferences[name] = {"skip": True}
        elif "id" in choice and "path" in choice:
            preferences[name] = {"id": choice["id"], "path": choice["path"]}
    check_in = state.check_in if state and state.check_in else {}
    calendar = db.scalar(select(GoogleCalendarConnection.data)) or {}
    return {
        "version": 1,
        "created_at": utc_now(),
        "records": records,
        "settings": {
            "timezone": reporting_settings(db, get_settings()).app_timezone,
            "activity_tracking": bool(state and state.enabled),
            "type_preferences": preferences,
            "check_in_enabled": check_in.get("enabled", True),
            "check_in_threshold_minutes": check_in.get("threshold_minutes", 60),
            "selected_calendars": calendar.get("selected", []),
            "calendar_moves_enabled": bool(calendar.get("moves_enabled")),
        },
    }
