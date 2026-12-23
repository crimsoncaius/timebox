from app.services.assistant_ambient import quick_navigation
from scripts import quick_local as local


def test_new_messages_are_distinct_and_have_no_labels_in_state():
    inputs, rows = local.fresh()
    assert len(inputs) == len(rows) == 120
    assert {r["owner"] for r in rows} == set(local.benchmark.CHOICES)
    for split in ("development", "holdout"):
        assert not inputs.keys() & local.benchmark.matrix(split)[0].keys()
    for state in inputs.values():
        assert set(state) == {"message", "origin", "references"}
        assert not quick_navigation(state["message"])


def test_local_paired_replay():
    results = local.report()
    primary = results["fresh"]["winner"]
    assert primary["local"]["correct"] == 106
    assert primary["snap"]["correct"] == 109
    assert primary["local_only"] - primary["snap_only"] == -3
    assert primary["paired_interval"][0] < primary["delta"] < primary["paired_interval"][1]
    gated = results["fresh"]["tracking_only_0.8"]
    assert gated["local"]["wrong_route"] == 13
    assert gated["snap"]["wrong_route"] == 2
    assert results["retrospective"]["winner"]["local"]["correct"] == 174
    reduced = results["excluding_disputed"]["tracking_only_0.8"]
    assert reduced["local"]["count"] == 197
    assert (reduced["local"]["correct"], reduced["snap"]["correct"]) == (171, 192)
    flexible = results["allow_clarification"]["tracking_only_0.8"]
    assert (flexible["local"]["correct"], flexible["snap"]["correct"]) == (173, 195)
