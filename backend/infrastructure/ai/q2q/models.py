from typing import Annotated, List, Literal, Optional

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationInfo, field_validator
from pydantic.json_schema import SkipJsonSchema

NonEmptyText = Annotated[str, Field(min_length=1)]


def is_placeholder(item: str) -> bool:
    # Some providers fill an empty list with a literal negative response.
    return not item or item.rstrip("。.") in {"无", "无异常", "无问题", "无疑点"}


def _reported_issues(items: list[str]) -> list[str]:
    return list(dict.fromkeys(item for item in items if not is_placeholder(item)))


IssueList = Annotated[List[str], AfterValidator(_reported_issues)]


class Data(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class OcrResult(Data):
    batch_id: str
    markdown: str = Field(min_length=1)
    figures: List[str]


QuestionType = Literal["单选题", "多选题", "填空题", "解答题", "判断题", "简答题", "未知"]


class Question(Data):
    type: QuestionType
    stem: str = Field(min_length=1)
    options: List[NonEmptyText]
    subquestions: List[NonEmptyText]


class SourceQuestion(Data):
    question_count: int = Field(ge=0)
    number: Optional[str]
    question: Optional[Question]
    original_answer: Optional[str]
    figure_refs: List[str]
    requires_unreadable_figure: bool
    issues: IssueList


class TopicSelection(Data):
    topic_ids: List[str]
    issues: IssueList


class PointRef(Data, frozen=True):
    topic_id: str
    point_id: str = Field(min_length=1)
    key_point: str = Field(min_length=1)


class KnowledgePoint(PointRef, frozen=False):
    # 分析模型只返回主题和考点原文，编号由知识库校验时补全。
    point_id: SkipJsonSchema[Optional[str]] = None
    role: Literal["primary", "essential_secondary"]
    evidence: str = Field(min_length=1)


class KnowledgeProfile(Data):
    points: List[KnowledgePoint]
    solution_outline: str
    mathematical_relations: List[str]
    difficulty_basis: str
    issues: IssueList


class VariationDetails(Data):
    core_method: str = Field(min_length=1)
    reconstruction: str = Field(min_length=1)
    change_type: Literal["条件组合", "运算结构", "间接提取"]
    insertion: str = Field(min_length=1)
    justification: str = Field(min_length=1)
    added_steps: int = Field(ge=0, le=1)
    reading_increase: bool


class PlanOption(VariationDetails):
    added: PointRef
    supports: PointRef


class Variation(VariationDetails):
    candidate_id: int = Field(ge=1)


class Variations(Data):
    options: List[Variation] = Field(max_length=3)

    @field_validator("options")
    @classmethod
    def check_choices(cls, options, info: ValidationInfo):
        if info.context:
            valid = {c["id"] for c in info.context["candidates"]}
            if len(options) > info.context["max_options"] or any(o.candidate_id not in valid for o in options):
                raise ValueError("选点超出本次范围或数量")
        return options


class GenerationPlan(Data):
    target_type: str = "保持原题求解目标类型"
    allowed_change: str = "保留核心数学思想，可同时重构主要条件和所求式，不增加独立任务"
    primary: List[PointRef]
    secondary: List[PointRef]
    core_relations: List[str]
    option: PlanOption


class PlanCheck(Data):
    primary_ok: bool
    secondary_ok: bool
    added_ok: bool
    issues: List[str]


class Solution(Data):
    steps: List[NonEmptyText] = Field(min_length=1)
    answers: List[NonEmptyText] = Field(min_length=1)
    selected_options: List[str]
    polynomial_answers: List[str]


class GeneratedQuestion(Data):
    retained_task: str = Field(min_length=1)
    scenario_difference: str = Field(min_length=1)
    question: Question
    solution: Solution
    polynomial_steps: List[str]


class RevisionRequest(Data):
    mode: Literal["repair", "rebuild"] = "repair"
    previous: GeneratedQuestion
    issues: List[str]
    switch_reason: Optional[str] = None


class PolynomialProblem(Data):
    unknowns: List[str]
    givens: List[str]
    targets: List[str]


class IndependentSolution(Data):
    solution: Optional[Solution]
    polynomial_problem: Optional[PolynomialProblem]
    invalid_question: bool
    issues: IssueList


class Audit(Data):
    novelty_sufficient: bool
    source_recoverable_after_added_step: bool
    answers_equivalent: bool
    solution_valid: bool
    scenario_changed: Optional[bool] = None
    scenario_compliant: Optional[bool] = None
    switch_reason: Optional[str] = Field(default=None, min_length=1)
    conditions_complete: bool
    demand_preserved: bool
    issues: IssueList
    uncertainties: IssueList


class MathCheck(Data):
    status: Literal["verified", "error", "not_applicable"]
    detail: str


class VerificationReport(Data):
    plan_check: Optional[PlanCheck] = None
    status: Literal["passed", "failed", "needs_review"]
    independent: IndependentSolution
    knowledge: Optional[KnowledgeProfile]
    math_check: MathCheck
    audit: Optional[Audit]
    issues: List[str]
