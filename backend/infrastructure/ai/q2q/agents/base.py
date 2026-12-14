import json
from pathlib import Path
from typing import TypeVar

from openai import OpenAI
from pydantic import BaseModel, ValidationError

from backend.infrastructure.ai.profiles import AIProfile

T = TypeVar("T", bound=BaseModel)


class BaseAgent:
    name: str

    def __init__(self, client: OpenAI, settings: AIProfile, prompt_dir: Path):
        self.client = client
        self.settings = settings
        self.system_prompt = (prompt_dir / f"{self.name}.md").read_text(encoding="utf-8-sig")

    def _call_llm(self, messages: list[dict]) -> str:
        # The SDK alone handles transport retries. A malformed response gets
        # one separate correction round below, never a new generation attempt.
        response = self.client.chat.completions.create(
            model=self.settings.model, messages=messages,
            max_tokens=self.settings.max_tokens, response_format={"type": "json_object"},
        )
        if response.choices:
            choice = response.choices[0]
            if choice.finish_reason == "stop" and (choice.message.content or "").strip():
                return choice.message.content
        raise ValueError("响应为空或未正常结束")

    def _ask(self, task: str, inputs: dict, model: type[T], *, images: list[str] | None = None) -> T:
        user = json.dumps({"task": task, "inputs": inputs}, ensure_ascii=False)
        schema = json.dumps(model.model_json_schema(), ensure_ascii=False)
        system = f"{self.system_prompt}\n\n当前任务的严格 JSON Schema：\n{schema}"
        for attempt in range(2):
            content = user
            if images:
                content = [{"type": "text", "text": user}]
                content.extend({"type": "image_url", "image_url": {"url": url}} for url in images)
            messages = [{"role": "system", "content": system}, {"role": "user", "content": content}]
            try:
                return model.model_validate_json(self._call_llm(messages))
            except ValidationError as exc:
                fields = [".".join(map(str, e["loc"])) or "JSON" for e in exc.errors()[:8]]
                problem = "字段或格式错误：" + "、".join(fields)
            except ValueError:
                problem = "响应为空或未正常结束"
            if attempt == 0:
                user += f"\n上次响应无效（{problem}）。请精简回答，按当前任务的 Schema 重新输出完整 JSON 对象。"
        raise RuntimeError("模型输出校验失败")
