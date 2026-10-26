import pytest

from demo.data_utils import _compact_profile_answers
from demo.profile_builders import _build_rule_based_literacy_profile
from demo.service import DemoService


def profile(answer):
    service = DemoService.__new__(DemoService)
    service.literacy_mapping = {}
    return service._build_profile_fallback("synthetic", [{"question_id": "Q1", "skill_tags": ["algebra"]}], [answer])


@pytest.mark.parametrize("steps,readability", [(["x^2=x", "therefore x=1"], 0.1), (["x^2=x; therefore x=1"], 0.95)])
def test_grounded_concept_diagnosis_does_not_depend_on_layout(steps, readability):
    answer = {"question_id": "Q1", "status": "answered", "grading_status": "graded", "score": 0, "max_score": 5,
              "steps": steps, "student_answer_text": "x^2=x; therefore x=1", "trace": {"readability": readability},
              "error_analysis": {"error_type": "concept", "evidence": "x^2=x", "reason": "invalid identity"}}
    result = profile(answer)
    assert result["error_profile"]["concept"] == 1
    assert result["error_profile"]["calculation"] == result["error_profile"]["reading"] == 0


def test_unsupported_error_explanation_stays_unknown():
    answer = {"question_id": "Q1", "grading_status": "graded", "score": 0, "max_score": 5,
              "student_answer_text": "A", "steps": ["first", "second"], "trace": {"readability": 0.2},
              "error_analysis": {"error_type": "concept", "evidence": "not present in answer", "reason": "fabricated cause"}}
    result = profile(answer)
    assert result["error_profile"] == {"concept": 0, "calculation": 0, "reading": 0, "strategy": 0, "unknown": 1}
    assert "fabricated cause" not in result["summary"]
    assert "fabricated cause" not in result["weaknesses"][0]["cause"]


@pytest.mark.parametrize("status", ["missing", "ungradable"])
def test_non_observations_do_not_create_mastery_or_literacy_evidence(status):
    answer = {"question_id": "Q1", "status": "unseen", "grading_status": status, "score": 0, "max_score": 5}
    result = profile(answer)
    assert result["mastery"] == []
    assert result["weaknesses"] == []
    assert all(not item["evidence"] for item in result["literacy"])
    assert all(item["value"] is None for item in result["literacy"])


def test_compact_profile_keeps_grading_and_reference_review_context():
    answer = {"question_id": "Q1", "grading_status": "ungradable", "review_required": True,
              "grading_source": "automatic", "grading_conflicts": ["reference_uncertain"],
              "correctness": {"reference_source": "generated_fallback", "reference_review_status": "unreviewed", "reference_content_hash": "v1"},
              "diagnosis_validation": {"validated": False},
              "error_analysis": {"error_type": "unknown", "confidence": 0.9, "evidence_source": "blind_step_analysis"}}
    compact = _compact_profile_answers([answer])[0]
    for key in ("grading_status", "review_required", "grading_source", "grading_conflicts", "diagnosis_validation"):
        assert compact[key] == answer[key]
    assert compact["correctness"] == answer["correctness"]


def test_one_question_multiple_rules_does_not_claim_calibrated_confidence():
    result = _build_rule_based_literacy_profile(
        [{"question_id": "Q1", "question_type": "choice", "skill_tags": ["algebra", "algebra"]}],
        [{"question_id": "Q1", "grading_status": "graded", "score": 5, "max_score": 5}],
        {"question_type_rules": {"choice": {"operation_ability": 0.1}}, "skill_tag_rules": [{"pattern": "algebra", "literacy_weights": {"operation_ability": 0.1}}]})
    item = next(item for item in result if item["literacy_id"] == "operation_ability")
    assert item["confidence"] is None
    assert item["uncertainty_reason"] == "not_calibrated"
    assert item["question_count"] == 1
