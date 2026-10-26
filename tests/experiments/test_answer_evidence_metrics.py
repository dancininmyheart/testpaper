import pytest

from experiments.answer_evidence.metrics import confidence, paired_bootstrap, risk_at, summarize


def row(target, *, accepted=True, correct=True, conf=.9, family="f1"):
    return {"target_id": target, "family_id": family, "accepted": accepted,
            "correct": correct, "confidence": conf}


def test_no_release_is_undefined_risk_not_perfect_accuracy():
    result = summarize([row("a", accepted=False)])
    assert result["accepted_error_rate"] is None
    assert result["coverage"] == 0


def test_unreachable_coverage_is_explicit():
    result = risk_at([row("a"), row("b", accepted=False)], .75)
    assert result["required"] == 2
    assert result["risk"] is None
    assert not result["reachable"]


def test_ranking_uses_confidence_not_gold_and_rounds_up():
    result = risk_at([row("a", correct=False, conf=.95), row("b", conf=.1), row("c", conf=.2)], .5)
    assert result["selected"] == 2
    assert result["errors"] == 1
    assert result["risk"] == .5


def test_confidence_does_not_accept_nonfinite_or_boolean():
    assert confidence({"confidence": float("nan")}) == 0
    assert confidence({"confidence": True}) == 0
    assert confidence({"trace": {"confidence": .7}}) == .7


def test_paired_family_bootstrap_is_reproducible_and_counts_nulls():
    first = [row("a", family="f1"), row("b", family="f2")]
    second = [row("a", accepted=False, family="f1"), row("b", accepted=False, family="f2")]
    result = paired_bootstrap(first, second, samples=20)
    assert result == paired_bootstrap(first, second, samples=20)
    assert result["risk_delta_second_minus_first"] is None
    assert result["valid_resamples"] == 0
    assert result["unreachable_resamples"] == 20


def test_family_sets_must_match():
    with pytest.raises(ValueError):
        paired_bootstrap([row("a", family="a")], [row("b", family="b")])


def test_unreachable_original_point_never_gets_a_conditional_primary_interval():
    first = [row(str(i), family=f"f{i}") for i in range(3)]
    second = [row(str(i), accepted=(i == 0), family=f"f{i}") for i in range(3)]
    result = paired_bootstrap(first, second)
    assert result["valid_resamples"] > 0
    assert result["risk_delta_second_minus_first"] is None
    assert result["empirical_percentile_95_interval"] is None
