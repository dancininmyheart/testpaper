import json
import logging
import re
from collections.abc import Iterable
from pathlib import Path

from openai import APIStatusError, OpenAI
from pydantic import BaseModel

from backend.infrastructure.ai.profiles import load_ai_profile

from . import KNOWLEDGE, PROMPTS, VariantEngine
from .agents.analyzer import AnalyzerAgent
from .agents.base import ResponseTruncated
from .agents.figure import FigureAgent, review
from .agents.generator import GeneratorAgent
from .agents.parser import ParserAgent
from .agents.verifier import VerifierAgent
from .knowledge import KnowledgeBase
from .models import GeneratedQuestion, GenerationPlan, RevisionRequest, SourceQuestion
from .novelty import question_key
from .ocr import read_image
from .planning import build_plan, rank_options

logger = logging.getLogger(__name__)
_PART_NUMBER = re.compile(r"^\s*[（(]\s*\d+\s*[)）]")


def _write(path: Path, model: BaseModel | dict):
    data = model.model_dump(mode="json") if isinstance(model, BaseModel) else model
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return data


def _issues(source: SourceQuestion, *, check_figure: bool = False) -> list[str]:
    issues = list(source.issues)
    if source.question_count == 1 and source.question and len(source.question.subquestions) == 1:
        # 仅忽略整条都在描述编号或后续小问的提醒，保留包含其他疑点的记录。
        numbering_note = (
            r"(?:仅识别到小题编号“?[(（]\d+[)）]”?，)?"
            r"(?:(?:未见|缺少)大题题号(?:，无法确认是否还有其他小问)?|无法确认是否还有其他小问)。?"
        )
        issues = [issue for issue in issues if not re.fullmatch(numbering_note, issue.strip())]
        if _PART_NUMBER.fullmatch(source.question.subquestions[0]):
            issues.append("小问内容为空，请核对题面")
    if source.question_count > 1:
        issues.append("图片包含多道独立题目，请裁剪为单题后重试")
    elif source.question_count == 0 or source.question is None:
        issues.append("未提取到完整题面")
    elif source.question.type == "未知":
        issues.append("无法确认题型")
    elif source.question.type in {"单选题", "多选题"} and len(source.question.options) < 2:
        issues.append("选择题缺少完整选项")
    if source.requires_unreadable_figure and not check_figure:
        issues.append("缺少可从文字恢复的关键图形条件，请核对原图并补全题面。")
    return list(dict.fromkeys(issues))


def run_variant(engine: VariantEngine, source, image, output, config, progress, *,
                figure_urls: Iterable[str] | None = None) -> dict:
    result = {
        "status": "error", "stage": "prepare", "issues": [], "attempts": 0, "attempt_summaries": [],
        "knowledge_sha256": config.get("knowledge_sha256"), "source": None, "knowledge": None,
        "question": None, "reference_solution": None, "candidate_attempt": None,
        "generated_question": None, "verification": None, "plan": None,
    }
    usage = []

    def stage(name, attempt=0):
        result.update(stage=name, attempts=attempt)
        progress(name, attempt)

    def finish(status, issues):
        result.update(status=status, issues=issues)
        # Keep usage with private job artifacts, never log model responses or file paths.
        record = {key: result[key] for key in ("status", "stage", "attempts", "issues", "knowledge_sha256")}
        try:
            _write(output / "run.json", dict(record, token_usage=usage))
        except OSError:
            logger.warning("Could not persist Q2Q usage at %s", result["stage"])
        return result

    def adapt(subject, knowledge, client, profile):
        stage("analyze")
        analyzer = AnalyzerAgent(client, profile, PROMPTS, usage=usage)
        generator = GeneratorAgent(client, profile, PROMPTS, usage=usage)
        verifier = VerifierAgent(client, profile, PROMPTS, usage=usage)
        knowledge_profile = analyzer.run(subject, knowledge)
        result["knowledge"] = _write(output / "knowledge.json", knowledge_profile)
        if knowledge_profile.issues:
            return finish("needs_review", knowledge_profile.issues)

        stage("plan")
        candidates = knowledge.candidate_points(knowledge_profile)
        options = analyzer.suggest_variations(subject, knowledge_profile, candidates) if candidates else []
        plans = [build_plan(knowledge_profile, option) for option in rank_options(options, candidates)]
        _write(output / "planning.json", {"candidate_count": len(candidates),
                                          "plans": [plan.model_dump() for plan in plans]})
        if not plans:
            reason = "未找到可行的关联考点方案" if candidates else "同分支和适用年级内无候选考点"
            return finish("needs_review", [reason])

        plan, revision = plans.pop(0), None
        profile_cache = {}
        rejected_questions = set()
        previous_conflict = None
        for index in range(1, 4):
            stage("generate", index)
            attempt = output / f"attempt-{index:02d}"
            attempt.mkdir()
            plan_data = _write(attempt / "plan.json", plan)
            candidate = generator.run(subject, knowledge_profile, plan, revision)
            result.update(
                question=candidate.question.model_dump(),
                reference_solution=candidate.solution.model_dump(exclude={"polynomial_answers"}),
                candidate_attempt=index, verification=None, plan=plan_data,
                generated_question=_write(attempt / "candidate.json", candidate),
            )
            stage("verify", index)
            verification = verifier.run(subject, knowledge_profile, candidate, analyzer, knowledge, plan,
                                        profile_cache=profile_cache)
            key = question_key(candidate.question)
            repeated = key in rejected_questions
            if repeated:
                verification.status = "failed"
                verification.issues.append("重复使用已因题面问题被拒绝的候选，请重新构造")
            result["verification"] = _write(attempt / "verification.json", verification)
            result["attempt_summaries"].append({
                "attempt": index, "status": verification.status, "issues": verification.issues,
            })
            if verification.status == "needs_review":
                return finish("needs_review", verification.issues)
            if verification.status == "passed":
                if verification.knowledge is None:
                    return finish("error", ["缺少新题考点记录，请重新生成"])
                stage("export", index)
                markdown = _result_markdown(plan, candidate)
                (output / "result.md").write_text(markdown, encoding="utf-8")
                result["stage"] = "complete"
                return finish("passed", [])
            audit = verification.audit
            reason = audit.switch_reason if audit else None
            conflict = verification.plan_check.issues if verification.plan_check else []
            novelty_failed = audit and not audit.novelty_sufficient
            rebuild = repeated or bool(conflict) or (audit and (
                novelty_failed or not audit.scenario_compliant or not audit.demand_preserved))
            if rebuild:
                rejected_questions.add(key)
            if not reason and plans:
                if repeated or novelty_failed:
                    reason = "题面重复，切换方案"
                elif conflict and conflict == previous_conflict:
                    reason = "连续出现相同考点冲突，切换方案"
            previous_conflict = conflict
            revision = RevisionRequest(previous=candidate, issues=verification.issues, switch_reason=reason,
                                       mode="rebuild" if rebuild or reason else "repair")
            _write(attempt / "revision.json", revision)
            if index == 3:
                return finish("verification_failed", verification.issues)
            if reason:
                if not plans:
                    return finish("needs_review", [*verification.issues, "无可用备选方案"])
                plan, revision = plans.pop(0), None
                previous_conflict = None

    try:
        if (source is None) == (image is None):
            return finish("error", ["请选择一道项目题或上传一张题目图片"])
        if config.get("configuration_error") or config != engine.snapshot():
            return finish("error", ["生成配置、提示词或知识库不可用或已变更，请核对后重新提交"])
        knowledge = KnowledgeBase(KNOWLEDGE)
        if knowledge.sha256 != config["knowledge_sha256"]:
            return finish("error", ["课程知识库已变更，请重新提交"])

        check_figure = False
        if source is not None:
            stage("parse")
            original = SourceQuestion.model_validate(source)
            result["source"] = _write(output / "source.json", original)
            check_figure = bool(original.figure_refs or figure_urls)
            if problems := _issues(original, check_figure=check_figure):
                return finish("needs_review", problems)

        try:
            profile = load_ai_profile(engine.config_path, config["profile"])
        except (OSError, ValueError):
            return finish("error", ["请检查 Q2Q_TEXT_PROFILE、模型配置及其 API 密钥环境变量"])
        if profile.role == "vision" or profile.use_responses_api:
            return finish("error", ["请选择兼容 Chat Completions 的文本模型配置"])

        with OpenAI(api_key=profile.api_key, base_url=profile.base_url, timeout=profile.timeout_sec,
                    max_retries=profile.max_retries) as client:
            if image is not None:
                stage("ocr")
                ocr = read_image(image, engine.config_path, config["mineru_profile"], output)
                stage("parse")
                original = ParserAgent(client, profile, PROMPTS, usage=usage).run(ocr)
                result["warnings"] = original.warnings
                result["source"] = _write(output / "source.json", original)
                if problems := _issues(original):
                    return finish("needs_review", problems)

            subject = original.question
            if check_figure:
                stage("figure_check")
                try:
                    check = FigureAgent(client, profile, PROMPTS, usage=usage).check(
                        subject, figure_urls or [], engine.config_path, OpenAI,
                    )
                except Exception as exc:
                    # A missing vision credential or uncertain interpretation
                    # must not discard a usable teacher-approved question.
                    logger.warning("Q2Q figure check unavailable (%s)", type(exc).__name__)
                    check = review("图形核对未完成，请检查图文模型配置或网络。")
                result["figure_check"] = check.model_dump()
                if check.status == "needs_review":
                    return finish("needs_review", check.issues)
                if check.status == "supplemented":
                    stem = subject.stem + "\n\n图中已知条件：\n" + "\n".join(check.conditions)
                    subject = subject.model_copy(update={"stem": stem})

            return adapt(subject, knowledge, client, profile)
    except ResponseTruncated:
        return finish("error", ["模型精简重试后仍达到输出长度限制，请检查 Q2Q 模型的 max_tokens 配置"])
    except APIStatusError as exc:
        return finish("error", [f"模型服务请求失败（HTTP {exc.status_code}），请核对服务配置后重试"])
    except Exception as exc:
        logger.warning("Q2Q failed at %s (%s)", result["stage"], type(exc).__name__)
        # Provider exception messages can contain private input, URLs or tokens.
        if result["stage"] == "ocr":
            return finish("error", ["图片识别失败，请检查图片、MinerU 配置和网络后重试"])
        return finish("error", ["单题改编中断，请检查题面、模型配置与网络后重试"])


def _result_markdown(plan: GenerationPlan, candidate: GeneratedQuestion) -> str:
    question = candidate.question
    lines = ["# 新题", "", f"**{question.type}**", "", question.stem, ""]
    lines.extend(f"- {option}" for option in question.options)
    for i, text in enumerate(question.subquestions, 1):
        if question.options or i > 1:
            lines.append("")
        lines.append(text if _PART_NUMBER.match(text) else f"{i}. {text}")
    lines.extend(["", "## 解答", ""])
    lines.extend(f"{i}. {text}" for i, text in enumerate(candidate.solution.steps, 1))
    lines.extend(["", "**最终答案**", ""])
    lines.extend(f"{i}. {text}" for i, text in enumerate(candidate.solution.answers, 1))
    lines.extend(["", "## 考点说明", ""])
    for role, points in [("主考点", plan.primary), ("必要次考点", plan.secondary),
                         ("新增次考点", [plan.option.added])]:
        lines.extend(f"- **{role}** · `{p.point_id}` {p.key_point}" for p in points)
    return "\n".join(lines) + "\n"
