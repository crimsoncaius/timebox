from sqlalchemy import text

PLANNER_TABLES = (
    "activity_operations",
    "activity_state",
    "actual_block_record_operations",
    "assistant_attempts",
    "assistant_changes",
    "assistant_conversations",
    "assistant_domain_proposals",
    "assistant_queries",
    "assistant_query_cursors",
    "assistant_task_proposals",
    "assistant_task_submissions",
    "assistant_tracking_reviews",
    "change_history",
    "change_history_tasks",
    "days",
    "google_calendar_connection",
    "google_calendar_occurrences",
    "plan_now_operations",
    "planned_recording_undo",
    "projects",
    "quick_tracking_diagnostics",
    "quick_tracking_failures",
    "recurrence_occurrences",
    "recurring_checklist_items",
    "recurring_planned_block_realizations",
    "recurring_preplanning_slots",
    "recurring_templates",
    "task_completion_operations",
    "task_types",
    "tasks",
    "time_blocks",
    "time_goal_targets",
    "time_goals",
)

PLANNER_ISOLATED = text("""
    (SELECT bool_and(row_security_active(name::regclass))
     FROM unnest(CAST(:tables AS text[])) AS inventory(name))
""").bindparams(tables=list(PLANNER_TABLES))
