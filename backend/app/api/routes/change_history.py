from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import cast, func, select, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session

from app.core.time import as_utc, utc_now
from app.db.session import get_db
from app.models.assistant import AssistantTrackingReview, QuickTrackingFailure
from app.models.change_history import ChangeHistory, ChangeHistoryTask
from app.services.change_history import capture

router = APIRouter(prefix="/change-history", tags=["Change History"])


def track_writes(request: Request, db: Session = Depends(get_db)):
    if request.method in {"POST", "PUT", "PATCH", "DELETE"} and not request.url.path.endswith(
        "/reporting-timezone/initialize"
    ):
        from_mcp = getattr(request.state, "mcp", False) if hasattr(request.state, "account_id") else request.headers.get("X-Timebox-Source") == "mcp"
        db.info["mcp_write"] = from_mcp
        db.info["mcp_grant_id"] = getattr(request.state, "mcp_grant_id", None)
        capture(db, "mcp" if from_mcp else "manual")


def item(entry, reviewed_at, status, dismissed):
    pending = entry.source == "mcp" and entry.acknowledged_at is None
    summary = entry.summary
    if entry.review_id is not None:
        pending = reviewed_at is None
    if status is not None:
        pending = not dismissed and status in {"uncertain", "failed"}
        summary = {
            "uncertain": "Quick Tracking outcome uncertain",
            "failed": "Quick Tracking failed",
            "recorded": "Quick Tracking attempt resolved",
            "information": "Quick Tracking update",
        }[status]
    return dict(
        id=entry.id,
        occurred_at=as_utc(entry.occurred_at),
        source=entry.source,
        summary=summary,
        details=entry.details,
        needs_review=pending,
        review_id=entry.review_id,
        attempt_status=status,
    )


@router.get("")
def history(
    db: Session = Depends(get_db),
    before: int | None = None,
    task_id: int | None = None,
    limit: int = Query(50, ge=1, le=100),
    needs_review: bool = False,
    source: Literal["manual", "assistant", "quick_tracking", "mcp", "system"] | None = None,
    order: Literal["newest", "oldest"] = "newest",
    status: Literal["needs_review", "reviewed", "failed"] | None = None,
):
    """Pass next_before back as before with the same filters and traversal order.

    needs_review is the external-only inbox. The status filter spans all sources.
    """
    attempt = QuickTrackingFailure.data["status"].as_string()
    query = (
        select(
            ChangeHistory,
            AssistantTrackingReview.reviewed_at,
            attempt,
            QuickTrackingFailure.dismissed,
        )
        .outerjoin(AssistantTrackingReview, ChangeHistory.review_id == AssistantTrackingReview.id)
        .outerjoin(QuickTrackingFailure, ChangeHistory.failure_id == QuickTrackingFailure.id)
    )
    if task_id is not None:
        query = query.join(ChangeHistoryTask).where(ChangeHistoryTask.task_id == task_id)
    if source is not None:
        query = query.where(ChangeHistory.source == source)
    oldest = order == "oldest"
    if before is not None:
        query = query.where(ChangeHistory.id > before if oldest else ChangeHistory.id < before)
    if needs_review:
        query = query.where(ChangeHistory.source == "mcp", ChangeHistory.acknowledged_at.is_(None))
    elif task_id is None:
        requests = QuickTrackingFailure.data["request_ids"]
        if db.get_bind().dialect.name == "postgresql":
            matches = cast(requests, JSONB).has_key(AssistantTrackingReview.run_id)
        else:
            ids = func.json_each(requests).table_valued("value")
            matches = AssistantTrackingReview.run_id.in_(select(ids.c.value).correlate(QuickTrackingFailure))
        recorded = select(AssistantTrackingReview.id).where(matches).correlate(QuickTrackingFailure).exists()
        query = query.where(ChangeHistory.failure_id.is_(None) | ~recorded)
    external = ChangeHistory.source == "mcp"
    receipt = ChangeHistory.review_id.is_not(None)
    if status == "needs_review":
        query = query.where(
            (external & ChangeHistory.acknowledged_at.is_(None))
            | (receipt & AssistantTrackingReview.reviewed_at.is_(None))
            | (attempt.in_(["failed", "uncertain"]) & QuickTrackingFailure.dismissed.is_(False))
        )
    elif status == "reviewed":
        query = query.where(
            (external & ChangeHistory.acknowledged_at.is_not(None))
            | AssistantTrackingReview.reviewed_at.is_not(None)
        )
    elif status == "failed":
        query = query.where(attempt == "failed")
    ordering = ChangeHistory.id.asc() if oldest else ChangeHistory.id.desc()
    rows = db.execute(query.order_by(ordering).limit(limit + 1)).all()
    items = [item(*row) for row in rows[:limit]]
    return {"items": items, "next_before": items[-1]["id"] if len(rows) > limit else None}


@router.post("/{entry_id}/acknowledge", status_code=204)
def acknowledge(entry_id: int, db: Session = Depends(get_db)):
    result = db.execute(
        update(ChangeHistory)
        .where(ChangeHistory.id == entry_id, ChangeHistory.source == "mcp")
        .values(acknowledged_at=func.coalesce(ChangeHistory.acknowledged_at, utc_now()))
    )
    if not result.rowcount:
        raise HTTPException(404, "External agent change unavailable.")
    db.commit()
