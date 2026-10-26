"""Conservative answer comparisons without evaluating model-produced expressions."""

from fractions import Fraction
import re


COMPARISON_VERSION = "syntax_preserving_v1"
_NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
_RATIONAL = re.compile(rf"^({_NUMBER})(?:\s*/\s*({_NUMBER}))?$")
_TOKENS = re.compile(r"\\[A-Za-z]+|(?:\d+(?:\.\d*)?|\.\d+)|[A-Za-z]+|[^\w\s]", re.UNICODE)


def normalize_answer_text(value: str) -> str:
    text = value.strip() if isinstance(value, str) else ""
    for opening, closing in (("$$", "$$"), ("$", "$"), (r"\(", r"\)"), (r"\[", r"\]")):
        if text.startswith(opening) and text.endswith(closing) and len(text) >= len(opening) + len(closing):
            return text[len(opening):-len(closing)].strip()
    return text


def _tokens(text: str) -> tuple[str, ...] | None:
    tokens = tuple(_TOKENS.findall(text))
    if "".join(tokens) != re.sub(r"\s+", "", text):
        return None
    stack = []
    for token in tokens:
        if token in {"(", "[", "{"}:
            stack.append(token)
        elif token in {")", "]", "}"}:
            if not stack or stack.pop() != {")": "(", "]": "[", "}": "{"}[token]:
                return None
    return None if stack else tokens


def compare_answers(student: str, reference: str) -> str:
    """Return equivalent, different (numeric only), or unknown; never execute input."""
    first, second = normalize_answer_text(student), normalize_answer_text(reference)
    if not first or not second or max(len(first), len(second)) > 4096:
        return "unknown"
    first_number, second_number = _RATIONAL.fullmatch(first), _RATIONAL.fullmatch(second)
    if first_number and second_number:
        try:
            # Bound exponents before Fraction constructs arbitrarily large integers.
            if any("e" in item.lower() and abs(int(item.lower().split("e")[1])) > 100
                   for match in (first_number, second_number) for item in match.groups() if item):
                return "unknown"
            values = [Fraction(match.group(1)) / Fraction(match.group(2) or "1")
                      for match in (first_number, second_number)]
        except (ValueError, ZeroDivisionError):
            return "unknown"
        return "equivalent" if values[0] == values[1] else "different"
    first_tokens, second_tokens = _tokens(first), _tokens(second)
    if first_tokens and first_tokens == second_tokens:
        return "equivalent"
    return "unknown"
