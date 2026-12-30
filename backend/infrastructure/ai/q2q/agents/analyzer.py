from .base import BaseAgent
from ..knowledge import KnowledgeBase
from ..novelty import question_key
from ..models import KnowledgeProfile, PlanOption, Question, TopicSelection, Variations


class AnalyzerAgent(BaseAgent):
    name = "analyzer"

    def suggest_variations(self, source: Question, profile: KnowledgeProfile,
                           candidates: list[dict]) -> list[PlanOption]:
        # 同主题优先，各主题轮流取点，避免截短时只留下知识库的第一章。
        pairs = [(c, p) for c in candidates for p in c["supports"]]
        groups = {}
        for c, p in sorted(pairs, key=lambda pair: pair[0]["topic_id"] != pair[1]["topic_id"]):
            groups.setdefault(c["topic_id"], []).append((c, p))
        shortlist = [group[i] for i in range(10) for group in groups.values() if i < len(group)][:10]
        rows = [{"id": i, "新增": c["key_point"], "服务主考点": p["key_point"]}
                for i, (c, p) in enumerate(shortlist, 1)]
        inputs = {"source": source.model_dump(), "solution": profile.solution_outline,
                  "secondary": [p.key_point for p in profile.points if p.role == "essential_secondary"],
                  "candidates": rows, "max_options": 3}
        result = self._ask("suggest_variations", inputs, Variations,
                           compact_inputs={**inputs, "candidates": rows[:6], "max_options": 1})
        options = []
        for choice in result.options:
            c, p = shortlist[choice.candidate_id - 1]
            options.append(PlanOption(added={k: c[k] for k in ("topic_id", "point_id", "key_point")},
                                      supports=p, **choice.model_dump(exclude={"candidate_id"})))
        return options

    def run(self, question: Question, knowledge: KnowledgeBase, *, cache=None) -> KnowledgeProfile:
        key = question_key(question)
        if cache is not None and key in cache:
            return cache[key]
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
        if cache is not None and not profile.issues:
            cache[key] = profile
        return profile
