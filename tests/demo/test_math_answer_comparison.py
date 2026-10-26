import pytest


@pytest.mark.parametrize("student,reference", [
    ("(x+1)^2", "x+1^2"), (r"\frac{1}{x+1}", r"\frac{1}{x}+1"),
    (r"\sqrt{x+1}", r"\sqrt{x}+1"), ("1 m", "1 cm"), ("a", "A"),
])
def test_math_structure_and_units_are_never_erased(student, reference):
    from demo.math_answer_comparison import compare_answers
    assert compare_answers(student, reference) != "equivalent"


@pytest.mark.parametrize("student,reference", [("$ (x + 1)^2 $", "(x+1)^2"), ("0.50", "1/2"), ("A", " A ")])
def test_whitelisted_formatting_and_numbers_can_match(student, reference):
    from demo.math_answer_comparison import compare_answers
    assert compare_answers(student, reference) == "equivalent"


@pytest.mark.parametrize("student,reference", [("", ""), ("1/0", "1/0"), ("x+x", "2*x"), ("(x", "(x"), ("1 2", "12")])
def test_unproven_or_invalid_comparisons_are_unknown(student, reference):
    from demo.math_answer_comparison import compare_answers
    assert compare_answers(student, reference) == "unknown"


def test_non_equivalent_math_does_not_override_existing_verdict():
    from demo.service import _apply_answer_key_correctness_policy
    answer = {"question_id": "Q1", "status": "answered", "student_answer_text": "(x+1)^2", "is_correct": False}
    _apply_answer_key_correctness_policy([answer], [],
        [{"question_id": "Q1", "by_answer_key": False}], {},
        reference_answers=[{"question_id": "Q1", "reference_final_answer": "x+1^2"}])
    assert answer["is_correct"] is False
