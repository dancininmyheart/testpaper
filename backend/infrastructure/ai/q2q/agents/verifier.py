from .analyzer import AnalyzerAgent
from .base import BaseAgent
from ..knowledge import KnowledgeBase
from ..math_checks import check_polynomials
from ..planning import check_points
from ..novelty import copied_structure
from ..models import (Audit, GeneratedQuestion, GenerationPlan, IndependentSolution, KnowledgeProfile,
                      MathCheck, Question, VerificationReport)


class VerifierAgent(BaseAgent):
    name = "verifier"

    def run(self, source: Question, profile: KnowledgeProfile, candidate: GeneratedQuestion,
            analyzer: AnalyzerAgent, knowledge: KnowledgeBase, plan: GenerationPlan, *,
            profile_cache=None) -> VerificationReport:
        independent = self._ask("solve_independently", {
            "question": candidate.question.model_dump(),
        }, IndependentSolution)
        math_check = MathCheck(status="not_applicable", detail="独立解题未完成")
        if independent.invalid_question or independent.solution is None or independent.issues:
            status = "failed" if independent.invalid_question else "needs_review"
            return VerificationReport(status=status, independent=independent,
                                      knowledge=None, math_check=math_check, audit=None,
                                      issues=independent.issues or ["未得到可复核的独立解答"])

        new_profile = analyzer.run(candidate.question, knowledge, cache=profile_cache)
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
            "plan": plan.model_dump(),
        }, Audit)
        failures = list(audit.issues)
        copied = copied_structure(source, candidate.question)
        if copied:
            failures.append(copied)
        if copied or audit.source_recoverable_after_added_step:
            audit.novelty_sufficient = False
        if audit.source_recoverable_after_added_step:
            failures.append("完成新增步骤后可还原原题")
        criteria = (
            (audit.answers_equivalent, "参考解答与独立答案不等价"),
            (audit.solution_valid, "解答有错误、遗漏或与结构化答案不一致"),
            (audit.scenario_compliant, "情景不符合命题方案"),
            (audit.novelty_sufficient, "新题与原题重复程度过高，需重构题面"),
            (audit.conditions_complete, "新题条件缺失或冲突"),
            (audit.demand_preserved, "核心考点、新增考点的必要性、推理变化或难度不符合要求"),
        )
        failures.extend(message for ok, message in criteria if not ok)
        if source.type != candidate.question.type:
            failures.append("新题题型与原题不一致")
        if len(source.subquestions) != len(candidate.question.subquestions):
            failures.append("新题小问数量与原题不一致")
        plan_check = None if new_profile.issues else check_points(plan, new_profile)
        if plan_check:
            failures.extend(plan_check.issues)
        if audit.switch_reason:
            failures.append(audit.switch_reason)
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
                                  plan_check=plan_check,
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
