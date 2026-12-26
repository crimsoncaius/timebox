from sqlalchemy import text

PLANNER_TABLES = (
    "activity_operations",
    "activity_state",
    "actual_block_record_operations",
    "assistant_ambient_turns",
    "assistant_attempts",
    "assistant_changes",
    "assistant_commands",
    "assistant_devices",
    "assistant_notifications",
    "assistant_preferences",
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


SYNC_SOURCES = (
    "google_calendar_occurrences",
    "tasks",
    "projects",
    "task_types",
    "activity_state",
    "days",
    "time_blocks",
    "recurrence_occurrences",
    "recurring_templates",
    "recurring_checklist_items",
    "recurring_preplanning_slots",
    "recurring_planned_block_realizations",
)
SYNC_TABLES = ["battle_plan_sync_revisions", "battle_plan_sync_receipts"]


def sync_installed(connection) -> bool:
    return connection.scalar(
        PLANNER_ISOLATED, {"tables": SYNC_TABLES, "expected": len(SYNC_TABLES)}
    ) and connection.scalar(
        text("""
            SELECT count(*) = :expected
            FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid
            WHERE c.relnamespace = 'public'::regnamespace AND c.relname = ANY(:sources)
                AND t.tgname = 'battle_plan_sync_projection' AND t.tgenabled IN ('O', 'A')
                AND t.tgfoid = to_regprocedure('public.advance_battle_plan_revision()')
                AND t.tgdeferrable AND t.tginitdeferred
        """),
        {"sources": list(SYNC_SOURCES), "expected": len(SYNC_SOURCES)},
    )
