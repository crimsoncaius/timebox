"""Record one planner command alongside its domain writes, never from a read."""

from contextlib import contextmanager
from copy import deepcopy

from sqlalchemy import event, select
from sqlalchemy.orm import Session

from app.core.time import utc_now
from app.models.assistant import AssistantTrackingReview, QuickTrackingFailure
from app.models.change_history import ChangeHistory, ChangeHistoryTask
from app.services.history_effects import HistoryEffects


class Capture:
    def __init__(self, db: Session, source: str, *, grouped: bool, label: str | None):
        self.source = source
        self.label = label
        self.effects = HistoryEffects()
        self.review = None
        event.listen(db, "before_flush", self.before_flush)
        event.listen(db, "after_flush_postexec", self.after_flush)
        self.savepoints = {}
        event.listen(db, "after_transaction_create", self.checkpoint)
        event.listen(db, "after_soft_rollback", self.rollback)
        event.listen(db, "do_orm_execute", self.bulk_write)
        if not grouped:
            event.listen(db, "before_commit", self.save)
            event.listen(db, "after_commit", self.finish)

    def finish(self, db):
        if not db.in_nested_transaction():
            self.reset()

    def before_flush(self, db, context, instances):
        for row in db.new:
            if isinstance(row, AssistantTrackingReview):
                self.review = row
        self.effects.before_flush(db)

    def after_flush(self, db, context):
        self.effects.after_flush(db)

    def bulk_write(self, execution):
        return self.effects.bulk_write(execution)

    def checkpoint(self, db, transaction):
        if transaction.nested:
            self.savepoints[transaction] = deepcopy(self.effects), self.review, self.source, self.label

    def rollback(self, db, transaction):
        if transaction in self.savepoints:
            self.effects, self.review, self.source, self.label = self.savepoints.pop(transaction)
        elif transaction.parent is None:
            self.reset()

    def reset(self):
        self.savepoints.clear()
        self.effects = HistoryEffects()
        self.review = None
        self.source = "manual"
        self.label = None

    def save(self, db):
        if db.in_nested_transaction():
            return
        db.flush()
        rendered = self.effects.render()
        if rendered is None and self.review is None:
            return
        summary, details, tasks = rendered or ("Tracking command received", [], [])
        if not self.label and len(details) == 1:
            detail = details[0].removeprefix(f"{summary}.").strip()
            details = [detail] if detail else []
        entry = ChangeHistory(
            source=self.source,
            summary=self.label or summary,
            details=details,
            occurred_at=utc_now(),
            review_id=self.review.id if self.review else None,
        )
        db.add(entry)
        db.flush()
        db.add_all(ChangeHistoryTask(task_id=task, history_id=entry.id) for task in tasks)
        db.flush()


def capture(db: Session, source: str, *, label: str | None = None, grouped: bool = False) -> Capture:
    current = db.info.get("change_history")
    if current is None:
        current = db.info["change_history"] = Capture(db, source, grouped=grouped, label=label)
    else:
        if current.source == "manual":
            current.source = source
        if label:
            current.label = label
    return current


@contextmanager
def assistant_group(db: Session):
    """The caller owns an outer transaction across internal Session commits."""
    group = capture(db, "assistant", grouped=True)
    yield
    group.save(db)


def record_failure(db: Session, failure: QuickTrackingFailure):
    if failure.data["status"] not in {"uncertain", "failed"}:
        return
    if not db.scalar(select(ChangeHistory.id).where(ChangeHistory.failure_id == failure.id)):
        db.add(
            ChangeHistory(
                source="quick_tracking",
                occurred_at=utc_now(),
                summary="Quick Tracking attempt",
                details=[],
                failure_id=failure.id,
            )
        )
