"""Recovery options are recomputed from the current receipt under the inbox lock."""

from app.ai import providers


def guide(job, detail, actions, *, closed, dependants, result, attempt):
    if not job or not job.conversation_id or closed:
        return None
    provider = providers.chat_provider()
    problem = detail.casefold()
    changed = provider != job.request["provider"]
    uncertain = (
        result.get("status") in {"unknown", "confirmation_unknown", "recorded"}
        or job.request.get("effect_count")
        or (
            "check the saved result" in problem
            and not (
                attempt
                and attempt.status == "interrupted"
                and attempt.tracking_mode != "review_later"
                and not result
                and not attempt.tracking_proposal
            )
        )
        or "uncertain" in problem
        or "unknown" in problem
    )
    retry = "retry" in actions
    if uncertain:
        label = "Check status"
    elif changed or any(
        word in problem
        for word in ("reconnect", "disconnected", "sign in", "unauthorized", "authentication", "401")
    ):
        label = "Reconnect"
    elif any(word in problem for word in ("429", "rate limit", "too many requests")):
        label = "Retry later"
    elif any(word in problem for word in ("changed", "conflict", "no longer", "stale")):
        label = "Review conflict"
    elif any(word in problem for word in ("unsupported", "not supported", "upgrade", "invalid", "version")):
        label = "Edit"
    elif (
        any(word in problem for word in ("limit", "budget", "expensive"))
        or len(job.request.get("steps", ())) >= 8
    ):
        label = "Review and retry"
    else:
        label = "Retry"
    if label in ("Check status", "Edit", "Review conflict", "Reconnect", "Review and retry"):
        actions[:] = [a for a in actions if a not in {"retry", "revise"}]
        if label == "Check status":
            actions.append("check_status")
        elif label == "Reconnect":
            if provider != "phone":
                actions.append("use_provider")
        elif retry:
            actions.append("revise")
    # A bulk retry never repeats a partial save, a time-sensitive replay or a dependency.
    group = None
    if (
        not dependants
        and not job.request.get("parent")
        and not job.request.get("capture")
        and not job.request["body"].get("reply_to")
        and label in {"Retry", "Retry later", "Reconnect"}
    ):
        group = f"{label} · {job.request['provider']}"
    return dict(label=label, group=group, provider=provider)


def group_failures(items):
    groups = {}
    for _, item in items.values():
        if group := (item.get("recovery") or {}).get("group"):
            groups.setdefault(group, []).append(item)
    for group, rows in groups.items():
        if len(rows) > 1:
            for item in rows:
                item["group"] = group
                item["actions"].append("cancel_all")
                if all("retry" in row["actions"] for row in rows):
                    item["actions"].append("retry_all")
