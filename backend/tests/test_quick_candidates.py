from scripts import quick_candidates as study


def test_only_running_timer_changes_blind_state():
    states, rows = study.matrix()
    assert len(states) == 354
    assert len(rows) == 354
    for row in rows:
        visible = states[row["visible"]].copy()
        timer = visible.pop("current_activity", None)
        assert (
            visible
            == states[row["base"]]
            == dict(message=row["message"], origin={"page": "quick"}, references={})
        )
        assert bool(timer) == (row["scenario"] in {"related", "unrelated"})
        if timer:
            assert set(timer) == {"label"}
        if row.get("explicit"):
            assert len({x["owner"] for x in rows if x["message"] == row["message"]}) == 1


def test_replay_development_pilot():
    inputs, rows = study.matrix()
    for model, raw, effective, related in [
        ("v4", 184, 179, 8),
        ("local", 213, 203, 9),
        ("timer", 213, 203, 13),
        ("snap", 260, 203, 17),
    ]:
        result = study.report(inputs, rows, study.ROOT / "candidates" / f"{model}.jsonl")
        assert result["development"]["raw"] == raw
        assert result["development"]["effective"] == effective
        assert result["related"]["raw"] == related
        assert result["related"]["blind"]["count"] == 18
