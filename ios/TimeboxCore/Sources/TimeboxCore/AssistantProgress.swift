extension AssistantExchange {
    public var canRetryResponse: Bool {
        status == "interrupted" && !historical && reviews.isEmpty && tracking.isNull && handoff == nil &&
            (result.isNull ? !reviewLater : result["status"] == "not_recorded")
    }

    public var stepExplanation: String? {
        guard status == "completed", steps.count == 1, let step = steps.first,
              step["ok"] == true, let tool = step["tool"].string else { return nil }
        if tool.hasPrefix("read_") || tool == "check_recording_overlap" {
            return "This step only read your data. It made no changes."
        }
        if tool.hasPrefix("propose_") {
            return "This step prepared a proposal. It didn’t save the change."
        }
        return nil
    }

    public func stepSummary(ambient: Bool) -> String? {
        guard !steps.isEmpty else { return nil }
        if status == "interrupted" { return "Show steps (\(steps.count))" }
        guard !ambient, status == "completed" else { return nil }
        if steps.count == 1, let step = steps.first {
            return stepExplanation == nil ? "1 step" : stepLabel(step)
        }
        return "\(steps.count) steps"
    }

    public func stepLabel(_ step: JSON) -> String {
        let outcome = step["ok"].bool
        func check(_ subject: String) -> String {
            switch outcome {
            case true: return "Checked \(subject)"
            case false: return "Couldn’t check \(subject)"
            default: return status == "running" ? "Checking \(subject)…" : "Checking \(subject) — interrupted"
            }
        }
        func prepare(_ subject: String) -> String {
            switch outcome {
            case true: return "Prepared \(subject)"
            case false: return "Couldn’t prepare \(subject)"
            default: return status == "running" ? "Preparing \(subject)…" : "Preparing \(subject) — interrupted"
            }
        }
        switch step["tool"].string {
        case "read_today_plan": return check("today’s plan")
        case "read_activity": return check("schedule and activity")
        case "read_current_activity": return check("current activity")
        case "read_untracked_gaps": return check("untracked time")
        case "check_recording_overlap": return check("activity overlaps")
        case "read_tasks": return check("tasks")
        case "read_task_choices": return check("projects and task types")
        case "read_habits": return check("habits")
        case "read_chronicle_month": return check("monthly history")
        case "read_routine_calendar", "read_recurrence_preview": return check("recurring schedule")
        case "read_time_goals", "read_time_goal_period": return check("time goals")
        case "read_settings": return check("settings")
        case "read_change_history": return check("change history")
        case "change_plan", "propose_planning_change": return prepare("plan change")
        case "change_tasks", "propose_task_changes": return prepare("task changes")
        case "record_activity", "change_recording", "propose_tracking", "propose_actual_block_change": return prepare("activity change")
        case "propose_time_goal": return prepare("time goal change")
        case "propose_habit_ticks": return prepare("habit update")
        case "propose_setting": return prepare("settings change")
        default: return check("request")
        }
    }
}
