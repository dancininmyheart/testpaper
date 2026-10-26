import sys
from pathlib import Path
from types import SimpleNamespace

from backend.application.exam_generation_service import ExamGenerationService
from backend.infrastructure.storage import LocalFileStorage


def test_generation_adapter_uses_snapshot_and_attempt_directory(tmp_path, monkeypatch):
    service = ExamGenerationService(paper_repo=SimpleNamespace(), storage=LocalFileStorage(tmp_path / "storage"))
    config = {"api": {"active_provider": "fake", "fake_key": "not-a-live-key", "fake_base_url": ""},
              "paths": {"output_dir": str(tmp_path / "wrong")}, "models": {}, "batch_size": {"generation": 1}}
    monkeypatch.setattr(service, "build_generation_config", lambda _: config)
    import backend.application.exam_generation_service as module
    monkeypatch.setattr(module, "_ensure_in_syspath", lambda: None)
    captured = []
    class Pipeline:
        def __init__(self, *, config, **kwargs):
            self.config = config
        def run(self, *, questions, host_url):
            captured.append(questions)
            path = Path(self.config["paths"]["output_dir"]) / "generated_exam.md"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("# Generated", encoding="utf-8")
            return str(path)
    monkeypatch.setitem(sys.modules, "exam_generator.pipeline", SimpleNamespace(ExamGenerationPipeline=Pipeline))
    attempt = service.storage.root / "generated_exams" / "p1" / "job1" / "attempt_1"
    result = service.run_generation(project_id="p1", questions=[{"stem": "snapshot"}],
                                    output_dir=attempt, generation_options={"temperature": 0.3})
    assert Path(result).parent == attempt
    assert captured == [[{"stem": "snapshot"}]]
    assert config["temperature"] == 0.3


def test_generation_snapshot_does_not_persist_provider_credentials(tmp_path, monkeypatch):
    service = ExamGenerationService(paper_repo=SimpleNamespace(), storage=LocalFileStorage(tmp_path / "storage"))
    monkeypatch.setattr(service, "build_generation_config", lambda _: {
        "api": {"active_provider": "fake", "fake_key": "sensitive-key", "fake_base_url": "sensitive-url"},
        "models": {"generation": "model"}, "temperature": 0.4, "paths": {"output_dir": "private-path"},
    })
    options = service.snapshot_options()
    assert options["active_provider"] == "fake"
    assert options["models"] == {"generation": "model"}
    assert "sensitive" not in str(options)
    assert "private-path" not in str(options)
