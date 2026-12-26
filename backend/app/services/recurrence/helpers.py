from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.models.battle_plan import RecurrenceMode, RecurringChecklistItem, RecurringTemplate, Task, TaskStatus
from app.models.task_type import TaskType


def _load_template(db: Session, template_id: int) -> RecurringTemplate:
    row = db.execute(
        select(RecurringTemplate)
        .where(RecurringTemplate.id == template_id)
        .options(
            selectinload(RecurringTemplate.task_type),
            selectinload(RecurringTemplate.checklist_items),
            selectinload(RecurringTemplate.preplanning_slots),
        )
    ).scalar_one_or_none()
    if row is None:
        raise ValueError("Recurring template not found")
    return row


def _validate_refs(db: Session, task_type_id: int | None) -> None:
    if task_type_id is not None and db.get(TaskType, task_type_id) is None:
        raise ValueError("Task type not found")


def _aligned(old: list, new: list, same) -> list[tuple[int, int]]:
    """Pair unchanged lines through the smallest line edit, keeping the most lines, then the earliest."""

    # Each cell holds (edits, -unchanged lines) for turning old[i:] into new[j:].
    rows, columns = len(old), len(new)
    cost = [[(0, 0)] * (columns + 1) for _ in range(rows + 1)]

    def step(i: int, j: int) -> tuple[int, int]:
        edits, kept = cost[i + 1][j + 1]
        return (edits, kept - 1) if same(i, j) else (edits + 1, kept)

    for i in range(rows, -1, -1):
        for j in range(columns, -1, -1):
            options = []
            if i < rows and j < columns:
                options.append(step(i, j))
            if i < rows:
                options.append((cost[i + 1][j][0] + 1, cost[i + 1][j][1]))
            if j < columns:
                options.append((cost[i][j + 1][0] + 1, cost[i][j + 1][1]))
            if options:
                cost[i][j] = min(options)
    pairs, i, j = [], 0, 0
    while i < rows and j < columns:
        if cost[i][j] == step(i, j):
            if same(i, j):
                pairs.append((i, j))
            i, j = i + 1, j + 1
        elif cost[i][j] == (cost[i + 1][j][0] + 1, cost[i + 1][j][1]):
            i += 1
        else:
            j += 1
    return pairs


def _checklist_assignment(row: RecurringTemplate, titles: list[str]):
    """Reconcile the checklist with edited titles, keeping each Checklist Item's identity.

    Clients edit a checklist as plain lines, so identity is inferred: a title that is
    still present keeps its item wherever it moved, and an edited line left in the same
    place is a rename. Equal titles keep their order. When the number of equal titles
    changes, the surrounding lines decide which of them remain. Other old items are
    deleted; other new lines are new items, which follow the series' habit switch
    (CONTEXT.md, Habit).
    """

    cleaned = [title.strip() for title in titles if title.strip()]
    items = sorted(row.checklist_items, key=lambda item: (item.position, item.id or 0))
    old = [item.title.strip() for item in items]
    matched: dict[int, int] = {}  # New line to old item.

    def groups(key):
        lines: dict[str, tuple[list[int], list[int]]] = {}
        taken = set(matched.values())
        for i, title in enumerate(old):
            if i not in taken:
                lines.setdefault(key(title), ([], []))[0].append(i)
        for j, title in enumerate(cleaned):
            if j not in matched:
                lines.setdefault(key(title), ([], []))[1].append(j)
        return [group for group in lines.values() if all(group)]

    # Titles differing only in case are distinct lines first and equal lines second.
    for key in (str, str.casefold):
        for before, after in groups(key):
            if len(before) == len(after):
                matched.update(zip(after, before))
    if groups(str.casefold):
        taken = set(matched.values())

        def same(i: int, j: int) -> bool:
            if i in taken or j in matched:
                return matched.get(j) == i
            return old[i].casefold() == cleaned[j].casefold()

        # Collect every pair before updating, because same() reads matched.
        pairs = _aligned(old, cleaned, same)
        matched.update((j, i) for i, j in pairs)
        for before, after in groups(str.casefold):
            matched.update(zip(after, before))
    assigned: list[RecurringChecklistItem | None] = [
        items[matched[j]] if j in matched else None for j in range(len(cleaned))
    ]
    taken = set(matched.values())
    unused = [item for i, item in enumerate(items) if i not in taken]
    for index in range(len(cleaned)):
        match = next((item for item in unused if item.position == index), None)
        if assigned[index] is None and match is not None:
            assigned[index] = match
            unused.remove(match)
    return cleaned, assigned, unused


def _replace_checklist(db: Session, row: RecurringTemplate, titles: list[str]) -> None:
    cleaned, assigned, unused = _checklist_assignment(row, titles)
    for item in unused:
        # Deleting an item ends its Habit; its Subtasks keep their titles but lose the link.
        row.checklist_items.remove(item)
    for position, title in enumerate(cleaned):
        item = assigned[position]
        if item is None:
            row.checklist_items.append(
                RecurringChecklistItem(title=title, position=position, track_as_habit=row.track_as_habit)
            )
        else:
            item.title = title
            item.position = position
    db.flush()


def _next_position(db: Session, status: TaskStatus = TaskStatus.open) -> int:
    maximum = db.execute(
        select(func.max(Task.position)).where(Task.parent_id.is_(None), Task.status == status)
    ).scalar_one_or_none()
    return (maximum or 0) + 1


def _task_kwargs(template: RecurringTemplate, window) -> dict:
    return {
        "task_type_id": template.task_type_id,
        "title": template.title,
        "description": template.description,
        "status": TaskStatus.open,
        "urgency": template.urgency,
        "importance": template.importance,
        "deadline_date": window.end,
        "recurring_template_id": template.id,
        "occurrence_key": window.key,
        "quota_period_start": window.start if template.mode == RecurrenceMode.quota else None,
        "quota_period_end": window.end if template.mode == RecurrenceMode.quota else None,
        "recurrence_overrides_json": "[]",
    }
