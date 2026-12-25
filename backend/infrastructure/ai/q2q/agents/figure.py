import os
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Literal

from pydantic import StrictBool

from backend.infrastructure.ai.profiles import load_ai_profile

from .. import PROMPTS
from ..models import Data, IssueList, NonEmptyText, Question, is_placeholder
from .base import BaseAgent


class TextCheck(Data):
    sufficient: StrictBool
    missing: IssueList


class FigureEvidence(Data):
    conditions: list[NonEmptyText]
    issues: IssueList


class FigureCheck(FigureEvidence):
    status: Literal["text_sufficient", "supplemented", "needs_review"]


def review(reason: str) -> FigureCheck:
    return FigureCheck(status="needs_review", conditions=[],
                       issues=[reason, "请核对原图，将缺少的图形条件补充到题面后重试。"])


class FigureAgent(BaseAgent):
    name = "figure"

    def check(self, question: Question, urls: Iterable[str], config_path: Path, client_factory) -> FigureCheck:
        inputs = {"question": question.model_dump()}
        text = self._ask("check_figure_text", inputs, TextCheck)
        if text.sufficient and not text.missing:
            return FigureCheck(status="text_sufficient", conditions=[], issues=[])

        # Figure references from the source are hints, never locations. Only
        # accept the independently supplied images from the storage adapter.
        try:
            urls = list(urls)
        except (OSError, ValueError):
            return review("题目关联的插图无法读取或过大，请核对项目配图。")
        if not urls or not all(re.fullmatch(r"data:image/(?:png|jpe?g|webp|gif);base64,[A-Za-z0-9+/]+=*", url)
                               for url in urls):
            return review("题面依赖图形，但没有可用的关联图片。")
        profile = load_ai_profile(config_path, os.getenv("Q2Q_VISION_PROFILE", "").strip() or None)
        if profile.role == "text" or profile.use_responses_api:
            return review("请检查 Q2Q_VISION_PROFILE 是否为支持图文输入的 Chat Completions 配置。")
        with client_factory(api_key=profile.api_key, base_url=profile.base_url, timeout=profile.timeout_sec,
                            max_retries=profile.max_retries) as client:
            vision = FigureAgent(client, profile, PROMPTS, usage=self.usage)
            evidence = vision._ask("read_figure_conditions", {**inputs, "missing": text.missing},
                                   FigureEvidence, images=urls)
        if evidence.issues or not evidence.conditions or any(map(is_placeholder, evidence.conditions)):
            return review("关联图片缺少清晰、完整或与题目一致的图形条件。")
        if any(re.search(r"目测|猜测|推测|疑似|可能是|可能为|不确定|无法辨认", item) for item in evidence.conditions):
            return review("图片中的标注无法可靠确认，不能将估计值作为已知条件。")
        if any(re.search(r"data\s*:|base64|://", item, re.I) for item in evidence.conditions):
            return review("图片核对结果含非题面内容，无法确认图形条件。")
        return FigureCheck(status="supplemented", conditions=evidence.conditions, issues=[])
