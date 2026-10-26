import json
import pytest

from backend.domain.learning_evidence import graded_score
from demo.service import DemoService, _build_answer_key_correctness_items, _normalize_reference_answer_item


def apply(answer, reference=None):
    from demo.service import _apply_grading_evidence_policy
    answer.setdefault("question_id", "Q1")
    answer.setdefault("correctness", {"by_answer_key": answer.get("is_correct")})
    references = [reference] if reference else []
    _apply_grading_evidence_policy([answer], [], references, answer_key_source="uploaded")
    return answer


def test_missing_candidate_scores_are_not_observations():
    answer = apply({"status": "unseen", "score": 0, "max_score": 5, "is_correct": False})
    assert answer["grading_status"] == "missing"
    assert answer["is_correct"] is None
    assert graded_score(answer) is None
    assert answer["grading_candidates"]["score"] == 0


def test_confirmed_manual_partial_score_wins_without_becoming_zero_or_full():
    answer = apply({"status": "answered", "score": 5, "max_score": 5, "is_correct": True,
        "manual_review": {"review_status": "approved", "review_id": "r1", "score": 3, "max_score": 5, "is_correct": False}},
        {"question_id": "Q1", "source": "generated", "reference_final_answer": "x"})
    assert answer["grading_status"] == "graded"
    assert answer["grading_source"] == "teacher"
    assert answer["review_required"] is False
    assert graded_score(answer) == (3, 5, 0.6)
    assert "manual_vs_automatic" in answer["grading_conflicts"]


def test_generated_reference_conflict_with_ocr_teacher_signal_requires_review():
    answer = apply({"status": "answered", "student_answer_text": "B", "is_correct": False,
        "teacher_review": {"is_correct": True}},
        {"question_id": "Q1", "source": "generated_fallback", "reference_final_answer": "C"})
    assert answer["grading_status"] == "ungradable"
    assert answer["review_required"] is True
    assert answer["correctness"]["reference_source"] == "generated_fallback"
    assert graded_score(answer) is None


@pytest.mark.parametrize("score,maximum", [(6, 5), (-1, 5), (float("nan"), 5), (True, 5), (1, 0)])
def test_invalid_candidate_numbers_require_review(score, maximum):
    answer = apply({"status": "answered", "student_answer_text": "A", "score": score, "max_score": maximum, "is_correct": True},
        {"question_id": "Q1", "source": "uploaded", "reference_final_answer": "A"})
    assert answer["grading_status"] == "ungradable"
    assert graded_score(answer) is None
    json.dumps(answer, allow_nan=False)


def test_reference_normalization_preserves_subquestion_provenance():
    raw = {"question_id": "Q1", "reference_final_answer": "A", "source": "generated_fallback",
           "reference_review_status": "approved", "reference_content_hash": "content-v1"}
    result = _normalize_reference_answer_item(raw, {"Q1": {"question_id": "Q1"}})
    assert result["source"] == "generated_fallback"
    assert result["reference_review_status"] == "approved"
    assert result["reference_content_hash"] == "content-v1"


def test_mixed_upload_generation_never_promotes_uncertain_fallback():
    service = DemoService.__new__(DemoService)
    service._run_reference_answer_extract_via_mineru = lambda **kwargs: [{"question_id": "Q1", "reference_final_answer": "A", "source": "uploaded"}]
    service._run_reference_answer_generate = lambda **kwargs: [{"question_id": "Q2", "reference_final_answer": "无法确定", "source": "generated"}]
    references, source = service._prepare_reference_answers(answer_key_urls=[],
        answer_contexts=[{"question_id": "Q1"}, {"question_id": "Q2"}], preferred_source="uploaded", warnings=[])
    assert references[1]["source"] == "generated_fallback"
    items = _build_answer_key_correctness_items(
        [{"question_id": "Q2", "answer_trace": {"question_id": "Q2", "status": "answered", "student_answer_text": "B"}}],
        references, reference_source=source)
    assert items == []


def test_subquestion_cannot_inherit_an_unrelated_sibling_reference():
    answer = apply({"question_id": "Q1", "sub_question_id": "Q1(2)", "status": "answered", "student_answer_text": "B", "is_correct": True},
        {"question_id": "Q1", "sub_question_id": "Q1(1)", "source": "uploaded", "reference_final_answer": "B"})
    assert answer["grading_status"] == "ungradable"
    assert graded_score(answer) is None


def test_analysis_payload_keeps_reference_evidence_and_reference_stage():
    from backend.application.analysis_service import AnalysisService
    service = AnalysisService.__new__(AnalysisService)
    reference = {"question_id": "Q1", "source": "generated_fallback", "content_hash": "v1", "review_status": "approved"}
    payload = service._build_demo_payload(payload_meta={"_paper_reference_answers": [reference], "_stage_type": "generate_answers"}, job_files=[])
    assert payload["_paper_reference_answers"] == [reference]
    assert payload["_stage_type"] == "generate_answers"


def test_persisted_reference_aliases_reach_the_comparison_prompt():
    items = _build_answer_key_correctness_items(
        [{"question_id": "Q1", "answer_trace": {"question_id": "Q1", "status": "answered", "student_answer_text": "A"}}],
        [{"question_id": "Q1", "answer_text": "answer body", "final_answer": "A", "steps": ["step"], "source": "uploaded"}],
        reference_source="paper_project")
    assert items[0]["reference_final_answer"] == "A"
    assert items[0]["reference_steps"] == ["step"]


def test_ungradable_output_has_no_effective_score_ratio():
    answer = apply({"status": "unclear", "student_answer_text": "A", "score": 5, "max_score": 5, "score_ratio": 1, "is_correct": True})
    assert answer.get("score_ratio") is None
