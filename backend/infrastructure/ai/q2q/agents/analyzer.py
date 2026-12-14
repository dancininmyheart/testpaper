from .base import BaseAgent
from ..knowledge import KnowledgeBase
from ..models import KnowledgeProfile, Question, TopicSelection


class AnalyzerAgent(BaseAgent):
    name = "analyzer"

    def run(self, question: Question, knowledge: KnowledgeBase) -> KnowledgeProfile:
        inputs = {"question": question.model_dump()}
        selection = self._ask("select_topics", {
            **inputs, "topic_index": knowledge.summary(),
        }, TopicSelection)
        ids = list(dict.fromkeys(selection.topic_ids))
        missing = [key for key in ids if key not in knowledge.topics]
        issues = list(selection.issues)
        if missing:
            issues.append("无法核对主题：" + "、".join(missing))
        valid = [key for key in ids if key in knowledge.topics]
        if not valid:
            return KnowledgeProfile(points=[], solution_outline="", mathematical_relations=[],
                                    difficulty_basis="", issues=issues + ["未找到候选主题"])
        profile = self._ask("match_key_points", {
            **inputs, "candidate_topics": [knowledge.topics[key] for key in valid],
        }, KnowledgeProfile)
        profile.issues.extend(issues + knowledge.check(profile, valid))
        return profile
