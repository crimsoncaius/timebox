import math

import pytest

from app.services.assistant_ambient import quick_navigation
from scripts import quick_calibration as study


def test_challenge_is_disjoint_and_covers_owners():
    sets = study.datasets()
    assert [len(group) for group in sets.values()] == [300, 200, 120, 100]
    assert len({r["visible"] for group in sets.values() for r in group}) == 720
    assert {r["owner"] for r in sets["challenge"]} == set(study.LABELS)
    assert not any(quick_navigation(r["message"]) for r in sets["challenge"])


def test_temperature_calibrates_overconfident_outputs_without_switching_winners():
    # Identical predictions with a known 75% hit rate.
    examples = [([1004, 1000], label) for label in [0, 0, 0, 1]]
    temp = study.temperature_fit(examples)
    assert temp == pytest.approx(4 / math.log(3))
    assert study.probabilities(examples[0][0], temp) == pytest.approx([0.75, 0.25])


def test_cutoff_reserves_questions_and_never_redirects_clarifications():
    predictions = {
        "a": dict(choice="clarify", confidence=0.98),
        "b": dict(choice="habits", confidence=0.9),
        "c": dict(choice="continue", confidence=0.6),
    }
    assert study.cutoff_for(predictions, 0) == 0
    threshold = study.cutoff_for(predictions, 2)
    assert threshold == pytest.approx(0.75)
    assert [study.gate(threshold)(p) for p in predictions.values()] == ["clarify", "habits", "clarify"]


def test_archived_local_calibration():
    report = study.report()
    model = report["targeted_mean"]
    assert model["temperature"] == pytest.approx(1.689505489)
    assert model["cutoff"] == pytest.approx(0.62620306)
    for name, snap in report["snap"].items():
        assert model["scores"][name]["matched"]["questions"] == snap["questions"]
    test = model["scores"]["challenge"]
    assert test["raw"]["correct"] == 88
    assert test["after"]["nll"] < test["before"]["nll"]
    assert test["fixed"]["wrong_route"] == 9
    assert test["fixed"]["extra_question"] == 8
    assert test["tracking_only_scaled"]["wrong_route"] == 12
    assert report["original_29"]["scores"]["previous"]["raw"]["correct"] == 106
    assert report["original_29"]["scores"]["holdout"]["raw"]["correct"] == 174
