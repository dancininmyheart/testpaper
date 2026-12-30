import pytest

from backend.infrastructure.ai.q2q.models import Question
from backend.infrastructure.ai.q2q.novelty import copied_structure, question_key


def question(stem, *, options=None, subquestions=None):
    return Question(type="解答题", stem=stem, options=options or [], subquestions=subquestions or [])


def test_formatting_alone_does_not_make_a_new_question():
    source = question(r"计算 $\left(x+1\right)$", options=["$2x$"], subquestions=[r"求 $x\,y$"])
    candidate = question("计算 (x + 1)", options=["2 x"], subquestions=["求 xy"])
    assert question_key(source) == question_key(candidate)
    assert copied_structure(source, candidate) == "新题与原题完全重复"


@pytest.mark.parametrize("changed", [
    {"type": "填空题"}, {"stem": "选择正确答案"}, {"options": ["B", "A"]}, {"subquestions": ["求 y"]},
])
def test_question_key_distinguishes_changed_fields(changed):
    source = question("选择答案", options=["A", "B"], subquestions=["求 x"])
    candidate = source.model_copy(update=changed)
    assert question_key(source) != question_key(candidate)
    assert copied_structure(source, candidate) is None


SYSTEM = r"若 $\begin{cases}x+y=5,\\x-y=1\end{cases}$，求 $2x+y$ 的值。"
REORDERED = r"已知 $\begin{array}{ll}x-y&=1\\x+y&=5\end{array}$，求 $2x+y$ 的值？"


def test_reordered_equations_with_the_same_target_are_still_copied():
    assert copied_structure(question(SYSTEM), question(REORDERED)) == "原方程组和求值式均未改变，请同时重构两者"


@pytest.mark.parametrize("candidate", [
    REORDERED.replace("=5", "=8"),
    REORDERED.replace("2x+y", "2x-y"),
    "若 $x+y=5$，求 $2x+y$ 的值。",
])
def test_changed_system_or_target_is_left_to_the_auditor(candidate):
    assert copied_structure(question(SYSTEM), question(candidate)) is None


def test_multistep_questions_are_not_judged_by_the_stem_alone():
    source = question(SYSTEM, subquestions=["求 x"])
    candidate = question(REORDERED, subquestions=["求 y"])
    assert copied_structure(source, candidate) is None
