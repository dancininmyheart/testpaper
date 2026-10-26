"""Conservative release checks for the synthetic answer-evidence experiment.

This guard checks references and textual fidelity, not mathematical correctness,
handwriting accuracy, or semantic question ownership. It only reads the public
question domain and transcript blocks; it has no access to assessment gold.
"""

from __future__ import annotations

from collections.abc import Mapping
import math
import re
from typing import Any


def normalize_text(text: str) -> str:
    """Remove whitespace and one matched outer math wrapper, preserving syntax.

    No expression evaluation, Unicode folding, unit conversion, LaTeX rewriting,
    or algebraic simplification is performed. Internal delimiters remain intact.
    """
    if not isinstance(text, str):
        raise TypeError("normalize_text expects a string")
    normalized = text.strip()
    for opening, closing in (("$$", "$$"), (r"\(", r"\)"), (r"\[", r"\]"), ("$", "$")):
        if (
            len(normalized) >= len(opening) + len(closing)
            and normalized.startswith(opening)
            and normalized.endswith(closing)
        ):
            normalized = normalized[len(opening):-len(closing)]
            break
    return re.sub(r"\s+", "", normalized)


def _in_question_scope(answer: Mapping, questions: Any) -> bool:
    question_id = answer.get("question_id")
    sub_question_id = answer.get("sub_question_id")
    if not isinstance(question_id, str) or not question_id or not isinstance(questions, list):
        return False
    if sub_question_id is not None and not isinstance(sub_question_id, str):
        return False
    for question in questions:
        if not isinstance(question, Mapping) or question.get("question_id") != question_id:
            continue
        if sub_question_id in (None, ""):
            return True
        sub_questions = question.get("sub_questions", [])
        if isinstance(sub_questions, list) and any(
            isinstance(sub_question, Mapping)
            and sub_question.get("sub_question_id") == sub_question_id
            for sub_question in sub_questions
        ):
            return True
    return False


def _valid_confidences(answer: Mapping) -> bool:
    values = []
    if "confidence" in answer:
        values.append(answer.get("confidence"))
    trace = answer.get("trace")
    if isinstance(trace, Mapping) and "confidence" in trace:
        values.append(trace.get("confidence"))
    return all(
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and 0 <= value <= 1
        and math.isfinite(value)
        for value in values
    )


def _result(reasons: list[str]) -> dict:
    return {"accepted": not reasons, "reasons": list(dict.fromkeys(reasons))}


def validate_answer(
    answer: Any,
    public_case: Any,
    *,
    require_binding: bool = True,
    preserve_text: bool = True,
    check_source: bool = True,
) -> dict:
    """Return a release decision using only public questions and source blocks.

    Non-answered observations always abstain; no score is assigned. With binding
    disabled, both evidence checks are skipped. With source checking disabled,
    nonempty quotes remain necessary for text checking, but their block identity,
    channel and membership are not checked. Removing text checking still enforces
    source validity. A legal but semantically wrong question binding may escape.
    """
    if not isinstance(answer, Mapping):
        return _result(["invalid_answer"])
    if not isinstance(public_case, Mapping):
        return _result(["invalid_public_case"])

    reasons = []
    if not _in_question_scope(answer, public_case.get("questions")):
        reasons.append("invalid_question_scope")
    if answer.get("status") != "answered":
        reasons.append("not_answered")
    text = answer.get("student_answer_text")
    text_is_valid = isinstance(text, str) and bool(normalize_text(text))
    if not text_is_valid:
        reasons.append("empty_answer")
    if not _valid_confidences(answer):
        reasons.append("invalid_confidence")
    if not require_binding:
        return _result(reasons)

    evidence = answer.get("evidence")
    if not isinstance(evidence, list) or not evidence:
        return _result(reasons + ["missing_evidence"])

    blocks = public_case.get("blocks") if check_source else None
    quotes = []
    valid_quotes = True
    for reference in evidence:
        if not isinstance(reference, Mapping):
            reasons.append("invalid_evidence")
            valid_quotes = False
            continue
        quote = reference.get("quote")
        if not isinstance(quote, str) or not normalize_text(quote):
            reasons.append("empty_quote")
            valid_quotes = False
            continue
        quotes.append(quote)
        if not check_source:
            continue

        block_id = reference.get("block_id")
        if not isinstance(block_id, str) or not block_id:
            reasons.append("invalid_source_id")
            continue
        matches = [
            block for block in blocks
            if isinstance(block, Mapping) and block.get("block_id") == block_id
        ] if isinstance(blocks, list) else []
        if not matches:
            reasons.append("unknown_source")
            continue
        if len(matches) != 1:
            reasons.append("ambiguous_source")
            continue
        block = matches[0]
        if block.get("channel") != "student":
            reasons.append("non_student_source")
        block_text = block.get("text")
        if not isinstance(block_text, str) or quote not in block_text:
            reasons.append("quote_not_in_source")

    if preserve_text and text_is_valid and valid_quotes:
        if normalize_text(text) != normalize_text("".join(quotes)):
            reasons.append("text_mismatch")
    return _result(reasons)
