from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Event, Lock
from types import SimpleNamespace

import pytest

from backend.api.deps import ApiError
from backend.api.routers import paper_projects
from backend.infrastructure.storage import LocalFileStorage
from test_generated_paper_pdf_refresh import FakePaperRepo


def _paper(tmp_path):
    directory = tmp_path / "generated_exams" / "project-1"
    directory.mkdir(parents=True)
    markdown = directory / "generated_exam.md"
    pdf = markdown.with_suffix(".pdf")
    markdown.write_text("# Exam\n\n![Diagram](diagram.png)", encoding="utf-8")
    pdf.write_bytes(b"%PDF-COMPLETE-OLD")
    extra = {"generated_paper_path": str(markdown), "generated_paper_pdf_path": str(pdf)}
    return markdown, pdf, extra


def test_concurrent_pdf_downloads_never_read_another_renderers_partial_output(tmp_path, monkeypatch):
    markdown, _, extra = _paper(tmp_path)
    both_rendering = Barrier(2)
    first_written, second_partial, first_response = Event(), Event(), Event()
    sequence_lock = Lock()
    outputs = []

    def render(content, output):
        assert "diagram.png" in content
        assert output.parent == markdown.parent
        with sequence_lock:
            outputs.append(output)
            index = len(outputs)
        both_rendering.wait(timeout=5)
        if index == 1:
            output.with_suffix(".html").write_text("<html>complete first</html>", encoding="utf-8")
            output.write_bytes(b"%PDF-COMPLETE-FIRST")
            first_written.set()
            assert second_partial.wait(5)
        else:
            assert first_written.wait(5)
            output.write_bytes(b"%PDF-PARTIAL")
            second_partial.set()
            assert first_response.wait(5)
            output.with_suffix(".html").write_text("<html>complete second</html>", encoding="utf-8")
            output.write_bytes(b"%PDF-COMPLETE-SECOND")

    repo = FakePaperRepo()
    repo.get_project_extra = lambda _: extra
    ctx = SimpleNamespace(paper_repo=repo, storage=LocalFileStorage(tmp_path))
    monkeypatch.setattr(paper_projects, "_get_ctx", lambda: ctx)
    monkeypatch.setattr(paper_projects, "_require_user", lambda *args: None)
    monkeypatch.setattr("backend.application.exam_generation_service._ensure_in_syspath", lambda: None)
    monkeypatch.setattr("exam_generator.pdf_export.render_markdown_to_pdf", render)

    def download():
        try:
            return paper_projects.get_generated_paper_pdf("project-1").get_data()
        finally:
            first_response.set()

    with ThreadPoolExecutor(max_workers=2) as executor:
        responses = list(executor.map(lambda _: download(), range(2)))
    assert set(responses) == {b"%PDF-COMPLETE-FIRST", b"%PDF-COMPLETE-SECOND"}
    assert len(set(outputs)) == 2
    assert sorted(path.name for path in markdown.parent.iterdir()) == [
        "generated_exam.html", "generated_exam.md", "generated_exam.pdf",
    ]


def test_failed_pdf_refresh_keeps_previous_complete_artifact_and_cleans_temporary_files(tmp_path, monkeypatch):
    markdown, pdf, extra = _paper(tmp_path)

    def fail(content, output):
        output.write_bytes(b"%PDF-PARTIAL")
        output.with_suffix(".html").write_text("<html>partial", encoding="utf-8")
        raise RuntimeError("renderer failed")

    monkeypatch.setattr("backend.application.exam_generation_service._ensure_in_syspath", lambda: None)
    monkeypatch.setattr("exam_generator.pdf_export.render_markdown_to_pdf", fail)
    with pytest.raises(ApiError):
        paper_projects._ensure_generated_pdf_current("project-1", FakePaperRepo(), extra, storage_root=tmp_path)
    assert pdf.read_bytes() == b"%PDF-COMPLETE-OLD"
    assert sorted(path.name for path in markdown.parent.iterdir()) == ["generated_exam.md", "generated_exam.pdf"]
