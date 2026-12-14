from .analyzer import AnalyzerAgent
from .base import BaseAgent
from ..knowledge import KnowledgeBase
from ..math_checks import check_polynomials
from ..models import (Audit, GeneratedQuestion, IndependentSolution, KnowledgeProfile,
                      MathCheck, Question, VerificationReport)


class VerifierAgent(BaseAgent):
    name = "verifier"

    def run(self, source: Question, profile: KnowledgeProfile, candidate: GeneratedQuestion,
            analyzer: AnalyzerAgent, knowledge: KnowledgeBase) -> VerificationReport:
        independent = self._ask("solve_independently", {
            "question": candidate.question.model_dump(),
        }, IndependentSolution)
        math_check = MathCheck(status="not_applicable", detail="独立解题未完成")
        if independent.invalid_question or independent.solution is None or independent.issues:
            status = "failed" if independent.invalid_question else "needs_review"
            return VerificationReport(status=status, independent=independent,
                                      knowledge=None, math_check=math_check, audit=None,
                                      issues=independent.issues or ["未得到可复核的独立解答"])

        new_profile = analyzer.run(candidate.question, knowledge)
        math_check = check_polynomials(independent.polynomial_problem, independent.solution, candidate)
        requires_polynomials = any(
            p.topic_id == "A1-2" and p.key_point == "整式的加减（合并同类项、去括号）"
            and p.role == "primary" for p in profile.points
        )
        if requires_polynomials and math_check.status == "not_applicable":
            math_check = MathCheck(status="error", detail="整式加减题需要提供可核验的关键等式与答案")
        audit = self._ask("audit_candidate", {
            "source": source.model_dump(), "source_knowledge": profile.model_dump(),
            "candidate": candidate.model_dump(), "independent": independent.model_dump(),
            "candidate_knowledge": new_profile.model_dump(),
        }, Audit)
        failures = list(audit.issues)
        criteria = (
            (audit.answers_equivalent, "参考解答与独立答案不等价"),
            (audit.solution_valid, "解答有错误、遗漏或与结构化答案不一致"),
            (audit.scenario_changed, "情景差异不足"),
            (audit.conditions_complete, "新题条件缺失或冲突"),
            (audit.demand_preserved, "解题负担、难度或必要步骤发生漂移"),
        )
        failures.extend(message for ok, message in criteria if not ok)
        if source.type != candidate.question.type:
            failures.append("新题题型与原题不一致")
        if len(source.subquestions) != len(candidate.question.subquestions):
            failures.append("新题小问数量与原题不一致")
        if not new_profile.issues:
            for role, label in (("primary", "主考点"), ("essential_secondary", "必需次考点")):
                original = {(p.topic_id, p.key_point) for p in profile.points if p.role == role}
                revised = {(p.topic_id, p.key_point) for p in new_profile.points if p.role == role}
                if original != revised:
                    removed = "、".join(f"{key} {name}" for key, name in sorted(original - revised))
                    added = "、".join(f"{key} {name}" for key, name in sorted(revised - original))
                    failures.append(f"{label}不同。缺少：{removed or '无'}。新增：{added or '无'}")
        self._check_options(candidate, independent, failures)
        if math_check.status == "error":
            failures.append(math_check.detail)
        uncertainties = new_profile.issues + audit.uncertainties
        if failures:
            status, issues = "failed", failures
        elif uncertainties:
            status, issues = "needs_review", uncertainties
        else:
            status, issues = "passed", []
        return VerificationReport(status=status, independent=independent, knowledge=new_profile,
                                  math_check=math_check, audit=audit, issues=list(dict.fromkeys(issues)))

    @staticmethod
    def _check_options(candidate: GeneratedQuestion, independent: IndependentSolution, failures: list[str]):
        question = candidate.question
        proposed = candidate.solution.selected_options
        reference = independent.solution.selected_options
        if question.type not in ("单选题", "多选题"):
            if proposed or reference:
                failures.append("非选择题无需指定正确选项")
            return
        expected_labels = {chr(65 + index) for index in range(len(question.options))}
        if (len(expected_labels) < 2 or not proposed or not set(proposed) <= expected_labels
                or set(proposed) != set(reference) or len(set(proposed)) != len(proposed)
                or len(set(reference)) != len(reference)
                or question.type == "单选题" and len(proposed) != 1):
            failures.append("正确选项与独立解答不符或超出题面选项")
