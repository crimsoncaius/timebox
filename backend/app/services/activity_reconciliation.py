"""Deterministic range reconciliation for the gated activity journal.

Action timestamps are already calibrated by the author. Arrival cursors select
what an author knew, but never choose a winner. Empty paint is durable stop/delete
intent, not the absence of a row. Replay retains it just like occupied time.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json

from sqlalchemy import select

from app.models.activity import ActivityOperation, PlannedRecordingUndo
from app.models.battle_plan import Task
from app.models.task_type import TaskType
from app.models.time_block import BlockLane, TimeBlock
from app.schemas.time_block import ActualBlockRead
from app.services import actual_block_service as actuals
from app.services.task_type_service import resolve_task_type_id

INF = dt.datetime.max.replace(tzinfo=dt.UTC)
ASSISTANT_ONLINE_DEVICE = "assistant-online"


def instant(value):
    if isinstance(value, str):
        value = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    return value.replace(tzinfo=dt.UTC) if value.tzinfo is None else value.astimezone(dt.UTC)


def stamp(value):
    return instant(value).isoformat()


def order(operation):
    # Evaluate a live Quick guard at its local save, so it can see all
    # decisions made while waiting, even when they arrive out of order.
    saved = operation.envelope.get("quick_journaled_at") or operation.envelope["action_at"]
    return (instant(saved), operation.device_id, operation.sequence, operation.operation_id)


def paint(pieces, start, end, data, owner):
    result = []
    for piece in pieces:
        a, b = instant(piece["start"]), instant(piece["end"]) if piece["end"] else INF
        if a >= end or b <= start:
            result.append(piece)
        else:
            if a < start:
                result.append({**piece, "end": stamp(start)})
            if b > end:
                result.append({**piece, "start": stamp(end)})
    result.append({"start": stamp(start), "end": None if end == INF else stamp(end),
                   "data": data, "owner": owner})
    return sorted(result, key=lambda p: p["start"])


def scope_digest(pieces, start, end=None):
    """Include owners and metadata, but not time elapsed on an open interval."""
    start, end = instant(start), instant(end) if end else INF
    scoped = []
    for p in pieces:
        a, b = instant(p["start"]), instant(p["end"]) if p["end"] else INF
        if a < end and b > start:
            scoped.append({**p, "start": stamp(max(a, start)), "end": stamp(min(b, end)) if min(b, end) < INF else None})
    return hashlib.sha256(json.dumps(scoped, sort_keys=True).encode()).hexdigest()


def occupied(pieces, start, end):
    return any(p["data"] and instant(p["start"]) < end and (instant(p["end"]) if p["end"] else INF) > start
               for p in pieces)


def _guard_matches(pieces, guard):
    return scope_digest(pieces, guard["start"], guard.get("end")) == guard["digest"]


def _quick_changed(pieces, owners, start, guard, authored):
    """An unseen decision made while Quick was interpreting owns the overlap.

    Some clients journal at reply time. Compare both requests by submission
    time, including the empty ranges left by a Stop. Later journal entries
    still reconcile normally against work already saved offline.
    """
    submitted = (instant(guard["submitted_at"]), *authored[1:])
    if submitted == authored:
        return False
    for part in pieces:
        if part["end"] and instant(part["end"]) <= start:
            continue
        owner = owners.get(part["owner"])
        if not owner or owner.cursor <= guard["cursor"]:
            continue
        other = owner.intent.get("quick_guard")
        made = instant(other["submitted_at"] if other else owner.envelope["action_at"])
        if (made, owner.device_id, owner.sequence, owner.operation_id) > submitted:
            return True
    return False


def replay(baseline, operations, invalid_undos=None, *, visible=None, on_valid_guard=None, repair_guard=None):
    def valid(op, key):
        if key == "ended_guard":
            # The first paint clears the observed record. A delayed action
            # can change either edge outside the destination's digest.
            original = op.intent["ranges"][0]
            if not any(p["owner"] == op.intent[key]["owner"] and p["start"] == original["start"]
                       and p["end"] == original["end"] and p["data"] for p in pieces):
                return False
        # Check a note's inherited scope at the correction's original turn.
        # A subsequent Stop or Switch must still precede the note.
        if key == "correction_guard" and op.operation_id in note_guards:
            op, key = note_guards[op.operation_id], "current_note_owner_guard"
        if not _guard_matches(pieces, op.intent[key]):
            return repair_guard is not None and repair_guard(op, pieces, key)
        if on_valid_guard:
            on_valid_guard(op, pieces, key)
        return True

    pieces = baseline
    ordered = []
    note_guards = {}
    for op in operations:
        if not op.intent:
            continue
        # A queued Stop can have seen the corrected start before the note
        # that confirmed it. Keep that proof without replaying the later text.
        if "current_note_owner_guard" in op.intent:
            note_guards[op.intent["current_note_owner"]] = op
        if visible is None or visible(op):
            ordered.append(op)
    ordered.sort(key=order)
    owners = {op.operation_id: op for op in ordered}
    for operation in ordered:
        key = next((key for key in ("undo_guard", "correction_guard", "ended_guard")
                    if key in operation.intent), None)
        vacant = operation.intent.get("quick_add_guard")
        quick = operation.intent.get("quick_guard")
        # A late Switch or start correction can sort before a recovered Stop.
        # Never paint a gap over a different open piece, even with the same ID.
        stop_owner = operation.intent.get("stop_owner")
        if (stop_owner and not any(p["data"] and p["end"] is None and p["owner"] == stop_owner
                                   and identity(p) == operation.envelope["target_id"] for p in pieces) or
                quick and _quick_changed(pieces, owners, instant(operation.effective_at), quick, order(operation)) or
                vacant and occupied(pieces, instant(vacant["start"]), instant(vacant["end"])) or
                key and not valid(operation, key)):
            if invalid_undos is not None:
                invalid_undos.add(operation.operation_id)
            continue
        for part in operation.intent["ranges"]:
            if owner := operation.intent.get("current_note_owner") or operation.intent.get("ended_note_owner"):
                # A delayed change can sort before this note. Even with the
                # same owner and start, a Switch can have shortened the Block.
                current = next((p for p in pieces if p["owner"] == owner and p["start"] == part["start"]
                                and p["end"] == part["end"] and p["data"]), None)
                if current is None:
                    if invalid_undos is not None:
                        invalid_undos.add(operation.operation_id)
                    break
                data = {**current["data"], "note": part["data"]["note"],
                        "updated_at": part["data"]["updated_at"]}
                updated = {**current, "data": data, "owner": operation.operation_id}
                pieces = [updated if p is current else p for p in pieces]
                continue
            pieces = paint(pieces, instant(part["start"]), instant(part["end"]) if part["end"] else INF,
                           part["data"], operation.operation_id)

    if on_valid_guard or repair_guard:
        # An Undo still in an outbox must match the entire current scope.
        # Only the final owner can have an unchanged open-ended scope.
        for op in ordered:
            saved = op.intent and op.intent.get("switch_undo")
            if saved and op.outcome == "applied" and (
                saved.get("end") or pieces and pieces[-1]["owner"] == op.operation_id
            ):
                valid(op, "switch_undo")
    return pieces


def identity(piece):
    data = piece["data"]
    if piece["start"] == data["origin_start"]:
        return data["id"]
    return stable_id(data["source"] + ":" + piece["start"])


def _activity_source(data, key):
    if data["source"].startswith("baseline:") and key == data["id"]:
        return data.get("activity_source")
    return data["source"]


def stable_id(key):
    # Positive 31-bit IDs are supported by both native Int and existing APIs.
    # A collision aborts admission instead of silently merging identities.
    return 1_000_000 + int.from_bytes(hashlib.sha256(key.encode()).digest()[:4], "big") % 2_000_000_000


def initialize(db, state):
    if state.reconciliation is not None:
        if not state.reconciliation.get("merge_guards_checked"):
            _repair_merge_guards(db, state)
        if not state.reconciliation.get("task_links_checked"):
            _repair_task_links(db, state)
        return
    baseline = []
    for row in db.scalars(select(TimeBlock).where(TimeBlock.lane == BlockLane.actual)):
        data = ActualBlockRead.model_validate(row).model_dump(mode="json")
        data.update(source=f"baseline:{row.id}", origin_start=stamp(row.start_at), activity_source=row.activity_source)
        baseline.append({"start": stamp(row.start_at), "end": stamp(row.end_at) if row.end_at else None,
                         "data": data, "owner": f"baseline:{row.id}"})
    state.reconciliation = {"baseline": baseline, "cursor": state.cursor, "tombstones": [], "provenance": {},
                            "task_links_checked": True, "merge_guards_checked": True}


def _retained_corrections(db, state, operations, saved_record, matches):
    """Find the operation that still needs each superseded start correction."""
    candidates = {op.operation_id for op in operations if op.outcome == "superseded"
                  and op.intent and "correction_guard" in op.intent}
    if not candidates:
        return {}
    by_id = {op.operation_id: op for op in operations}
    previous = {}
    notes = {}

    def before_notes(owner):
        # Each note in the preview matched its exact open owner. A complete
        # range edit breaks the chain, even if it kept the same ID and start.
        while (note := by_id.get(owner)) and (parent := note.intent.get("current_note_owner")):
            owner = parent
            if owner in candidates:
                notes[owner] = note
        return owner

    # Preview with the original guards, without changing any saved intent.
    def preview(op, pieces, key):
        if (op.outcome != "applied" and op.operation_id not in candidates) or not matches(op, pieces, key):
            return False
        # A second correction's exact digest proves which first correction it
        # observed. It can only replay if that same version precedes it.
        if key == "correction_guard" and pieces:
            previous[op.operation_id] = before_notes(pieces[-1]["owner"])
        return True

    projected = replay(state.reconciliation["baseline"], operations, repair_guard=preview)
    owners = {part["owner"] for part in projected}
    # A later edit can replace the record yet leave the correction's gap.
    gaps = [part for part in projected if not part["data"] and part["owner"] in candidates]
    if gaps:
        recorded = db.execute(select(TimeBlock.start_at, TimeBlock.end_at).where(
            TimeBlock.lane == BlockLane.actual, TimeBlock.start_at.is_not(None))).all()
        for gap in gaps:
            start, end = instant(gap["start"]), instant(gap["end"]) if gap["end"] else INF
            if any(instant(a) < end and (b is None or instant(b) > start) for a, b in recorded):
                candidates.discard(gap["owner"])

    confirmed = set()
    dependencies = set()
    for part in projected:
        if not part["data"]:
            continue
        key = identity(part)
        row = saved_record(part["data"])
        if row is None or key != row.id:
            continue
        values = _record_values(part, key)
        values["updated_at"] = instant(row.updated_at)
        if not state.reconciliation.get("task_links_checked") and row.task_id is None:
            # The following Task-link repair handles old ON DELETE SET NULLs.
            values["task_id"] = None
        if _record_matches(row, values):
            confirmed.add((key, part["data"]["source"], part["start"]))
            dependencies.add(before_notes(part["owner"]))

    retained = {}
    # The final correction may still be applied even though it superseded
    # the other device's corrected start. Follow its verified predecessors.
    chain = candidates | {key for key in previous if by_id[key].outcome == "applied"}
    for owner in (owners | dependencies) & chain:
        corrected = by_id[owner].intent["ranges"][-1]
        if (identity(corrected), corrected["data"]["source"], corrected["start"]) not in confirmed:
            continue
        while owner in chain and owner not in retained:
            if owner in candidates:
                op = by_id[owner]
                if not any(replacements(op, op.intent["ranges"], projected, by_id)):
                    break
                retained[owner] = op if owner in owners else notes.get(owner, op)
            owner = previous.get(owner)
    return retained


def _repair_merge_guards(db, state):
    """Older merges remapped ranges but left the pre-merge digests in place."""
    retired = db.execute(select(TaskType.id, TaskType.merged_into_id, TaskType.updated_at).where(
        TaskType.is_merged.is_(True), TaskType.merged_into_id.is_not(None))).all()
    aliases = {row.id: row.merged_into_id for row in retired}
    if aliases:
        operations = list(db.scalars(select(ActivityOperation)))
        captured = {op.operation_id: op.envelope.get("task_type_id") for op in operations}

        def original(part):
            data = part["data"]
            if data:
                old = (captured.get(part["owner"]) or captured.get(data["source"])
                       or (data.get("task_type") or {}).get("id"))
                if aliases.get(old) == data["task_type_id"]:
                    return {**part, "data": {**data, "task_type_id": old}}
            return part

        def matches(op, pieces, key):
            # Only the captured classification may differ. Require the exact old
            # digest, including all owners, times, gaps, links and metadata.
            return _guard_matches(map(original, pieces), op.intent[key])

        stamps = {(row.merged_into_id, row.updated_at) for row in retired}
        rows = {row.id: row for row in db.scalars(select(TimeBlock).where(
            TimeBlock.lane == BlockLane.actual, TimeBlock.start_at.is_not(None),
            TimeBlock.task_type_id.in_(set(aliases.values()))))}

        def saved_record(data):
            # Older merges stamped the retired type and affected rows together.
            row = rows.get(data["id"])
            if row is None or row.task_type_id != data["task_type_id"]:
                return None
            if (row.task_type_id, row.updated_at) in stamps:
                return row
            # A later legacy Task deletion can also have stamped the same row.
            if (not state.reconciliation.get("task_links_checked") and data.get("task_id") and row.task_id is None
                    and row.activity_source == _activity_source(data, row.id)
                    and instant(row.start_at) == instant(data["origin_start"])):
                return row
            return None

        retained = _retained_corrections(db, state, operations, saved_record, matches)
        repaired = False

        def repair(op, pieces, key):
            nonlocal repaired
            dependent = retained.get(op.operation_id) if key == "correction_guard" else None
            if op.outcome != "applied" and dependent is None:
                return False
            if not matches(op, pieces, key):
                return False
            guard = op.intent[key]
            digest = scope_digest(pieces, guard["start"], guard.get("end"))
            if dependent is not None and dependent is not op:
                # Keep a fully displaced correction's own guard unchanged.
                # Its confirmed note carries the scope for that dependency.
                op, key = dependent, "current_note_owner_guard"
            op.intent = {**op.intent, key: {**guard, "digest": digest}}
            repaired = True
            return True

        replay(state.reconciliation["baseline"], operations, repair_guard=repair)

        def keep_timestamp(data):
            row = saved_record(data)
            return {**data, "updated_at": stamp(row.updated_at)} if row else data

        if (rows and rewrite_references(db, state, operations, keep_timestamp)) or repaired:
            state.cursor += 1
    state.reconciliation = {**state.reconciliation, "merge_guards_checked": True}


def _repair_task_links(db, state):
    """Once, under the journal lock, reconcile deletions made by older servers."""
    operations = list(db.scalars(select(ActivityOperation)))
    existing = set(db.scalars(select(Task.id)))
    detached = {
        (row.id, row.activity_source)
        for row in db.execute(select(TimeBlock.id, TimeBlock.activity_source).where(
            TimeBlock.lane == BlockLane.actual, TimeBlock.task_id.is_(None)))
    }
    # A reused ID still exists. Match the saved, detached record to the exact
    # version replay would restore, leaving genuine new links alone.
    stale_versions = set()
    if existing and detached:
        for part in replay(state.reconciliation["baseline"], operations):
            data = part["data"]
            if data and data.get("task_id") in existing:
                key = identity(part)
                if (key, _activity_source(data, key)) in detached:
                    stale_versions.add((data["source"], data["task_id"], data["updated_at"]))

    def stale(data):
        task_id = data.get("task_id")
        return task_id is not None and (
            task_id not in existing or (data["source"], task_id, data["updated_at"]) in stale_versions
        )

    _detach_task_links(db, state, operations, stale)
    state.reconciliation = {**state.reconciliation, "task_links_checked": True}


def detach_tasks(db, state, task_ids):
    """Mirror ON DELETE SET NULL in replay and Undo, never in original receipts."""
    if not task_ids:
        return
    if state.reconciliation:
        # Deletion may be the first write after an older merge. Check the
        # captured scope while its original Task links are still available.
        initialize(db, state)
    operations = list(db.scalars(select(ActivityOperation))) if state.reconciliation else []
    _detach_task_links(db, state, operations, lambda data: data.get("task_id") in task_ids)


def _detach_task_links(db, state, operations, matches):
    def detached(data):
        if matches(data):
            data = {**data, "task_id": None}
            if "task" in data:
                data["task"] = None
        return data

    if rewrite_references(db, state, operations, detached):
        state.cursor += 1


def rewrite_references(db, state, operations, rewrite):
    """Change saved Block references without changing which journal actions take effect."""
    def rewritten(ranges):
        return [{**part, "data": rewrite(part["data"])} if part["data"] else part for part in ranges]

    changed = False
    for undo in db.scalars(select(PlannedRecordingUndo)):
        restore = rewritten(undo.payload["restore"])
        if restore != undo.payload["restore"]:
            undo.payload = {**undo.payload, "restore": restore}
            changed = True

    baseline = state.reconciliation["baseline"] if state and state.reconciliation else []
    updated = rewritten(baseline)
    edits = {}
    for op in operations:
        if not op.intent:
            continue
        intent = {**op.intent, "ranges": rewritten(op.intent["ranges"])}
        if undo := intent.get("switch_undo"):
            intent["switch_undo"] = {**undo, "ranges": rewritten(undo["ranges"])}
        if intent != op.intent:
            edits[op] = intent
    if not changed and not edits and updated == baseline:
        return False

    # Validate against the original timeline before installing any edits.
    def rebase(operation, pieces, key):
        guard = operation.intent[key]
        digest = scope_digest(rewritten(pieces), guard["start"], guard.get("end"))
        if digest != guard["digest"]:
            intent = edits.setdefault(operation, dict(operation.intent))
            intent[key] = {**intent[key], "digest": digest}

    replay(baseline, operations, on_valid_guard=rebase)
    if updated != baseline:
        state.reconciliation = {**state.reconciliation, "baseline": updated}
    for op, intent in edits.items():
        op.intent = intent
    return True


def boundary_intent(db, state, body, operations, known, at, timezone):
    from app.services.history_tracking import confirmed_proposal

    proposal = confirmed_proposal(db, body)
    if (not proposal or proposal["action"] != "move_boundary" or instant(proposal["at"]) != at
            or proposal["target"]["id"] != body.target_id or body.effective.end is not None
            or proposal["reporting_timezone"] != timezone or instant(proposal["expires_at"]) <= dt.datetime.now(dt.UTC)
            or body.base_cursor != state.cursor
            or any(op.envelope.get("assistant_proposal_id") == body.assistant_proposal_id for op in operations)):
        raise ValueError("Boundary proposal is missing, stale, already used or does not match")
    records = {identity(part): part for part in known if part["data"]}
    pair = []
    for target in (proposal["target"], proposal["next_target"]):
        part = records.get(target["id"])
        if (not part or not part["end"] or instant(part["start"]) != instant(target["start_at"])
                or instant(part["end"]) != instant(target["end_at"]) or part["data"].get("name") != target["name"]
                or part["data"]["task_type_id"] != target["task_type"]["id"]
                or part["data"].get("task_id") != (target["task"] or {}).get("id")):
            raise ValueError("An activity changed since the proposal. Refresh and try again.")
        pair.append(part)
    left, right = pair
    start, end = left["start"], right["end"]
    if (left["end"] != right["start"] or not instant(start) < at < instant(end) <= dt.datetime.now(dt.UTC)
            or at == instant(right["start"])):
        raise ValueError("The boundary must move inside two consecutive ended activities")
    ranges = []
    for part, begin, finish in ((left, start, stamp(at)), (right, stamp(at), end)):
        data = dict(part["data"], id=identity(part), origin_start=begin, updated_at=stamp(body.action_at))
        ranges.append(dict(start=begin, end=finish, data=data))
    return {"ranges": ranges, "undo_guard": dict(start=start, end=end, digest=scope_digest(known, start, end))}


def _explicit_type_choice(db, body, target, data):
    """Reference the planner's receipt or named operation without copying private text."""
    from app.services.task_type_inference import agent
    from app.services.task_type_service import UNSPECIFIED_TASK_TYPE

    if (body.quick_tracking_id or body.assistant_proposal_id or body.device_id == ASSISTANT_ONLINE_DEVICE
            or agent(db) or db.info.get("tracking_capture") or not (body.task_type_id or body.task_type_path)):
        return None
    chosen = data["task_type_id"]
    previous = None
    if body.kind == "edit":
        previous = target["data"]["task_type_id"]
        if previous == chosen or data.get("task_id") != target["data"].get("task_id"):
            return None
    elif not body.name or not body.name.strip() or data.get("task_id") or data.get("planned_block_id"):
        return None
    if db.get(TaskType, chosen).name == UNSPECIFIED_TASK_TYPE:
        return None
    return {"kind": "correction" if previous is not None else "selection", "source": data["source"],
            "previous_id": previous, "chosen_id": chosen}


def prepare(db, state, body, operations, timezone="UTC", *, quick_guard=None):
    if body.base_cursor > state.cursor:
        raise ValueError("Observed revision is ahead of the server")
    if body.stop_if_unchanged and body.base_cursor < state.reconciliation["cursor"]:
        raise ValueError("Cannot verify the Current Activity before the first saved revision.")
    # Delivery may reorder a device's outbox. Validate against both neighbors,
    # without rejecting a lower sequence merely because it arrived later.
    for op in operations:
        if op.device_id == body.device_id:
            if op.sequence == body.sequence:
                raise ValueError("Device sequence already used")
            if (op.sequence < body.sequence and instant(op.envelope["action_at"]) > body.action_at) or (
                    op.sequence > body.sequence and instant(op.envelope["action_at"]) < body.action_at):
                raise ValueError("Device action order must be nondecreasing")
    if body.predecessor_id:
        predecessor = next((op for op in operations if op.operation_id == str(body.predecessor_id)), None)
        if predecessor and (predecessor.device_id != body.device_id or predecessor.sequence >= body.sequence):
            raise ValueError("Predecessor must be an earlier action from this installation")
    start = body.effective.at
    if body.effective.mode == "server_now":
        start = dt.datetime.now(dt.UTC)
    if start is None:
        raise ValueError("An explicit effective instant is required")
    start = instant(start)
    if start > dt.datetime.now(dt.UTC) + dt.timedelta(seconds=5):
        raise ValueError("Activity instant is in the future; check the device clock")

    def observed(op):
        return op.cursor <= body.base_cursor or (
            not body.current_note_only and not body.stop_if_unchanged
            and op.device_id == body.device_id and op.sequence < body.sequence
        )

    known = replay(state.reconciliation["baseline"], operations, visible=observed)
    if body.kind == "move_boundary":
        return boundary_intent(db, state, body, operations, known, start, timezone), start
    if body.kind == "undo_switch":
        if body.effective.mode != "instant" or body.effective.end is not None or start > body.action_at:
            raise ValueError("Undo requires an explicit action instant")
        original = next((op for op in operations if op.operation_id == str(body.undo_operation_id)), None)
        saved = original.intent.get("switch_undo") if original and original.intent else None
        if not saved or original.device_id != body.device_id or original.sequence >= body.sequence:
            raise ValueError("Undo is no longer available for this activity switch")
        if any(op.device_id == body.device_id and original.sequence < op.sequence < body.sequence and
               (op.envelope.get("kind") in {"start", "switch", "stop", "undo_switch"} or op.envelope.get("quick_tracking_id"))
               for op in operations):
            raise ValueError("Only the latest activity switch can be undone")
        actual = replay(state.reconciliation["baseline"], operations)
        if original.outcome == "superseded" or not _guard_matches(actual, saved):
            raise ValueError("Undo is unavailable because the affected activity changed")
        # References may have been removed outside the activity journal.
        for part in saved["ranges"]:
            data = part["data"]
            if data and (db.get(TaskType, data["task_type_id"]) is None or
                         (data.get("task_id") and db.get(Task, data["task_id"]) is None) or
                         (data.get("planned_block_id") and db.get(TimeBlock, data["planned_block_id"]) is None)):
                raise ValueError("Undo is unavailable because a referenced item was removed")
            # Task eligibility can change without changing the journal. Check it
            # only when admitting a request to resume a running Actual Block.
            if data and part["end"] is None and data.get("task_id") is not None:
                actuals.validate_item(db, data["task_type_id"], data["task_id"], for_update=True)
        return {"ranges": saved["ranges"],
                "undo_guard": {k: saved[k] for k in ("start", "end", "digest") if k in saved}}, start
    target = next((p for p in known if p["data"] and identity(p) == body.target_id), None)
    if body.target_source is not None:
        target = next((p for p in known if p["data"] and p["data"]["source"] == body.target_source and instant(p["start"]) == body.target_start_at), None)
    if body.current_note_only and (not target or target["end"] is not None or identity(target) != body.target_id or
            instant(target["start"]) != start or target["data"].get("task_id") is not None):
        raise ValueError("The Current Activity changed. Reopen its notes to edit.")
    historical = body.kind in {"add", "edit", "delete"}
    ended_guard = None
    if historical:
        running_edit = body.kind == "edit" and target is not None and target["end"] is None and body.effective.end is None
        if body.quick_tracking_id and body.kind == "edit" and (not running_edit or start == instant(target["start"]) or
                resolve_task_type_id(db, body.task_type_id) != target["data"]["task_type_id"] or
                any(getattr(body, field) != target["data"].get(field) for field in ("name", "note", "task_id", "planned_block_id"))):
            raise ValueError("Quick start correction must preserve the observed Current Activity.")
        if body.effective.mode != "range" or (not running_edit and (body.effective.end is None or body.effective.end <= start)):
            raise ValueError("Historical commands require an explicit positive range")
        end = INF if running_edit else instant(body.effective.end)
        if not running_edit and end > dt.datetime.now(dt.UTC):
            raise ValueError("Historical time cannot end in the future")
        if expected := body.expected_recording:
            # Compare the exact observed piece and the proposed destination
            # under the journal lock. Removing a Task or plan can rewrite
            # even an older cursor's links without changing its timestamps.
            # Negative offline IDs resolve by source and start alone.
            if (not target or not target["end"] or expected.reporting_timezone != timezone or
                    (body.target_id >= 0 and identity(target) != body.target_id) or
                    instant(target["end"]) != expected.end_at or
                    target["data"].get("task_id") != expected.task_id or
                    target["data"].get("planned_block_id") != expected.planned_block_id or
                    instant(target["data"]["updated_at"]) != instant(expected.updated_at)):
                return None, None
            ended_guard = dict(owner=target["owner"], start=stamp(start), end=stamp(end),
                               digest=scope_digest(known, start, end))
            if body.base_cursor < state.cursor:
                latest = replay(state.reconciliation["baseline"], operations)
                if target not in latest or not _guard_matches(latest, ended_guard):
                    return None, None
        if body.quick_tracking_id and body.kind == "add" and occupied(replay(state.reconciliation["baseline"], operations), start, end):
            raise ValueError("Activity overlaps recorded time; correct it in Day")
        if body.kind in {"edit", "delete"} and not running_edit and (target is None or target["end"] is None):
            raise ValueError("Historical commands require a known ended Actual Block")
        if body.kind == "delete" and (start != instant(target["start"]) or end != instant(target["end"])):
            raise ValueError("Delete must name the complete observed target range")
        if body.kind != "delete":
            for p in known:
                if p["data"] and p is not target and start < (instant(p["end"]) if p["end"] else INF) and instant(p["start"]) < end:
                    raise ValueError("Activity overlaps known time; adjust the other record first")
    else:
        end = INF
        if body.effective.mode == "range" or body.effective.end is not None:
            raise ValueError("Tracking transitions require an instant")
        # Start and switch may take effect from an earlier instant, replacing recorded time from it onward.
        if body.effective.mode == "instant" and start > body.action_at:
            raise ValueError("Effective time must be within the current interval and action time")
        current = next((p for p in known if p["data"] and p["end"] is None), None)
        if not body.predecessor_id:
            if ((body.kind == "start") == (current is not None) and not (body.quick_tracking_id and body.kind == "stop")) or body.target_id != (identity(current) if current else None):
                raise ValueError("Transition does not match the observed activity")
        # The observed cursor proves this recording was already synced. Compare
        # the whole open piece under the admission lock, including owner and start.
        if body.stop_if_unchanged and (not current or start < instant(current["start"]) or
                current not in replay(state.reconciliation["baseline"], operations)):
            raise ValueError("The Current Activity changed. Review the saved Stop.")
        if body.kind != "switch" and not body.quick_tracking_id and current and start < instant(current["start"]):
            raise ValueError("Transition must follow the observed activity start")
        if body.kind == "stop" and not body.quick_tracking_id and any(p["data"] and p["end"] and start < instant(p["end"]) for p in known):
            raise ValueError("Activity instant overlaps known history")
        if quick_guard and quick_guard["cursor"] < state.cursor:
            # Check before resolving selections or creating a recording receipt.
            # Only actions ordered before this journal entry can be overwritten.
            authored = (body.quick_journaled_at or body.action_at, body.device_id, body.sequence, str(body.operation_id))
            prior = {op.operation_id: op for op in operations if op.intent and order(op) < authored}
            if any(op.cursor > quick_guard["cursor"] for op in prior.values()) and _quick_changed(
                replay(state.reconciliation["baseline"], operations, visible=lambda op: op.operation_id in prior),
                prior, start, quick_guard, authored,
            ):
                return None, None
    data = None
    if body.kind not in {"stop", "delete"}:
        data = dict(target["data"]) if target and body.kind == "edit" else {}
        type_id = resolve_task_type_id(db, body.task_type_id if body.task_type_id is not None else data.get("task_type_id"))
        from app.services.task_type_inference import agent
        if historical and agent(db) and not body.planned_block_id:
            if "task_type_id" in body.model_fields_set and body.task_type_id is None:
                from app.services.task_type_service import get_or_create_unspecified
                type_id = get_or_create_unspecified(db).id
            elif body.kind == "add" and body.task_id and type_id is None:
                from app.services.task_type_service import get_or_create_unspecified
                task = db.get(Task, body.task_id)
                if task is None:
                    raise ValueError("Task not found")
                type_id = task.task_type_id or get_or_create_unspecified(db).id
        if not historical:
            from app.services.activity_selection import resolve
            selected = resolve(db, body, start, timezone)
            data.update(selected)
            type_id, task_id = data["task_type_id"], data["task_id"]
        elif body.kind == "add":
            from app.services.task_type_inference import preview_id
            type_id = preview_id(db, body)
            type_id, task_id, planned_name = actuals.resolve_origin_item(
                db, task_type_id=type_id, task_id=body.task_id,
                planned_block_id=body.planned_block_id, retrospective_end=end)
            data.update(task_id=task_id, planned_block_id=body.planned_block_id, name=planned_name)
        else:
            type_id = type_id or actuals._get_or_create_unspecified_task_type(db).id
            task_id = body.task_id if "task_id" in body.model_fields_set else data.get("task_id")
            if data and (type_id != data.get("task_type_id") or task_id != data.get("task_id")):
                data["planned_block_id"] = None
            data["task_id"] = task_id
            if "planned_block_id" in body.model_fields_set:
                if body.planned_block_id is None:
                    data["planned_block_id"] = None
                elif running_edit:
                    # Counting the Current Activity toward a Planned Block keeps it continuous.
                    plan = db.get(TimeBlock, body.planned_block_id)
                    if plan is None or plan.lane != BlockLane.planned or (plan.task_type_id, plan.task_id) != (type_id, task_id):
                        raise ValueError("The Current Activity must match the Planned Block to count toward it")
                    data["planned_block_id"] = plan.id
                else:
                    raise ValueError("Explicit relinking is not enabled by this correction command")
        source = data.get("source", str(body.operation_id))
        # Corrections carry the original provenance through moves and splits.
        # Disjoint concurrent moves cannot both claim the same fragment ID.
        data.update(id=data.get("id", stable_id(source)), source=source, origin_start=data.get("origin_start", stamp(start)),
                    task_type_id=type_id, created_at=data.get("created_at", stamp(body.action_at)),
                    updated_at=stamp(body.action_at))
        for field in ("name", "note"):
            if historical and field in body.model_fields_set or field not in data:
                data[field] = getattr(body, field)
            if historical and field in body.clear_fields:
                data[field] = None
    ranges = [{"start": stamp(start), "end": None if end == INF else stamp(end), "data": data}]
    intent = {"ranges": ranges}
    if quick_guard:
        intent["quick_guard"] = quick_guard
    if body.stop_if_unchanged:
        intent["stop_owner"] = current["owner"]
    # Some clients send the full selection even for a Supporting Note. Compare
    # the resolved type and cleared fields before deciding whether time changed.
    note_only = (body.kind == "edit" and start == instant(target["start"])
                 and (running_edit or end == instant(target["end"]))
                 and ("note" in body.model_fields_set or "note" in body.clear_fields)
                 and all(data.get(k) == target["data"].get(k)
                         for k in ("name", "task_type_id", "task_id", "planned_block_id")))
    # An ended Block owns its note even after the linked Task leaves the active list.
    if body.kind == "edit" and (running_edit or not note_only or body.task_type_path is not None):
        actuals.validate_item(db, type_id, task_id, retrospective_end=None if running_edit else end,
                              allow_completed=not running_edit and task_id == target["data"].get("task_id"))
    if data and data.get("task_id") is not None:
        actuals.protect_task_occurrence(db, data["task_id"])
    if note_only:
        # A delayed timeline correction can invalidate a subsequent Undo.
        # Other changes (including a newer note) must always win over a
        # stale draft, regardless of either device's clock.
        latest = operations
        if running_edit and not body.current_note_only:
            authored = (body.action_at, body.device_id, body.sequence, str(body.operation_id))
            latest = [op for op in operations if not (
                (op.intent or {}).get("undo_guard") and order(op) > authored and op.cursor > body.base_cursor
            )]
        if not ended_guard and target not in replay(state.reconciliation["baseline"], latest):
            if not running_edit:
                raise ValueError("The Actual Block changed. Reopen it to edit the note.")
            raise ValueError("The Current Activity changed. Reopen its notes to edit.")
        intent["current_note_owner" if running_edit else "ended_note_owner"] = target["owner"]
    elif body.current_note_only:
        raise ValueError("Save only the Supporting Note of the observed Current Activity.")
    elif body.kind == "edit":
        ranges.insert(0, {"start": target["start"], "end": target["end"], "data": None})
    if ended_guard and not note_only:
        intent["ended_guard"] = ended_guard
        if data:
            # Unlike an unguarded range move, this can only replace its exact
            # original. Keep the same Block selected when Start changes.
            data.update(id=identity(target), origin_start=stamp(start))
    if data:
        choice = _explicit_type_choice(db, body, target, data)
        if choice:
            intent["type_choice"] = choice
    if body.quick_tracking_id and body.kind == "edit":
        # A running correction moves the whole observed block. Reuse its ID
        # only while replay still sees the same block and preceding gap.
        data.update(id=identity(target), origin_start=stamp(start))
        guard_start = min(target["start"], stamp(start))
        intent["correction_guard"] = {"start": guard_start, "digest": scope_digest(known, guard_start)}
    if body.quick_tracking_id and body.kind == "add":
        intent["quick_add_guard"] = {"start": stamp(start), "end": stamp(end)}
    if (body.kind in {"switch", "start"} or body.quick_tracking_id
            or (body.kind in {"stop", "edit", "add"} and body.device_id == ASSISTANT_ONLINE_DEVICE)):
        if historical:
            end = max(instant(part["end"]) if part["end"] else INF for part in ranges)
        restore_start = min(instant(part["start"]) for part in ranges)
        if end == INF:
            # Preserve the full identity of an Actual Block split by a transition.
            restore_start = min([restore_start, *(instant(p["start"]) for p in known
                                if p["data"] and (p["end"] is None or instant(p["end"]) > restore_start))])
        restore_end = stamp(end) if end != INF else None
        restore = [{"start": stamp(restore_start), "end": restore_end, "data": None}]
        restore += [{**p, "start": stamp(max(restore_start, instant(p["start"]))),
                     "end": stamp(min(end, instant(p["end"]) if p["end"] else INF))
                     if end != INF else p["end"]}
                    for p in known if instant(p["start"]) < end and
                    (p["end"] is None or instant(p["end"]) > restore_start)]
        after = known
        for part in ranges:
            after = paint(after, instant(part["start"]), instant(part["end"]) if part["end"] else INF,
                          part["data"], str(body.operation_id))
        intent["switch_undo"] = {"start": stamp(restore_start), "end": restore_end, "ranges": restore,
                                 "digest": scope_digest(after, restore_start, restore_end)}
    return intent, start


def _record_values(part, key):
    data = part["data"]
    return dict(lane=BlockLane.actual, start_at=instant(part["start"]),
                activity_source=_activity_source(data, key),
                end_at=instant(part["end"]) if part["end"] else None,
                **{k: data.get(k) for k in ("task_type_id", "task_id", "planned_block_id", "name", "note")},
                created_at=instant(data["created_at"]), updated_at=instant(data["updated_at"]))


def _record_matches(row, values):
    for field, value in values.items():
        stored = getattr(row, field)
        if (instant(stored) if isinstance(stored, dt.datetime) else stored) != value:
            return False
    return True


def materialize(db, state, operations):
    invalid_undos = set()
    pieces = replay(state.reconciliation["baseline"], operations, invalid_undos)
    by_id = {op.operation_id: op for op in operations}
    desired = {}
    provenance = {}
    for p in pieces:
        if p["data"] is None:
            continue
        data = p["data"]
        key = identity(p)
        if key in desired:
            raise ValueError("Activity fragment identity collision")
        desired[key] = _record_values(p, key)
        provenance[str(key)] = data["source"]
    existing = {row.id: row for row in db.scalars(select(TimeBlock).where(TimeBlock.lane == BlockLane.actual))}
    changed = set()
    for key, row in existing.items():
        values = desired.get(key)
        if values is None or not _record_matches(row, values):
            actuals.invalidate_record_actual_undo(db, key)
            db.delete(row)
            changed.add(key)
    # All conflicting ranges disappear inside the same transaction before insert;
    # untouched rows, including their metadata and identity, are never rewritten.
    db.flush()
    for key, values in desired.items():
        if key not in existing or key in changed:
            if db.get(TimeBlock, key) is not None:
                raise ValueError("Activity identity collides with an existing block")
            db.add(TimeBlock(id=key, **values))
    db.flush()
    # Include every possible retired fragment, even if delivery order meant it
    # was never briefly materialized. Tombstones themselves therefore converge.
    all_ranges = state.reconciliation["baseline"] + [p for op in operations if op.intent for p in op.intent["ranges"]]
    cuts = {p["end"] for p in all_ranges if p["end"]}
    removed = set()
    for p in all_ranges:
        if p["data"]:
            removed.add(p["data"]["id"])
            removed.add(identity(p))
            for cut in cuts:
                if instant(p["start"]) < instant(cut) < (instant(p["end"]) if p["end"] else INF):
                    removed.add(stable_id(p["data"]["source"] + ":" + cut))
    assistant_replacements = []
    for operation in operations:
        if not operation.intent:
            continue
        if operation.operation_id in invalid_undos:
            operation.outcome = "superseded"
            continue
        # Any replaced portion (including empty intent) is reported as superseded.
        # Compute the operation's footprint without its conditional replay guard:
        # that guard was already checked against the real timeline above.
        own = []
        for part in operation.intent["ranges"]:
            own = paint(own, instant(part["start"]), instant(part["end"]) if part["end"] else INF,
                        part["data"], operation.operation_id)
        operation.outcome = "applied"
        # Keep superseded for Undo. Silence the notice only if every winner
        # was an assistant that had already seen the original edit.
        assistant_only = True
        for winner in replacements(operation, own, pieces, by_id):
            operation.outcome = "superseded"
            assistant = (winner.device_id in {ASSISTANT_ONLINE_DEVICE, "timebox-mcp"}
                         or winner.device_id.startswith("assistant-review:"))
            if not assistant or winner.envelope.get("base_cursor", -1) < operation.cursor:
                assistant_only = False
                break
        if assistant_only and operation.outcome == "superseded":
            assistant_replacements.append(operation.operation_id)
    state.reconciliation = {**state.reconciliation, "tombstones": sorted(removed - desired.keys()),
                            "provenance": provenance, "assistant_replacements": sorted(assistant_replacements)}


def replacements(operation, own, pieces, by_id):
    for p in own:
        start, end = instant(p["start"]), instant(p["end"]) if p["end"] else INF
        for q in pieces:
            winner = by_id.get(q["owner"])
            if winner is None or winner.device_id == operation.device_id:
                continue
            if instant(q["start"]) < end and (not q["end"] or instant(q["end"]) > start):
                yield winner


def coverage(state, operations):
    if not state.reconciliation:
        return []
    by_id = {op.operation_id: op for op in operations}
    return [{"start": p["start"], "end": p["end"], "record_id": identity(p) if p["data"] else None,
             "order": [stamp(instant(by_id[p["owner"]].envelope["action_at"])),
                       by_id[p["owner"]].device_id, by_id[p["owner"]].sequence, p["owner"]]
             if p["owner"] in by_id else ["", "", 0, p["owner"]]}
            for p in replay(state.reconciliation["baseline"], operations)]
