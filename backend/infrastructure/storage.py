from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable
from uuid import uuid4

from .security import safe_filename


@dataclass
class StoredFile:
    category: str
    file_name: str
    local_path: str
    content_type: str | None
    size_bytes: int


class LocalFileStorage:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def save_job_file(
        self,
        *,
        job_id: str,
        category: str,
        original_name: str,
        content: bytes,
        content_type: str | None,
        index: int,
    ) -> StoredFile:
        for component in (job_id, category):
            if not component or component in {".", ".."} or any(ch in component for ch in "/\\:"):
                raise ValueError("invalid storage path component")
        job_root = self.root / "jobs" / job_id / "inputs" / category
        self._resolve_under_root(str(job_root))
        job_root.mkdir(parents=True, exist_ok=True)
        file_name = safe_filename(original_name)
        final_name = f"{index:03d}_{uuid4().hex}_{file_name}"
        path = job_root / final_name
        with path.open("xb") as output:
            try:
                output.write(content)
            except BaseException:
                output.close()
                path.unlink(missing_ok=True)
                raise
        return StoredFile(
            category=category,
            file_name=file_name,
            local_path=str(path),
            content_type=content_type,
            size_bytes=len(content),
        )

    def _resolve_under_root(self, local_path: str) -> Path:
        candidate = Path(local_path)
        if not candidate.is_absolute():
            candidate = Path.cwd() / candidate
        resolved = candidate.resolve()
        try:
            resolved.relative_to(self.root)
        except ValueError as exc:
            raise FileNotFoundError("file not found") from exc
        return resolved

    def read_bytes(self, local_path: str) -> bytes:
        return self._resolve_under_root(local_path).read_bytes()

    def delete_files(self, local_paths: Iterable[str]) -> None:
        """Remove only the caller's explicitly recorded new files, never directories."""
        for local_path in local_paths:
            self._resolve_under_root(local_path).unlink(missing_ok=True)
