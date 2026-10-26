from pathlib import Path

import pytest

from backend.api.deps import ApiError
from backend.api.routers.paper_projects import _ensure_generated_pdf_current
from backend.application.generated_paper_artifacts import resolve_generated_path


@pytest.mark.parametrize("path", ["outside.md", "generated_exams/other/generated.md", "generated_exams/p/../../secret.md"])
def test_generated_paths_cannot_escape_project(tmp_path, path):
    with pytest.raises(FileNotFoundError):
        resolve_generated_path(storage_root=tmp_path, project_id="p", path=str(tmp_path / path))


def test_pdf_from_previous_attempt_is_rejected(tmp_path):
    md = tmp_path / "generated_exams" / "p" / "job" / "2" / "generated_exam.md"
    md.parent.mkdir(parents=True)
    md.write_text("new", encoding="utf-8")
    with pytest.raises(ApiError) as error:
        _ensure_generated_pdf_current("p", None, {
            "generated_paper_path": str(md),
            "generated_paper_pdf_path": str(md.parent.parent / "1" / "generated_exam.pdf"),
        }, storage_root=tmp_path)
    assert error.value.status_code == 404
