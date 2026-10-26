from __future__ import annotations

import io
from pathlib import Path

import pytest
from flask import Flask

from backend.api.deps import ApiError, _read_uploads
from backend.infrastructure.storage import LocalFileStorage


def test_storage_read_bytes_rejects_paths_outside_root(tmp_path: Path):
    storage = LocalFileStorage(tmp_path / "storage")
    secret = tmp_path / "secret.txt"
    secret.write_text("secret", encoding="utf-8")

    with pytest.raises(FileNotFoundError):
        storage.read_bytes(str(secret))


def test_storage_read_bytes_allows_saved_files(tmp_path: Path):
    storage = LocalFileStorage(tmp_path / "storage")
    saved = storage.save_job_file(
        job_id="job_1",
        category="paper_files",
        original_name="paper.png",
        content=b"paper",
        content_type="image/png",
        index=1,
    )

    assert storage.read_bytes(saved.local_path) == b"paper"


def test_read_uploads_rejects_files_over_size_limit(monkeypatch):
    monkeypatch.setenv("MAX_UPLOAD_FILE_BYTES", "4")
    app = Flask(__name__)

    with app.test_request_context(
        "/upload",
        method="POST",
        data={"paper_files": (io.BytesIO(b"12345"), "paper.png")},
        content_type="multipart/form-data",
    ):
        with pytest.raises(ApiError) as exc_info:
            _read_uploads("paper_files")

    assert exc_info.value.status_code == 413
