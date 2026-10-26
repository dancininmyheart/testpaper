from __future__ import annotations

from pathlib import Path


def _build_app(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.setenv("APP_STORAGE_ROOT", str(tmp_path / "storage"))
    monkeypatch.setenv("WORKER_ENABLED", "false")

    from backend.main import create_app

    return create_app(start_worker=False)


def _login_headers(client, username: str, password: str) -> dict[str, str]:
    login = client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
    )
    assert login.status_code == 200, login.get_data(as_text=True)
    token = login.get_json()["data"]["token"]
    return {"Authorization": f"Bearer {token}"}


def _seed_project(ctx, *, project_id: str, created_by: int) -> int:
    ctx.paper_repo.create_project(
        project_id=project_id,
        title="Access control project",
        subject="math",
        grade="8",
        created_by=created_by,
    )
    saved = ctx.storage.save_job_file(
        job_id=project_id,
        category="paper_files",
        original_name="paper.png",
        content=b"paper-image",
        content_type="image/png",
        index=1,
    )
    ctx.paper_repo.add_project_file(
        project_id=project_id,
        category=saved.category,
        file_name=saved.file_name,
        local_path=saved.local_path,
        content_type=saved.content_type,
        size_bytes=saved.size_bytes,
    )
    files = ctx.paper_repo.list_project_files(project_id)
    assert files
    return int(files[0]["id"])


def test_teacher_cannot_access_or_delete_another_teachers_project(monkeypatch, tmp_path: Path):
    app = _build_app(monkeypatch, tmp_path)
    try:
        client = app.test_client()
        headers = _login_headers(client, "teacher", "teacher123")
        ctx = app.config["ctx"]
        project_id = "project_other_teacher"
        file_id = _seed_project(ctx, project_id=project_id, created_by=3)

        project_response = client.get(f"/api/v1/paper-projects/{project_id}", headers=headers)
        files_response = client.get(f"/api/v1/paper-projects/{project_id}/files", headers=headers)
        file_response = client.get(
            f"/api/v1/paper-projects/{project_id}/files/{file_id}/content",
            headers=headers,
        )
        delete_response = client.delete(f"/api/v1/paper-projects/{project_id}", headers=headers)
        project_after_delete = ctx.paper_repo.get_project(project_id)
    finally:
        app.config["ctx"].close()

    assert project_response.status_code == 403
    assert files_response.status_code == 403
    assert file_response.status_code == 403
    assert delete_response.status_code == 403
    assert project_after_delete is not None


def test_admin_can_access_any_paper_project(monkeypatch, tmp_path: Path):
    app = _build_app(monkeypatch, tmp_path)
    try:
        client = app.test_client()
        headers = _login_headers(client, "admin", "admin123")
        ctx = app.config["ctx"]
        project_id = "project_owned_by_teacher"
        _seed_project(ctx, project_id=project_id, created_by=2)

        response = client.get(f"/api/v1/paper-projects/{project_id}", headers=headers)
    finally:
        app.config["ctx"].close()

    assert response.status_code == 200
    assert response.get_json()["data"]["project_id"] == project_id
