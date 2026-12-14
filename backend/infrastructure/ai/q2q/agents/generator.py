from .base import BaseAgent
from ..models import GeneratedQuestion, KnowledgeProfile, Question


class GeneratorAgent(BaseAgent):
    name = "generator"

    def run(self, source: Question, profile: KnowledgeProfile, feedback: list[str]) -> GeneratedQuestion:
        inputs = {"source": source.model_dump(), "knowledge": profile.model_dump()}
        if feedback:
            inputs["required_corrections"] = feedback
        return self._ask("generate_question", inputs, GeneratedQuestion)
