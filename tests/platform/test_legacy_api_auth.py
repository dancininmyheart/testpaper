from __future__ import annotations

from pathlib import Path


def _build_app(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.setenv("APP_STORAGE_ROOT", str(tmp_path / "storage"))
    monkeypatch.setenv("WORKER_ENABLED", "false")

    from backend.main import create_app

    return create_app(start_worker=False)


def _login_headers(client) -> dict[str, str]:
    login = client.post(
        "/api/v1/auth/login",
        json={"username": "teacher", "password": "teacher123"},
    )
    assert login.status_code == 200, login.get_data(as_text=True)
    token = login.get_json()["data"]["token"]
    return {"Authorization": f"Bearer {token}"}


def test_legacy_demo_api_requires_auth(monkeypatch, tmp_path: Path):
    app = _build_app(monkeypatch, tmp_path)
    try:
        client = app.test_client()

        response = client.get("/api/demo/model-options")
    finally:
        app.config["ctx"].close()

    assert response.status_code == 401


def test_legacy_demo_api_allows_authenticated_teacher(monkeypatch, tmp_path: Path):
    app = _build_app(monkeypatch, tmp_path)
    try:
        client = app.test_client()
        headers = _login_headers(client)

        response = client.post("/api/demo/analysis/mock", headers=headers, json={"student_id": "S001"})
    finally:
        app.config["ctx"].close()

    assert response.status_code == 200
    assert response.get_json()["ok"] is True
