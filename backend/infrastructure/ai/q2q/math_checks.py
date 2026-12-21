import ast
import re
from typing import Optional

from sympy import Expr, Integer, Symbol, expand, linear_eq_to_matrix, linsolve
from sympy.solvers.solveset import NonlinearError

from .models import GeneratedQuestion, MathCheck, PolynomialProblem, Solution


def _explicit_coefficient(match: re.Match) -> str:
    # A denominator or exponent followed by a letter has ambiguous grouping.
    prefix = match.string[:match.start()].rstrip(" \t+-")
    if prefix.endswith(("/", "^", "**", ".")):
        raise ValueError("分母或指数相邻的乘法请用括号和乘号明确表示")
    return match.group() + "*"


def expression(text: str) -> Expr:
    """Read bounded polynomial notation without evaluating Python code."""
    if len(text) > 240 or not re.fullmatch(r"[A-Za-z0-9\t +*/^().-]+", text):
        raise ValueError("表达式超出支持范围")
    if re.search(r"\b0[xXbBoO]", text):
        raise ValueError("仅支持十进制整数")
    # Only decimal coefficients before a single variable. Leave Python's
    # exponent and complex-number suffixes to the strict AST check.
    text = re.sub(r"\b[1-9][0-9]*(?=(?![eEjJ])[A-Za-z]\b)", _explicit_coefficient, text)
    tree = ast.parse(text.strip().replace("^", "**"), mode="eval")
    if sum(1 for _ in ast.walk(tree)) > 60:
        raise ValueError("表达式过长")

    def visit(node):
        if isinstance(node, ast.Name) and re.fullmatch(r"[A-Za-z][0-9]?", node.id):
            return Symbol(node.id)
        if isinstance(node, ast.Constant) and type(node.value) is int and abs(node.value) <= 10**9:
            return Integer(node.value)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            value = visit(node.operand)
            return -value if isinstance(node.op, ast.USub) else value
        if isinstance(node, ast.BinOp):
            left, right = visit(node.left), visit(node.right)
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            if isinstance(node.op, ast.Div) and right.is_Rational and right != 0:
                return left / right
            if isinstance(node.op, ast.Pow) and left.is_Symbol and right.is_Integer and 0 <= right <= 12:
                return left ** right
        raise ValueError("请用乘号明确乘法，仅支持常数除法和字母的非负整数次幂")

    return visit(tree.body)


def equation(text: str) -> Expr:
    parts = text.split("=")
    if len(parts) != 2:
        raise ValueError("每个等式必须有一个等号")
    return expression(parts[0]) - expression(parts[1])


def _step_holds(text: str, substitution: dict) -> bool:
    if len(text) > 481 or not 1 <= text.count("=") <= 7:
        raise ValueError("关键等式过长或等号数量不符合要求")
    parts = text.split("=")
    first = expression(parts[0]).subs(substitution, simultaneous=True)
    return all(expand(first - expression(term).subs(substitution, simultaneous=True)) == 0
               for term in parts[1:])


def check_polynomials(problem: Optional[PolynomialProblem], independent: Solution,
                      candidate: GeneratedQuestion) -> MathCheck:
    claims = candidate.solution.polynomial_answers
    if problem is None:
        if claims or candidate.polynomial_steps:
            return MathCheck(status="error", detail="独立解题未能从题面确认符号核验所需条件")
        return MathCheck(status="not_applicable", detail="未使用整式符号核验")
    try:
        unknowns = [expression(name) for name in problem.unknowns]
        if (not all(symbol.is_Symbol for symbol in unknowns) or len(set(unknowns)) != len(unknowns)
                or len(unknowns) > 4 or len(problem.givens) > 8):
            raise ValueError("待求对象或等式数量超出支持范围")
        if len(claims) != len(problem.targets) or len(independent.polynomial_answers) != len(problem.targets):
            raise ValueError("符号答案与所求表达式数量不一致")
        if not problem.targets or not candidate.polynomial_steps:
            raise ValueError("缺少所求表达式或关键等式")
        givens = [expand(equation(eq)) for eq in problem.givens]
        if unknowns:
            if not givens:
                raise ValueError("题面中缺少已知等式")
            matrix, constants = linear_eq_to_matrix(givens, unknowns)
            if any(value.free_symbols for value in matrix):
                raise ValueError("待求式仅支持常数系数")
            solutions = list(linsolve((matrix, constants), unknowns))
            if not solutions or any(value.free_symbols.intersection(unknowns) for value in solutions[0]):
                raise ValueError("已知等式无法唯一确定待求式")
            substitution = dict(zip(unknowns, solutions[0]))
        else:
            substitution = {}
        if any(expand(eq.subs(substitution, simultaneous=True)) != 0 for eq in givens):
            raise ValueError("已知等式不能同时成立")
        for index, eq in enumerate(candidate.polynomial_steps, 1):
            if not _step_holds(eq, substitution):
                raise ValueError(f"第 {index} 条关键等式不成立")
        for index, (target, claim, reference) in enumerate(zip(
            problem.targets, claims, independent.polynomial_answers
        ), 1):
            expected = expression(target).subs(substitution, simultaneous=True)
            if expand(expected - expression(claim)) != 0 or expand(expected - expression(reference)) != 0:
                raise ValueError(f"第 {index} 个符号答案与从题面推导的结果不等价")
    except (ValueError, SyntaxError, NonlinearError) as exc:
        return MathCheck(status="error", detail=f"整式核验失败：{exc}")
    return MathCheck(status="verified", detail="关键等式及符号答案均与题面已知条件相符")
