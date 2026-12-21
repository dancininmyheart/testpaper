import pytest

from backend.infrastructure.ai.q2q.math_checks import check_polynomials, expression
from backend.infrastructure.ai.q2q.models import GeneratedQuestion, PolynomialProblem, Question, Solution


def check_step(step, *, givens=None, answer="5"):
    problem = PolynomialProblem(
        unknowns=["A", "B"],
        givens=givens if givens is not None else ["2*A-B=6*x^2+3*x+1", "B=2*x^2+x-3"],
        targets=["A-2*B"],
    )
    independent = Solution(steps=["化简"], answers=["5"], selected_options=[], polynomial_answers=["5"])
    candidate = GeneratedQuestion(
        retained_task="整式化简", scenario_difference="核对收支",
        question=Question(type="解答题", stem="求 A-2B", options=[], subquestions=[]),
        solution=independent.model_copy(update={"polynomial_answers": [answer]}),
        polynomial_steps=[step],
    )
    return check_polynomials(problem, independent, candidate)


def test_integer_coefficients_and_all_sides_of_chain():
    result = check_step("A-2B = 4x^2+2x-1-4x^2-2x+6 = 5", givens=["2A-B=6x^2+3x+1", "B=2x^2+x-3"])
    assert result.status == "verified", result.detail
    assert expression("-12x + 3A") == expression("-12*x + 3*A")


def test_chain_with_explicit_multiplication():
    assert check_step("A-2*B=4*x^2+2*x-1-4*x^2-2*x+6=5").status == "verified"


@pytest.mark.parametrize("step", ["A-2*B=6=5", "A-2*B=5=6", "A-2*B==5", "5", "5=" * 50 + "5"])
def test_invalid_or_excessive_chain_is_rejected(step):
    assert check_step(step).status == "error"


def test_chain_does_not_bypass_other_checks():
    assert check_step("A-2B=5=5", answer="6").status == "error"
    assert check_step("A-2B=5=5", givens=[]).status == "error"
    assert check_step("A-2B=5", givens=["A=5=5", "B=0"]).status == "error"


@pytest.mark.parametrize("text", [
    "1e+3", "2E-3", "0xff", "0b101", "0o10", "2j", "2sin(x)", "2f(x)", "2xy",
    "1/2x", "1/-2x", "x^2y", "x**2y", "6x^13", "1000000001x", "2x+" * 20 + "1",
])
def test_ambiguous_or_unsupported_syntax_is_rejected(text):
    with pytest.raises((SyntaxError, ValueError)):
        expression(text)
