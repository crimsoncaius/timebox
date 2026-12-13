from sqlalchemy import text

PLANNER_TABLES = (
    "activity_operations",
    "activity_state",
    "actual_block_record_operations",
    "assistant_ambient_turns",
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

OWNER_POLICY = "(account_id = (NULLIF(current_setting('timebox.account_id'::text, true), ''::text))::uuid)"
PLANNER_ISOLATED = text("""
    (SELECT count(*) = :expected AND bool_and(
        row_security_active(relation.oid) AND relation.relforcerowsecurity
        AND NOT pg_has_role(relation.relowner, 'MEMBER')
        AND relation.oid = to_regclass(inventory.name)
        AND (SELECT count(*) = 1 AND bool_and(
            polname = 'planner_owner' AND polcmd = '*' AND polpermissive
            AND pg_get_expr(polqual, polrelid) IS NOT DISTINCT FROM :policy
            AND pg_get_expr(polwithcheck, polrelid) IS NOT DISTINCT FROM :policy
        ) FROM pg_policy WHERE polrelid = relation.oid))
     FROM unnest(CAST(:tables AS text[])) AS inventory(name)
     JOIN pg_class relation ON relation.relname = inventory.name
        AND relation.relnamespace = 'public'::regnamespace)
""").bindparams(tables=list(PLANNER_TABLES), expected=len(PLANNER_TABLES), policy=OWNER_POLICY)
