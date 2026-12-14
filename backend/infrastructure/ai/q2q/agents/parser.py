from .base import BaseAgent
from ..models import OcrResult, SourceQuestion


class ParserAgent(BaseAgent):
    name = "parser"

    def run(self, ocr: OcrResult) -> SourceQuestion:
        return self._ask("extract_question", {
            "markdown": ocr.markdown, "figure_references": ocr.figures,
        }, SourceQuestion)
