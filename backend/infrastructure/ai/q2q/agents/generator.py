from typing import Optional

from .base import BaseAgent
from ..models import GeneratedQuestion, GenerationPlan, KnowledgeProfile, Question, RevisionRequest


class GeneratorAgent(BaseAgent):
    name = "generator"

    def run(self, source: Question, profile: KnowledgeProfile, plan: GenerationPlan,
            revision: Optional[RevisionRequest] = None) -> GeneratedQuestion:
        inputs = {"source": source.model_dump(), "difficulty_basis": profile.difficulty_basis,
                  "plan": plan.model_dump()}
        if revision:
            inputs["revision"] = revision.model_dump()
        return self._ask("generate_question", inputs, GeneratedQuestion)
