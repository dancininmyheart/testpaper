import re

from pydantic import Field

from .base import BaseAgent
from ..models import IssueList, OcrResult, SourceQuestion


class ParsedQuestion(SourceQuestion):
    # Presentation notes belong to the run, not to a future revised source.
    warnings: IssueList = Field(default_factory=list, exclude=True)


_FORMATTING = {"数字间空格已规范化", "题号格式已规范化", "公式排版已规范化", "空白与换行已规范化"}
_DIGITS = re.compile(
    r'(?:Markdown中的?)?数字被空格拆分[（(]如[“"]([0-9]+)[”"][）)][，,]'
    r'已按连续数字[“"]([0-9]+)[”"]等?处理', re.I,
)
_NUMBER = re.compile(r'题号中的?[“"]([0-9]+)[”"]已按[“"]([0-9]+)[”"]处理')


def _resolved_spacing(note: str, parsed: SourceQuestion) -> bool:
    """Accept old parser messages only if every clause describes unchanged digits."""
    question = parsed.question
    if not question:
        return False
    for part in re.split(r"[；;]", re.sub(r"\s+", "", note).removesuffix("。")):
        if match := _DIGITS.fullmatch(part):
            texts = [question.stem, *question.options, *question.subquestions]
            if match[1] != match[2] or not any(match[2] in re.findall(r"\d+(?:\.\d+)?", t) for t in texts):
                return False
        elif match := _NUMBER.fullmatch(part):
            if match[1] != match[2] or match[2] != parsed.number:
                return False
        else:
            return False
    return True


class ParserAgent(BaseAgent):
    name = "parser"

    def run(self, ocr: OcrResult) -> ParsedQuestion:
        parsed = self._ask("extract_question", {
            "markdown": ocr.markdown, "figure_references": ocr.figures,
        }, ParsedQuestion)
        issues, warnings = [], []
        for note in dict.fromkeys(parsed.issues + parsed.warnings):
            if note.removesuffix("。") in _FORMATTING or _resolved_spacing(note, parsed):
                warnings.append(note)
            else:
                issues.append(note)
        return parsed.model_copy(update={"issues": issues, "warnings": warnings})
