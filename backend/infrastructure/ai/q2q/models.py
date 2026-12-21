from typing import Annotated, List, Literal, Optional

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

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


class KnowledgePoint(Data):
    topic_id: str
    key_point: str = Field(min_length=1)
    role: Literal["primary", "essential_secondary"]
    evidence: str = Field(min_length=1)


class KnowledgeProfile(Data):
    points: List[KnowledgePoint]
    solution_outline: str
    mathematical_relations: List[str]
    difficulty_basis: str
    issues: IssueList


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
    answers_equivalent: bool
    solution_valid: bool
    scenario_changed: bool
    conditions_complete: bool
    demand_preserved: bool
    issues: IssueList
    uncertainties: IssueList


class MathCheck(Data):
    status: Literal["verified", "error", "not_applicable"]
    detail: str


class VerificationReport(Data):
    status: Literal["passed", "failed", "needs_review"]
    independent: IndependentSolution
    knowledge: Optional[KnowledgeProfile]
    math_check: MathCheck
    audit: Optional[Audit]
    issues: List[str]
