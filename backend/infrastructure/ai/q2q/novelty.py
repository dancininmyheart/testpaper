import re
from typing import Optional

from .models import Question


def _normalize(text: str) -> str:
    return re.sub(r"\\(?:left|right)\b|\\[,;!]|[\s$]", "", text)


def question_key(question: Question) -> tuple:
    return (question.type, _normalize(question.stem),
            tuple(map(_normalize, question.options)), tuple(map(_normalize, question.subquestions)))


def _system_target(question: Question):
    # 仅匹配明确的单问方程组求值格式，其他结构由独立审核判断。
    if question.subquestions:
        return None
    stem = _normalize(question.stem)
    system = re.search(r"\\begin\{(?:array|cases)\}(?:\{[lcr|]+\})?(.+?)\\end\{(?:array|cases)\}", stem)
    target = re.search(r"求([^，。？]+?)的值[。？]?$", stem)
    if system and target:
        rows = system[1].replace("&", "").split(r"\\")
        return sorted(row.rstrip(",，") for row in rows), target[1]


def copied_structure(source: Question, candidate: Question) -> Optional[str]:
    if question_key(source) == question_key(candidate):
        return "新题与原题完全重复"
    original = _system_target(source)
    if original and original == _system_target(candidate):
        return "原方程组和求值式均未改变，请同时重构两者"
    return None
