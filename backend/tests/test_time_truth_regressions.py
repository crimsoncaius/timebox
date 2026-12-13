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
    assert (end - start).total_seconds() == 20 * 60

    inside = SimpleNamespace(
        day=SimpleNamespace(date=dt.date(2026, 3, 8)),
        start_minute=130,
        end_minute=160,
        start_at=None,
        end_at=None,
    )
    inside_start, inside_end = planned_intervals.interval(inside, "America/New_York")
    assert (inside_end - inside_start).total_seconds() == 30 * 60

    ordinary = SimpleNamespace(
        day=SimpleNamespace(date=dt.date(2026, 6, 1)),
        start_minute=540,
        end_minute=600,
        start_at=None,
        end_at=None,
    )
    ordinary_start, ordinary_end = planned_intervals.interval(ordinary, "America/New_York")
    assert (ordinary_end - ordinary_start).total_seconds() == 60 * 60


def test_match_ranks_ahead_of_unspecified():
    match = "focus/reading practice"
    types = ["unspecified"] + [f"topic/item {i}" for i in range(300)] + [match]
    state = {"task_types": types, "blocks": [], "recent_types": []}
    ranked = quick_tracking_selection.ranked_types(state, "track reading practice", limit=8)
    assert match in ranked
    assert "unspecified" in ranked
    assert ranked.index(match) < ranked.index("unspecified")
