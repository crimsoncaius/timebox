"""Account-wide presentation state. Never copy planner data or authorize a domain write here."""

from __future__ import annotations

import datetime as dt
import os
from collections import defaultdict
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.orm import defer

from app.ai import providers
from app.core.config import get_settings
from app.core.time import as_utc, utc_now
from app.models.assistant import (
    AssistantAmbientTurn,
    AssistantAttempt,
    AssistantCommand,
    AssistantConversation,
    AssistantTaskProposal,
    AssistantTrackingReview,
)
from app.models.assistant import (
    AssistantNotification as Notice,
)
from app.models.assistant_change import AssistantChange
from app.models.assistant_domain import AssistantDomainProposal
from app.models.battle_plan import Task
from app.models.day import Day
from app.models.time_block import TimeBlock
from app.services import (
    assistant_changes,
    assistant_groups,
    assistant_history,
    assistant_storage,
    command_receipts,
    command_recovery,
)
from app.services import notification_occurrences as occurrences
from app.services import notification_policy as policy
from app.services.reporting import reporting_settings

RETENTION = dt.timedelta(days=30)
CURSOR = "inbox"  # Reserved key outside the UUID space, one sequence per planner.
STALE = "This notification has changed. View its current state before continuing."


def enabled():
    return os.getenv("TIMEBOX_NOTIFICATION_CENTRE", "1") != "0"


def _new(key, created):
    return Notice(id=key, run_id=key, version=0, created_at=created, updated_at=created)


def _question_expired(question, screen, local):
    # An untimed clarification remains valid. A past Day draft cannot grant permission today.
    date = (question.get("draft") or {}).get("date")
    if not date and question.get("kind") in {"time", "duration", "time_range"}:
        date = screen.get("date")
    today = local.date().isoformat()
    if date == today and question.get("draft"):
        return question["draft"]["end_minute"] <= local.hour * 60 + local.minute
    return bool(date and date < today)


def _reviews(db, keys, now, targets):
    result = defaultdict(list)
    if not keys:
        return result
    for change in db.scalars(select(AssistantChange).where(AssistantChange.run_id.in_(keys))):
        state = assistant_changes.status(db, change, now)
        result[change.run_id].append((state["status"], change.proposal.get("title")))
    changed_tasks = defaultdict(set)
    for task in db.scalars(select(AssistantTaskProposal).where(AssistantTaskProposal.run_id.in_(keys))):
        status = task.status
        if status in {"pending", "suspended"} and dt.datetime.fromisoformat(task.review["expires_at"]) <= now:
            status = "expired"
        result[task.run_id].append(("undone" if task.undo_receipt else status, task.review.get("title")))
        if task.receipt and not task.undo_receipt:
            for change in task.receipt.get("changes", []):
                changed_tasks[task.run_id].add(change["target_id"])
    if changed_tasks:
        ids = set().union(*changed_tasks.values())
        names = dict(db.execute(select(Task.id, Task.title).where(Task.id.in_(ids))).all())
        for run, task_ids in changed_tasks.items():
            targets[run].extend(
                dict(lane="task", id=k, name=names[k]) for k in sorted(task_ids) if k in names
            )
    for domain in db.scalars(select(AssistantDomainProposal).where(AssistantDomainProposal.run_id.in_(keys))):
        expired = domain.status == "pending" and as_utc(domain.expires_at) <= now
        result[domain.run_id].append(("expired" if expired else domain.status, domain.review.get("title")))
        if domain.status == "applied" and domain.kind == "habit_ticks":
            for c in domain.review["changes"]:
                targets[domain.run_id].append(
                    dict(
                        lane="habit",
                        date=c["date"],
                        name=c["label"],
                        id=c["template_id"],
                        item_id=c.get("item_id"),
                    )
                )
    for review in db.scalars(select(AssistantTrackingReview).where(AssistantTrackingReview.run_id.in_(keys))):
        saved = review.receipt.get("record") or {}
        if saved.get("id") and saved.get("start_at"):
            start = as_utc(dt.datetime.fromisoformat(saved["start_at"])).astimezone(
                ZoneInfo(review.receipt["timezone"])
            )
            targets[review.run_id].append(
                dict(
                    lane="actual",
                    id=saved["id"],
                    name=saved.get("name") or "Recording",
                    date=start.date().isoformat(),
                    start_minute=start.hour * 60 + start.minute,
                )
            )
    return result


def _seed(db, now, local):
    """One upgrade pass per authenticated planner, including legacy outstanding work only."""
    cursor = Notice(id=CURSOR, created_at=now, updated_at=now, version=0)
    db.add(cursor)
    existing = set(db.scalars(select(Notice.id))) | set(db.scalars(select(Notice.run_id)))
    # Completed work predating this feature is already in history. Import live jobs only.
    for key, created in db.execute(
        select(AssistantCommand.run_id, AssistantCommand.accepted_at).where(
            AssistantCommand.status.in_(command_receipts.PENDING)
        )
    ):
        if key not in existing:
            db.add(_new(key, created))
            existing.add(key)
    latest = (
        select(func.max(AssistantAttempt.id))
        .where(AssistantAttempt.status == "completed")
        .group_by(AssistantAttempt.conversation_id)
    )
    attempts = list(
        db.execute(
            select(
                AssistantAttempt,
                AssistantAttempt.context_inputs["ask_user"],
                AssistantAttempt.context_inputs["question_origin"],
            )
            .join(AssistantConversation)
            .where(
                AssistantConversation.closed_at.is_(None),
                AssistantAttempt.status == "completed",
                AssistantAttempt.tracking_mode != "quick",
                or_(
                    AssistantAttempt.id.in_(latest),
                    AssistantAttempt.tracking_proposal.is_not(None),
                    AssistantAttempt.run_id.in_(select(AssistantChange.run_id)),
                    AssistantAttempt.run_id.in_(
                        select(AssistantTaskProposal.run_id).where(AssistantTaskProposal.status == "pending")
                    ),
                    AssistantAttempt.run_id.in_(
                        select(AssistantDomainProposal.run_id).where(
                            AssistantDomainProposal.status == "pending"
                        )
                    ),
                ),
            )
            .options(defer(AssistantAttempt.context_inputs), defer(AssistantAttempt.snapshots))
        )
    )
    reviews = _reviews(db, [row.run_id for row, _, _ in attempts], now, defaultdict(list))
    newest = set(db.scalars(latest))
    for attempt, question, origin in attempts:
        key = attempt.run_id
        if key in existing or attempt.tracking_result:
            continue
        valid = (
            question
            and attempt.id in newest
            and not _question_expired(question, (origin or {}).get("screen") or {}, local)
        )
        if (
            attempt.tracking_proposal
            and dt.datetime.fromisoformat(attempt.tracking_proposal["expires_at"]) > now
        ):
            valid = True
        if valid or any(s in {"pending", "suspended"} for s, _ in reviews[key]):
            db.add(_new(key, attempt.created_at))
    db.flush()
    return cursor


def bind(db, command, *, expected=None):
    """Move the same notification to a reply in the acceptance transaction."""
    parent = command.request["body"].get("reply_to")
    if not parent and not expected:
        db.add(_new(command.run_id, command.accepted_at))
        return
    notice = db.scalar(select(Notice).where(Notice.run_id == (expected or parent)).with_for_update())
    if not notice and not expected:
        # A pre-upgrade question may have been answered before the centre was opened.
        if db.get(Notice, parent) or db.scalar(select(Notice.id).where(Notice.previous_run_id == parent)):
            raise HTTPException(409, STALE)
        db.add(_new(command.run_id, command.accepted_at))
        return
    if not notice or notice.dismissed_at or (parent and notice.resolved_at):
        raise HTTPException(409, STALE)
    if parent:
        prior = db.scalar(
            select(AssistantAttempt)
            .where(
                AssistantAttempt.run_id == parent, AssistantAttempt.conversation_id == command.conversation_id
            )
            .with_for_update()
        )
        if not prior or prior.status != "completed" or not (prior.context_inputs or {}).get("ask_user"):
            raise HTTPException(409, STALE)
        if expected:
            prior.acknowledged = True
        elif not prior.acknowledged or db.scalar(
            select(AssistantAttempt.id)
            .where(
                AssistantAttempt.conversation_id == command.conversation_id,
                AssistantAttempt.status == "completed",
                AssistantAttempt.id > prior.id,
            )
            .limit(1)
        ):
            raise HTTPException(409, STALE)
    notice.previous_run_id = notice.run_id
    notice.run_id = command.run_id
    notice.updated_at = command.accepted_at
    notice.resolved_at = notice.read_at = None
    notice.state = None


def _project(
    entry,
    job,
    attempt,
    question,
    screen,
    reviews,
    related,
    local,
    now,
    closed,
    original,
    blocks,
    dependants=(),
    alternatives=(),
):
    if not job and not attempt:
        return None
    body = job.request["body"] if job else {}
    screen = screen or body.get("screen") or {}
    run = entry.run_id
    status = job.status if job else attempt.status
    result = (attempt.tracking_result if attempt else None) or {}
    quick = bool(job and not job.conversation_id)
    thread = attempt.conversation_id if attempt else job.conversation_id
    ambient = bool(
        screen
        and (
            ("ambient_v1" in (body.get("capabilities") or []) and thread == job.conversation_id)
            or (not job and screen.get("page") != "assistant")
        )
    )
    title = original or body.get("message") or (attempt.question if attempt else "Assistant")
    detail = result.get("message") or (attempt.answer if attempt else "") or ""
    section, actions = "recent", []
    group = job and job.request.get("review_group")
    if status in command_receipts.PENDING:
        section = "running"
        detail = command_receipts._public(job, attempt, None)["step"] if job else "Working…"
        if job and not job.stop_requested:
            actions.append("stop")
            if (
                job.status == "queued"
                and not job.attempts
                and job.conversation_id
                and not body.get("reply_to")
                and not body.get("quick_request_id")
            ):
                actions.append("edit")
    elif result.get("status") == "undone":
        status, detail = "undone", result.get("message") or "Change undone."
    elif body.get("reply_to") and body.get("message") == "Cancel request" and status == "completed":
        status, detail = "cancelled", "Request cancelled."
    elif status == "stopped":
        detail = "Stopped"
    elif status == "interrupted" or result.get("status") in {"failed", "not_recorded"}:
        section, status = "attention", "failed"
        detail = (job.error if job else attempt.error) or detail or command_receipts.LOST
    elif question:
        if closed:
            status, detail = "cancelled", "This conversation is closed."
        elif _question_expired(question, screen, local):
            status, detail = "expired", "That time has passed. Try again with a new date."
        else:
            section, status, detail = "attention", "question", question["prompt"]
            actions.extend(["reply", "cancel"])
    elif result.get("status") == "recorded":
        status = "saved"
        detail = detail or result.get("summary") or "Saved"
        if result.get("undo_available") is True:
            if alternatives:
                detail = (
                    "Some items changed. Nothing was undone. Review which changes are still safe to undo."
                )
                if any(option["safe"] for option in alternatives):
                    actions.append("undo_selected")
            else:
                actions.append("undo")
    else:
        if attempt and attempt.tracking_proposal and not result:
            tracking = assistant_history.tracking_status(attempt, now)
            if dt.datetime.fromisoformat(attempt.tracking_proposal["expires_at"]) <= now:
                tracking = "expired"
            reviews = reviews + [
                ("pending" if tracking == "confirmation_unknown" else tracking, "Review activity")
            ]
        pending = [name for state, name in reviews if state in {"pending", "suspended"}]
        if pending and closed:
            status, detail = "cancelled", "This conversation is closed."
        elif pending:
            section, status, detail = "attention", "review", pending[0] or "Review the proposed change."
            if group:
                detail = attempt.answer
                if job.request.get("group_supported"):
                    actions.append("apply_group")
                actions.append("dismiss_group")
            else:
                actions.append("review")
        elif reviews:
            status = reviews[-1][0]
            detail = {
                "applied": "Change applied.",
                "dismissed": "Proposal dismissed.",
                "undone": "Change undone.",
                "expired": "Proposal expired. Try again to review current data.",
                "replaced": "Replaced by a newer proposal.",
            }.get(status, "Review the latest state in Assistant.")
        elif quick:
            value = (attempt.context_inputs or {}).get("result") or {}
            detail = value.get("message") or "Quick Tracking processed."
        else:
            detail = detail or "Open the conversation for details."
    if (
        status in {"expired", "failed"}
        and not closed
        and not quick
        and not body.get("quick_request_id")
        and not body.get("direct_internal")
    ):
        if (
            not job or job.request["provider"] == providers.chat_provider()
        ) and providers.chat_provider() != "phone":
            actions.append("retry")
    if dependants and status in {"failed", "stopped", "expired", "dismissed", "cancelled", "undone"}:
        section = "attention"
        detail += f" Waiting for this request: {len(dependants)}."
        if "retry" in actions:
            actions.append("revise")
        actions.append("cancel_group")
    elif status == "failed":
        actions.append("resolve")
    recovery = None
    if status == "failed" and not quick:
        recovery = command_recovery.guide(
            job, detail, actions, closed=closed, dependants=dependants, result=result, attempt=attempt
        )
    if section == "recent":
        actions.append("dismiss")
    targets = [
        {k: target[k] for k in ("id", "name", "date", "lane", "start_minute", "end_minute") if k in target}
        for target in result.get("block_targets", [])
    ]
    if targets and status == "saved":
        # Never send the user to a different block after a deletion or move.
        live = [t for t in targets if blocks.get(t.get("id")) == (t["lane"], t["date"], t["start_minute"])]
        if len(live) != len(targets):
            detail += " Some blocks have moved or are no longer available."
            targets = live
            if "undo" in actions:
                actions.remove("undo")
    if targets and status == "saved":
        targets.extend(t for t in related if t["lane"] == "task")
    if not targets and status in {"saved", "applied"}:
        targets = related
    remaining = job.request.get("remaining", []) if job and status == "saved" else []
    if remaining:
        status, section = "partial", "attention"
        actions.remove("dismiss")
        actions.append("resolve")
    elif (
        status == "saved"
        and len(targets) > 1
        and not alternatives
        and not detail.startswith(f"Saved {len(targets)} ")
    ):
        detail = f"{len(targets)} changes saved. {detail}"
    if quick and result.get("date") and not targets:
        targets.append({"date": result["date"], "lane": "habit", "name": result.get("label")})
    fingerprint = repr(
        (
            run,
            title,
            tuple(dependants),
            alternatives,
            recovery,
            status,
            actions,
            [state for state, _ in reviews],
            result.get("status"),
            [(t["lane"], t.get("id")) for t in targets],
        )
    )
    changed = entry.state != fingerprint
    if changed:
        initial = entry.state is None
        finished = job and job.finished_at
        just_finished = finished and not entry.resolved_at and as_utc(finished) >= as_utc(entry.updated_at)
        entry.state = fingerprint
        if job and (initial or just_finished):
            entry.updated_at = job.finished_at or job.accepted_at
        else:
            entry.updated_at = attempt.updated_at if initial and attempt else now
        entry.resolved_at = entry.updated_at if section == "recent" else None
        entry.read_at = (
            entry.updated_at
            if status in {"stopped", "cancelled"} or (quick and not result and section == "recent")
            else None
        )
    return dict(
        id=entry.id,
        run_id=run,
        version=entry.version,
        source="quick" if quick else "assistant",
        private=bool(job and command_receipts.is_private(job)),
        conversation_id=None if quick else thread,
        surface="quick" if quick else "ambient" if ambient else "internal",
        page=screen.get("page"),
        status=status,
        section=section,
        title=title,
        detail=detail,
        urgency="action" if section == "attention" else "normal",
        recovery=recovery,
        actions=actions,
        dependants=list(dependants),
        undo_options=list(alternatives),
        remaining=remaining,
        targets=targets,
        question=question if status == "question" else None,
        created_at=as_utc(entry.created_at),
        updated_at=as_utc(entry.updated_at),
        resolved_at=as_utc(entry.resolved_at) if entry.resolved_at else None,
        read_at=as_utc(entry.read_at) if entry.read_at else None,
        unread=section != "running" and not entry.read_at,
    ), changed


def _items(db, *, now):
    zone = ZoneInfo(reporting_settings(db, get_settings()).app_timezone)
    local = now.astimezone(zone)
    today = local.date().isoformat()
    cursor = db.get(Notice, CURSOR, with_for_update=True) or _seed(db, now, local)
    rows = db.execute(
        select(
            Notice,
            AssistantCommand,
            AssistantAttempt,
            AssistantAttempt.context_inputs["ask_user"],
            AssistantAmbientTurn.screen,
            AssistantConversation.closed_at,
        )
        .outerjoin(AssistantCommand, AssistantCommand.run_id == Notice.run_id)
        .outerjoin(AssistantAttempt, AssistantAttempt.run_id == Notice.run_id)
        .outerjoin(AssistantConversation, AssistantConversation.id == AssistantAttempt.conversation_id)
        .outerjoin(AssistantAmbientTurn, AssistantAmbientTurn.run_id == Notice.run_id)
        .where(Notice.dismissed_at.is_(None), Notice.run_id.is_not(None))
        .options(
            defer(AssistantCommand.events),
            defer(AssistantAttempt.context_inputs),
            defer(AssistantAttempt.displayed_plan),
            defer(AssistantAttempt.snapshots),
        )
    ).all()
    roots = [entry.id for entry, *_ in rows if entry.id != entry.run_id]
    original = (
        dict(
            db.execute(
                select(AssistantAttempt.run_id, AssistantAttempt.question).where(
                    AssistantAttempt.run_id.in_(roots)
                )
            ).all()
        )
        if roots
        else {}
    )
    block_ids = {
        t["id"]
        for _, _, attempt, *_ in rows
        if attempt
        for t in (attempt.tracking_result or {}).get("block_targets", [])
        if t.get("id")
    }
    blocks = {}
    if block_ids:
        query = (
            select(TimeBlock.id, TimeBlock.lane, TimeBlock.start_at, Day.date, TimeBlock.start_minute)
            .outerjoin(Day)
            .where(TimeBlock.id.in_(block_ids))
        )
        for key, lane, start, day, minute in db.execute(query):
            if start:
                instant = as_utc(start).astimezone(zone)
                day = instant.date()
                minute = instant.hour * 60 + instant.minute
            if day:
                blocks[key] = lane.value, day.isoformat(), minute
    targets = defaultdict(list)
    reviews = _reviews(db, [row[0].run_id for row in rows], now, targets)
    children = defaultdict(list)
    for _, job, *_ in rows:
        if job and job.status == "queued" and job.request.get("parent"):
            children[job.request["parent"]].append(job.run_id)

    def descendants(key):
        seen, todo = {key}, [key]
        while todo:
            for child in children[todo.pop()]:
                if child not in seen:
                    seen.add(child)
                    todo.append(child)
        return sorted(seen - {key})

    items = {}
    for entry, command, attempt, question, screen, closed in rows:
        result = _project(
            entry,
            command,
            attempt,
            question,
            screen,
            reviews[entry.run_id],
            targets[entry.run_id],
            local,
            now,
            closed,
            original.get(entry.id),
            blocks,
            descendants(entry.run_id),
            assistant_groups.choices(db, entry.run_id)
            if attempt
            and (attempt.tracking_result or {}).get("undo_available")
            and (attempt.tracking_result or {}).get("action") == "day"
            and (command.request.get("effect_count", 0) > 1 if command else len(targets[entry.run_id]) > 1)
            else (),
        )
        if not result:
            entry.dismissed_at = now
            cursor.version += 1
            continue
        value, changed = result
        if changed:
            cursor.version += 1
            entry.version = value["version"] = cursor.version
        if entry.resolved_at and as_utc(entry.resolved_at) <= now - RETENTION:
            cursor.version += 1
            entry.dismissed_at = now
            continue
        day = value["updated_at"].astimezone(zone).date()
        value["group"] = (
            "Running"
            if value["section"] == "running"
            else "Needs attention"
            if value["section"] == "attention"
            else "Today"
            if day.isoformat() == today
            else "Yesterday"
            if day == now.astimezone(zone).date() - dt.timedelta(days=1)
            else day.strftime("%a %d %b")
        )
        value["time"] = value["updated_at"].astimezone(zone).strftime("%H:%M")
        items[entry.id] = entry, value
    command_recovery.group_failures(items)
    occurrences.project(db, cursor, items, now, zone, policy.preferences(db))
    return cursor, items


def snapshot(installation=None, *, connected=False):
    if not enabled():
        return dict(enabled=False, revision=0, items=[])
    with assistant_storage.write_session("notifications") as db:
        now = utc_now()
        cursor, rows = _items(db, now=now)
        settings = policy.preferences(db)
        device = alert = None
        if installation:
            from app.models.assistant import AssistantDevice
            from app.services.assistant_delivery import owns

            device = db.get(AssistantDevice, str(installation))
            if device and owns(db, device) and device.active_at is not None:
                device.seen_at = now
                db.flush()
                alert = occurrences.banner(db, rows, settings, device, now, policy.zone(db))
        items = sorted(
            (value for _, value in rows.values() if policy.allowed(settings, device, value, "centre")),
            key=lambda item: (
                ("running", "attention", "recent").index(item["section"]),
                item["created_at"].timestamp()
                if item["section"] == "running"
                else -item["updated_at"].timestamp(),
                item["id"],
            ),
        )
        from app.services.local_commands import anchor

        context = anchor(db, now) if installation or connected else None
        # Taps can originate outside the centre, including when that category is hidden.
        links = [item for entry, item in rows.values() if entry.event and item.get("targets")]
        visible = [
            dict(id=v["id"], version=v["version"])
            for _, v in rows.values()
            if v["unread"] and policy.allowed(settings, device, v, "system")
        ]
        timezone = policy.zone(db).key
        db.commit()
        return dict(
            enabled=True,
            anchor=context,
            revision=cursor.version,
            items=items,
            alert=alert,
            duration=settings["duration"],
            server_time=now.isoformat() if installation else None,
            timezone=timezone,
            channel_items=visible,
            links=links,
        )


def act(action, refs, message, next_id, protocol, installation=None):
    if not enabled():
        raise HTTPException(404, "Notifications are unavailable.")
    grouped = action in {"retry_all", "cancel_all"}
    bulk = grouped or action in {"read", "clear", "stop_all"}
    if not bulk and len(refs) != 1:
        raise HTTPException(422, "Choose one notification.")
    with assistant_storage.write_session("notifications") as db:
        now = utc_now()
        cursor, items = _items(db, now=now)
        if grouped:
            selected = {str(ref.id) for ref in refs}
            groups = {
                item["group"]
                for key, (_, item) in items.items()
                if key in selected and action in item["actions"]
            }
            if (
                len(groups) != 1
                or len(selected) != len(refs)
                or len(refs) < 2
                or selected != {k for k, (_, v) in items.items() if v["group"] in groups}
            ):
                raise HTTPException(409, STALE)
        for ref in refs:
            pair = items.get(str(ref.id))
            if not pair or pair[0].version != ref.version:
                if action in {"read", "clear"}:
                    continue  # Never clear or read a newer result via an older snapshot.
                raise HTTPException(409, STALE)
            entry, item = pair
            run = entry.run_id
            if action == "clear" and item["section"] != "recent":
                continue
            if action == "read" and (entry.read_at or not item["unread"]):
                continue
            if action == "stop_all" and "stop" not in item["actions"]:
                raise HTTPException(409, STALE)
            if (not bulk or grouped) and action not in item["actions"]:
                raise HTTPException(409, STALE)
            entry.read_at = now
            if action in {"read", "dismiss", "clear", "reply", "cancel", "resolve"}:
                # Suppress a waiting banner after explicit consumption. Delivery alone does not imply read.
                job = db.get(AssistantCommand, run) if run else None
                if job and job.finished_at and not job.delivered_at:
                    job.delivered_at = now
            if action == "check_status":
                job = db.get(AssistantCommand, run, with_for_update=True)
                if job:
                    found = command_receipts._reconcile(db, job)
                    if not found and not job.request.get("effect_count"):
                        job.error = "No saved changes found for this request. Review it before retrying."
                    elif job.status == "interrupted":
                        job.error = (
                            "Save status uncertain. Check the current planner before making another change."
                        )
            if action == "retry_all":
                _continue(db, entry, item, "retry", None, uuid4(), protocol, installation)
            if action == "use_provider":
                if not next_id or message != providers.chat_provider() or message == "phone":
                    raise HTTPException(409, STALE)
                _continue(db, entry, item, action, None, next_id, protocol, installation)
            if action in {"clear", "dismiss", "resolve", "cancel_all"}:
                entry.dismissed_at = now
            if action == "edit":
                command_receipts.edit_queued(db, run, message)
                entry.state = None
            if action == "cancel_group":
                command_receipts.stop_jobs(db, item["dependants"])
                entry.dismissed_at = now
            if action in {"reply", "cancel", "retry", "revise"}:
                if not next_id or (action in {"reply", "revise"} and not (message or "").strip()):
                    raise HTTPException(422, "Enter a reply and a fresh command ID.")
                if providers.chat_provider() == "phone":
                    raise HTTPException(409, "Continue on the connected phone.")
                _continue(db, entry, item, action, message, next_id, protocol, installation)
            cursor.version += 1
        if action == "stop_all":
            command_receipts.stop_jobs(db, [items[str(ref.id)][0].run_id for ref in refs])
        db.commit()
    # Domain and cancellation handlers acquire their own locks and revalidate the exact run.
    if action == "stop":
        command_receipts.request_stop(run)
    elif action in {"apply_group", "dismiss_group"}:
        assistant_groups.decide(run, protocol, dismiss=action == "dismiss_group")
    elif action == "undo_selected":
        assistant_groups.undo_selected(run, set((message or "").split(",")), protocol)
    elif action == "undo":
        if item["source"] == "quick":
            from app.services.quick_tracking import undo_habit

            undo_habit(run)
        else:
            from app.services.assistant_reviews import undo_run

            undo_run(run, protocol)


def _continue(db, entry, item, action, message, next_id, protocol, installation):
    from app.api.routes.assistant import OFFERED, MessageRequest, message_context

    prior = db.get(AssistantCommand, entry.run_id)
    attempt = command_receipts._attempt(db, entry.run_id)
    thread = db.get(AssistantConversation, item["conversation_id"], with_for_update=True)
    if (
        not thread
        or thread.closed_at
        or (prior and action != "use_provider" and prior.request["provider"] != providers.chat_provider())
    ):
        raise HTTPException(409, STALE)
    old = prior.request["body"] if prior else {}
    inputs = (attempt.context_inputs or {}) if attempt else {}
    screen = old.get("screen") or (inputs.get("question_origin") or {}).get("screen")
    ambient = thread.surface == "ambient"
    if ambient and not screen:
        turn = db.get(AssistantAmbientTurn, entry.run_id)
        screen = turn.screen if turn else None
        if not screen:
            raise HTTPException(409, STALE)
    caps = list(old.get("capabilities") or OFFERED)
    caps = [c for c in caps if c not in {"ambient_v1", "internal_v1"}] + [
        "ambient_v1" if ambient else "internal_v1"
    ]
    retry = action in {"retry", "revise", "use_provider"}
    if retry and item["status"] == "expired" and screen and screen.get("date"):
        zone = ZoneInfo(reporting_settings(db, get_settings()).app_timezone)
        screen = {**screen, "date": utc_now().astimezone(zone).date().isoformat()}
    text = (
        item["title"]
        if action in {"retry", "use_provider"}
        else "Cancel request"
        if action == "cancel"
        else message.strip()
    )
    request = MessageRequest(
        run_id=next_id,
        message=text,
        screen=screen,
        capabilities=caps,
        reply_to=None if retry else entry.run_id,
        background_v1=True,
        silent=old.get("silent", False),
        tracking_mode="confirm",
        continue_day_scheduling=action == "reply"
        and ambient
        and "day_actions_v1" in caps
        and (screen or {}).get("page") == "day"
        and old.get("tracking_mode") == "review_later",
    )
    message_context(request)
    replacement = command_receipts.insert(
        db,
        str(next_id),
        thread.id,
        request.model_dump(mode="json"),
        protocol,
        expected=entry.run_id,
        installation=installation,
    )
    if action in {"retry", "revise", "use_provider"}:
        replacement.request = {**replacement.request, "allowed": []}
