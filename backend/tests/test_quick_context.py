import pytest

from scripts import quick_context as q


def test_design_is_paired_and_split_by_family():
    seen = set()
    for split, size in (("development", 18), ("holdout", 12)):
        fixtures = q.families(split)
        assert len(fixtures) == size
        assert sum(not f["explicit"] for f in fixtures) == size // 3
        for f in fixtures:
            assert f["family"] not in seen
            seen.add(f["family"])
            assert not f["explicit"] or f["explicit"] in q.OWNERS
        inputs, rows, stats = q.build(split, "oracle")
        assert stats["logical"] == size * 32
        assert len(inputs) == size * 18
        for i in range(0, len(rows), 4):
            group = rows[i : i + 4]
            assert len({r["owner"] for r in group}) == 1
            assert len({inputs[r["uid"]]["message"] for r in group}) == 1
            keys = {"message", "origin", "references"}
            for row, field in zip(group, [None, "current_activity", "habits", "tasks"], strict=True):
                if field:
                    keys.add(field)
                assert set(inputs[row["uid"]]) == keys
        assert len({r["uid"] for r in rows if r["arm"] == "M"}) == size


def test_absence_truncation_and_duplicates():
    assert q.retrieve("drawing", [], complete=False) == (None, False)
    assert q.retrieve("drawing", []) == ([], False)
    matches = [{"label": "Drawing", "completed": bool(i % 2)} for i in range(4)]
    assert q.retrieve("Done drawing", matches) == (matches[:3], True)
    _, rows, stats = q.build("development", "retrieval")
    assert 0 < stats["precision"] < 1 and 0 < stats["recall"] < 1
    assert len(rows) == 576


def test_pairing_and_grading():
    inputs, rows, _ = q.build("development", "oracle")
    predictions = [dict(id=k, choice="habits", confidence=0.99) for k in inputs]
    report = q.grade(inputs, rows, predictions)
    assert report["M"]["count"] == 144
    assert report["paired"]["MT"]["raw"]["delta"] == 0
    changed = next(r for r in rows if r["explicit"] and r["arm"] == "T" and r["owner"] == "habits")
    next(p for p in predictions if p["id"] == changed["uid"])["choice"] = "day"
    delta = q.grade(inputs, rows, predictions)["paired"]["MT"]["effective"]
    assert delta["lost_explicit"] == delta["newly_wrong"] == 1
    assert delta["delta"] == pytest.approx(-1 / 144)
    with pytest.raises(ValueError):
        q.grade(inputs, rows, predictions[:-1])
