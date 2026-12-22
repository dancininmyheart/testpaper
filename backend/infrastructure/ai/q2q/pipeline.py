import json
import logging
from collections.abc import Iterable
from pathlib import Path

from openai import APIStatusError, OpenAI
from pydantic import BaseModel

from backend.infrastructure.ai.profiles import load_ai_profile

from . import KNOWLEDGE, PROMPTS, VariantEngine
from .agents.analyzer import AnalyzerAgent
from .agents.figure import FigureAgent, review
from .agents.generator import GeneratorAgent
from .agents.parser import ParserAgent
from .agents.verifier import VerifierAgent
from .knowledge import KnowledgeBase
from .models import GeneratedQuestion, KnowledgeProfile, SourceQuestion
from .ocr import read_image

logger = logging.getLogger(__name__)


def _write(path: Path, model: BaseModel):
    data = model.model_dump(mode="json")
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return data


def _issues(source: SourceQuestion, *, check_figure: bool = False) -> list[str]:
    issues = list(source.issues)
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
        "generated_question": None, "verification": None,
    }

    def stage(name, attempt=0):
        result.update(stage=name, attempts=attempt)
        progress(name, attempt)

    def finish(status, issues):
        result.update(status=status, issues=issues)
        return result

    def adapt(subject, knowledge, client, profile):
        stage("analyze")
        analyzer = AnalyzerAgent(client, profile, PROMPTS)
        generator = GeneratorAgent(client, profile, PROMPTS)
        verifier = VerifierAgent(client, profile, PROMPTS)
        knowledge_profile = analyzer.run(subject, knowledge)
        result["knowledge"] = _write(output / "knowledge.json", knowledge_profile)
        if knowledge_profile.issues:
            return finish("needs_review", knowledge_profile.issues)

        feedback = []
        for index in range(1, 4):
            stage("generate", index)
            attempt = output / f"attempt-{index:02d}"
            attempt.mkdir()
            candidate = generator.run(subject, knowledge_profile, feedback)
            result.update(
                question=candidate.question.model_dump(),
                reference_solution=candidate.solution.model_dump(exclude={"polynomial_answers"}),
                candidate_attempt=index, verification=None,
                generated_question=_write(attempt / "candidate.json", candidate),
            )
            stage("verify", index)
            verification = verifier.run(subject, knowledge_profile, candidate, analyzer, knowledge)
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
                markdown = _result_markdown(verification.knowledge, candidate)
                (output / "result.md").write_text(markdown, encoding="utf-8")
                result["stage"] = "complete"
                return finish("passed", [])
            feedback = verification.issues
        return finish("verification_failed", feedback)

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
                original = ParserAgent(client, profile, PROMPTS).run(ocr)
                result["warnings"] = original.warnings
                result["source"] = _write(output / "source.json", original)
                if problems := _issues(original):
                    return finish("needs_review", problems)

            subject = original.question
            if check_figure:
                stage("figure_check")
                try:
                    check = FigureAgent(client, profile, PROMPTS).check(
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
    except APIStatusError as exc:
        return finish("error", [f"模型服务请求失败（HTTP {exc.status_code}），请核对服务配置后重试"])
    except Exception as exc:
        logger.warning("Q2Q failed at %s (%s)", result["stage"], type(exc).__name__)
        # Provider exception messages can contain private input, URLs or tokens.
        if result["stage"] == "ocr":
            return finish("error", ["图片识别失败，请检查图片、MinerU 配置和网络后重试"])
        return finish("error", ["单题改编中断，请检查题面、模型配置与网络后重试"])


def _result_markdown(profile: KnowledgeProfile, candidate: GeneratedQuestion) -> str:
    lines = ["# Q2Q 新题与解答", "", "## 知识点", ""]
    for point in profile.points:
        role = "主考点" if point.role == "primary" else "必需次考点"
        lines.append(f"- **{role}** · `{point.topic_id}` {point.key_point}")
    question = candidate.question
    lines.extend(["", "## 新题", "", f"**{question.type}**", "", question.stem, ""])
    lines.extend(f"- {option}" for option in question.options)
    lines.extend(f"{i}. {text}" for i, text in enumerate(question.subquestions, 1))
    lines.extend(["", "## 解答", ""])
    lines.extend(f"{i}. {text}" for i, text in enumerate(candidate.solution.steps, 1))
    lines.extend(["", "**最终答案**", ""])
    lines.extend(f"{i}. {text}" for i, text in enumerate(candidate.solution.answers, 1))
    return "\n".join(lines) + "\n"
