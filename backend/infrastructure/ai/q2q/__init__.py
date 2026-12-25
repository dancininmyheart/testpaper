"""Single-question generation adapted from ch-666-six/Q2Q_20261213 @ 1e7eddc.

Models, prompts, knowledge matching and verification follow upstream. The
platform owns credentials, OCR, execution directories and job publication.
"""
import hashlib
import json
import os
from collections.abc import Callable, Iterable
from pathlib import Path


_ROOT = Path(__file__).resolve().parents[4]
KNOWLEDGE = _ROOT / "Test_to_Test_Paper_Generation" / "exam_generator" / "knowledge.json"
PROMPTS = Path(__file__).parent / "prompts"


class VariantEngine:
    def __init__(self, config_path: Path | None = None):
        self.config_path = config_path or Path(os.getenv("LLM_CONFIG_PATH", "llm_config.json"))

    def snapshot(self) -> dict:
        profile = os.getenv("Q2Q_TEXT_PROFILE", "").strip() or "openai_text_deepseek_v4_pro"
        try:
            settings = json.loads(self.config_path.read_text(encoding="utf-8-sig"))
            text = settings.get("openai_profiles", {}).get(profile, {})
            mineru = settings.get("defaults", {}).get("mineru_profile")
            prompts = {name: hashlib.sha256((PROMPTS / f"{name}.md").read_bytes()).hexdigest()
                       for name in ("analyzer", "generator", "parser", "verifier", "figure")}
            return {
                "engine": "1e7eddc-1", "profile": profile, "model": text.get("model"),
                "mineru_profile": mineru, "prompts": prompts,
                "knowledge_sha256": hashlib.sha256(KNOWLEDGE.read_bytes()).hexdigest(),
            }
        except (OSError, ValueError, AttributeError):
            # Keep submission independent of provider availability.
            return {"configuration_error": True}

    def run(self, *, source: dict | None, image: Path | None, output: Path,
            config: dict, progress: Callable[[str, int], None],
            figure_urls: Iterable[str] | None = None) -> dict:
        # Defer loading the SDK and SymPy until a worker actually claims a job.
        from .pipeline import run_variant
        return run_variant(self, source, image, output, config, progress, figure_urls=figure_urls)
