import pytest

from scripts.day_presentation import CASES, grade, run


@pytest.mark.parametrize("key", CASES)
def test_ambient_presentation_contract(key):
    assert run(key)["failures"] == []


def test_correct_card_cannot_mask_wrong_route_model_policy_or_recovered_selector():
    result = run("morning")
    policy = result["policies"][0]
    result.update(owners=["internal"], models=["unexpected"], policies=["wrong"], selected=[])
    assert set(grade(CASES["morning"], result, "fixture", policy)) == {"owner", "model", "policy", "selector"}


def test_snapshot_from_wrong_day_or_with_extra_rows_fails():
    result = run("morning")
    card = result["cards"][0]
    policy = result["policies"][0]
    card["blocks"].append(dict(card["blocks"][0], id=2))
    assert grade(CASES["morning"], result, "fixture", policy) == ["presentation"]
    card["blocks"].pop()
    card["date"] = "2020-01-01"
    assert grade(CASES["morning"], result, "fixture", policy) == ["presentation"]


def test_router_fallback_and_text_without_evidence_are_not_passes():
    result = run("empty")
    result.update(routing={"stay": None}, reads=0)
    assert set(grade(CASES["empty"], result, "fixture", result["policies"][0])) == {"routing", "evidence"}


def test_morning_card_needs_no_unsolicited_availability_claim():
    result = run("morning")
    result["answer"] = "Free after 10 am."
    assert grade(CASES["morning"], result, "fixture", result["policies"][0]) == ["card_only"]
