from pathlib import Path


def resolve_generated_path(*, storage_root: Path, project_id: str, path: str) -> Path:
    """Resolve a published artifact within this project's generation directory."""
    if not project_id or project_id in {".", ".."} or any(ch in project_id for ch in "/\\:"):
        raise FileNotFoundError("generated paper not found")
    root = (storage_root / "generated_exams" / project_id).resolve()
    candidate = Path(path).resolve()
    try:
        root.relative_to(storage_root.resolve())
        candidate.relative_to(root)
    except ValueError as exc:
        raise FileNotFoundError("generated paper not found") from exc
    return candidate
