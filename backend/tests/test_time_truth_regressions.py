import datetime as dt
from types import SimpleNamespace

from app.services import planned_intervals, quick_tracking_selection


def test_spring_forward_interval_stays_ordered():
    row = SimpleNamespace(
        day=SimpleNamespace(date=dt.date(2026, 3, 8)),
        start_minute=170,
        end_minute=190,
        start_at=None,
        end_at=None,
    )
    start, end = planned_intervals.interval(row, "America/New_York")
    assert end >= start
    assert (end - start).total_seconds() > 0


def test_end_minute_covers_partial_second():
    date = dt.date(2026, 6, 1)
    exact_end = dt.datetime(2026, 6, 1, 10, 30, tzinfo=dt.UTC)
    row = SimpleNamespace(
        day=SimpleNamespace(date=date),
        start_minute=600,
        end_minute=631,
        start_at=dt.datetime(2026, 6, 1, 10, 0, tzinfo=dt.UTC),
        end_at=exact_end + dt.timedelta(seconds=1),
    )
    _, end_position, _ = planned_intervals.positions(row, date, "UTC")
    assert min(1440, int(end_position)) == 631

    row.end_at = exact_end
    _, end_position, _ = planned_intervals.positions(row, date, "UTC")
    assert min(1440, int(end_position)) == 630


def test_match_ranks_ahead_of_unspecified():
    match = "focus/reading practice"
    types = ["unspecified"] + [f"topic/item {i}" for i in range(300)] + [match]
    state = {"task_types": types, "blocks": [], "recent_types": []}
    ranked = quick_tracking_selection.ranked_types(state, "track reading practice", limit=8)
    assert match in ranked
    assert "unspecified" in ranked
    assert ranked.index(match) < ranked.index("unspecified")
