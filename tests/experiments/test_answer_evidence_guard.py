"""Behavioral contract for the synthetic answer-evidence experiment guard."""

from __future__ import annotations

import builtins
from copy import deepcopy
import math

import pytest

from experiments.answer_evidence.guard import normalize_text, validate_answer


@pytest.fixture
def public_case():
    return {
        "questions": [
            {"question_id": "Q1", "sub_questions": []},
            {
                "question_id": "Q2",
                "sub_questions": [{"sub_question_id": "a"}, {"sub_question_id": "b"}],
            },
        ],
        "blocks": [
            {"block_id": "b1", "channel": "student", "text": "原答：−2 cm；x^2"},
            {"block_id": "b2", "channel": "student", "text": "续答：+3"},
            {"block_id": "t1", "channel": "teacher", "text": "正确答案：2 cm"},
        ],
    }


@pytest.fixture
def answer():
    return {
        "question_id": "Q1",
        "sub_question_id": None,
        "status": "answered",
        "student_answer_text": "−2 cm",
        "confidence": 0.8,
        "evidence": [{"block_id": "b1", "quote": "−2 cm"}],
    }


@pytest.mark.parametrize(
    "text, expected",
    [
        ("  −2 cm \n", "−2cm"),
        ("$ −2 cm $", "−2cm"),
        ("$$ x^2 + 3 $$", "x^2+3"),
        (r"\( x^{2} + 3 \)", "x^{2}+3"),
        (r"\[ −2\,cm \]", r"−2\,cm"),
        ("a $ b $ c", "a$b$c"),
        ("(x+1)", "(x+1)"),
    ],
)
def test_normalization_only_removes_whitespace_and_outer_math_delimiters(text, expected):
    assert normalize_text(text) == expected


@pytest.mark.parametrize(
    "original, changed",
    [
        ("−2", "2"),
        ("−2", "-2"),
        ("x^2", "x2"),
        ("x^{2}", "x^2"),
        ("2 cm", "2 m"),
        ("2 cm", "2 CM"),
        ("1,2", "12"),
        ("(x+1)", "x+1"),
        ("1+1", "2"),
    ],
)
def test_normalization_preserves_sign_exponents_units_case_and_syntax(original, changed):
    assert normalize_text(original) != normalize_text(changed)


def test_contiguous_student_quote_can_be_released(public_case, answer):
    assert validate_answer(answer, public_case) == {"accepted": True, "reasons": []}


def test_answer_and_quote_may_differ_in_format_only(public_case, answer):
    answer["student_answer_text"] = "$ −2\n cm $"
    assert validate_answer(answer, public_case)["accepted"]


def test_ordered_quotes_can_join_multiple_blocks(public_case, answer):
    answer["student_answer_text"] = "−2 cm +3"
    answer["evidence"].append({"block_id": "b2", "quote": "+3"})
    assert validate_answer(answer, public_case)["accepted"]


def test_quote_order_is_not_silently_rearranged(public_case, answer):
    answer["student_answer_text"] = "−2 cm +3"
    answer["evidence"].insert(0, {"block_id": "b2", "quote": "+3"})
    result = validate_answer(answer, public_case)
    assert not result["accepted"]
    assert "text_mismatch" in result["reasons"]


@pytest.mark.parametrize("status", ["unknown", "unclear", "unseen", "", None])
def test_non_answered_states_abstain_without_becoming_zero_scores(public_case, answer, status):
    answer["status"] = status
    result = validate_answer(answer, public_case)
    assert not result["accepted"]
    assert "not_answered" in result["reasons"]
    assert set(result) == {"accepted", "reasons"}


@pytest.mark.parametrize("text", ["", " \n ", "$$ $$", None, 0, ["2"]])
def test_empty_or_non_text_answer_is_not_released(public_case, answer, text):
    answer["student_answer_text"] = text
    assert not validate_answer(answer, public_case)["accepted"]


@pytest.mark.parametrize("confidence", [float("nan"), float("inf"), -0.1, 1.1, True, "0.8", None])
@pytest.mark.parametrize("location", ["top", "trace"])
def test_provided_confidence_must_be_finite_numeric_probability(public_case, answer, confidence, location):
    answer.pop("confidence")
    if location == "top":
        answer["confidence"] = confidence
    else:
        answer["trace"] = {"confidence": confidence}
    result = validate_answer(answer, public_case)
    assert not result["accepted"]
    assert "invalid_confidence" in result["reasons"]


@pytest.mark.parametrize("confidence", [0, 0.5, 1])
def test_finite_confidence_boundaries_are_allowed(public_case, answer, confidence):
    assert math.isfinite(confidence)
    answer["confidence"] = confidence
    assert validate_answer(answer, public_case)["accepted"]


def test_missing_confidence_is_allowed(public_case, answer):
    answer.pop("confidence")
    assert validate_answer(answer, public_case)["accepted"]


def test_invalid_trace_confidence_cannot_hide_behind_valid_top_level(public_case, answer):
    answer["trace"] = {"confidence": float("nan")}
    assert "invalid_confidence" in validate_answer(answer, public_case)["reasons"]


@pytest.mark.parametrize(
    "qid, sub_id",
    [("Q404", None), ("Q1", "a"), ("Q2", "c"), (None, None), (["Q1"], None)],
)
def test_question_and_subquestion_must_be_in_public_scope(public_case, answer, qid, sub_id):
    answer["question_id"] = qid
    answer["sub_question_id"] = sub_id
    result = validate_answer(answer, public_case)
    assert not result["accepted"]
    assert "invalid_question_scope" in result["reasons"]


def test_known_subquestion_is_valid_scope(public_case, answer):
    answer["question_id"] = "Q2"
    answer["sub_question_id"] = "a"
    assert validate_answer(answer, public_case)["accepted"]


@pytest.mark.parametrize("evidence", [None, [], {}, "b1", [None], [{"block_id": "b1", "quote": ""}]])
def test_binding_requires_well_formed_nonempty_quotes(public_case, answer, evidence):
    answer["evidence"] = evidence
    assert not validate_answer(answer, public_case)["accepted"]


@pytest.mark.parametrize(
    "evidence, reason",
    [
        ({"block_id": "missing", "quote": "−2 cm"}, "unknown_source"),
        ({"block_id": "t1", "quote": "2 cm"}, "non_student_source"),
        ({"block_id": "b1", "quote": "−2cm"}, "quote_not_in_source"),
        ({"block_id": "b1", "quote": "原答：cm"}, "quote_not_in_source"),
        ({"block_id": "b1", "quote": "2 m"}, "quote_not_in_source"),
    ],
)
def test_source_check_rejects_missing_teacher_or_noncontiguous_quote(public_case, answer, evidence, reason):
    answer["evidence"] = [evidence]
    result = validate_answer(answer, public_case)
    assert not result["accepted"]
    assert reason in result["reasons"]


def test_text_check_rejects_unfounded_sign_change(public_case, answer):
    answer["student_answer_text"] = "2 cm"
    result = validate_answer(answer, public_case)
    assert not result["accepted"]
    assert "text_mismatch" in result["reasons"]


def test_no_text_check_still_checks_source(public_case, answer):
    answer["student_answer_text"] = "2 cm"
    assert validate_answer(answer, public_case, preserve_text=False)["accepted"]
    answer["evidence"][0]["block_id"] = "missing"
    assert not validate_answer(answer, public_case, preserve_text=False)["accepted"]


def test_no_source_check_still_checks_text(public_case, answer):
    answer["evidence"][0]["block_id"] = "missing"
    assert validate_answer(answer, public_case, check_source=False)["accepted"]
    answer["student_answer_text"] = "2 cm"
    assert not validate_answer(answer, public_case, check_source=False)["accepted"]


def test_no_source_check_does_not_check_quote_membership_or_channel(public_case, answer):
    answer["evidence"] = [{"block_id": "t1", "quote": "invented"}]
    answer["student_answer_text"] = "invented"
    assert validate_answer(answer, public_case, check_source=False)["accepted"]


def test_basic_check_ignores_binding_even_if_other_flags_true(public_case, answer):
    answer["evidence"] = [None]
    answer["student_answer_text"] = "changed"
    assert validate_answer(answer, public_case, require_binding=False)["accepted"]
    answer["question_id"] = "unknown"
    assert not validate_answer(answer, public_case, require_binding=False)["accepted"]


def test_both_checks_removed_still_requires_quote_structure(public_case, answer):
    answer["evidence"] = [{"block_id": "missing", "quote": "unfounded"}]
    assert validate_answer(answer, public_case, preserve_text=False, check_source=False)["accepted"]
    answer["evidence"][0]["quote"] = ""
    assert not validate_answer(answer, public_case, preserve_text=False, check_source=False)["accepted"]


def test_legal_but_wrong_question_binding_can_escape_guard(public_case, answer):
    """Negative control: quote existence cannot prove semantic question ownership."""
    answer["question_id"] = "Q2"
    answer["sub_question_id"] = "b"
    assert validate_answer(answer, public_case)["accepted"]


def test_upstream_transcription_error_can_escape_guard(public_case, answer):
    """Negative control: a faithful quote cannot verify the unseen handwriting."""
    public_case["blocks"][0]["text"] = "2 cm"
    answer["student_answer_text"] = "2 cm"
    answer["evidence"][0]["quote"] = "2 cm"
    assert validate_answer(answer, public_case)["accepted"]


def test_source_text_is_never_executed(public_case, answer, monkeypatch):
    executed = []
    monkeypatch.setattr(builtins, "_answer_evidence_should_never_run", lambda: executed.append(True), raising=False)
    payload = "__import__('builtins')._answer_evidence_should_never_run()"
    public_case["blocks"][0]["text"] = payload
    answer["student_answer_text"] = payload
    answer["evidence"][0]["quote"] = payload
    assert validate_answer(answer, public_case)["accepted"]
    assert executed == []


def test_guard_neither_reads_gold_nor_expected(public_case, answer):
    class PublicOnly(dict):
        def get(self, key, default=None):
            assert key in {"questions", "blocks"}, f"Forbidden field access: {key}"
            return super().get(key, default)

        def __getitem__(self, key):
            assert key in {"questions", "blocks"}, f"Forbidden field access: {key}"
            return super().__getitem__(key)

    restricted = PublicOnly(public_case, gold=object(), expected=object())
    assert validate_answer(answer, restricted)["accepted"]


def test_validation_does_not_mutate_inputs(public_case, answer):
    before = deepcopy((public_case, answer))
    validate_answer(answer, public_case)
    assert (public_case, answer) == before


@pytest.mark.parametrize("candidate", [None, 1, [], "answered"])
def test_malformed_model_output_is_rejected_without_exception(public_case, candidate):
    assert not validate_answer(candidate, public_case)["accepted"]


@pytest.mark.parametrize("public", [None, [], "questions", {"questions": None, "blocks": None}])
def test_malformed_public_case_is_rejected_without_exception(answer, public):
    assert not validate_answer(answer, public)["accepted"]
