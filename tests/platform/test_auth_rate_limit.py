from __future__ import annotations

import uuid
from pathlib import Path


def _build_app(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.setenv("APP_STORAGE_ROOT", str(tmp_path / "storage"))
    monkeypatch.setenv("WORKER_ENABLED", "false")
    monkeypatch.setenv("AUTH_MAX_FAILED_LOGINS", "2")
    monkeypatch.setenv("AUTH_LOGIN_WINDOW_SECONDS", "300")
    monkeypatch.setenv("AUTH_LOGIN_LOCK_SECONDS", "300")

    from backend.main import create_app

    return create_app(start_worker=False)


def test_login_is_rate_limited_after_repeated_failures(monkeypatch, tmp_path: Path):
    app = _build_app(monkeypatch, tmp_path)
    username = f"missing_{uuid.uuid4().hex}"
    try:
        client = app.test_client()

        first = client.post("/api/v1/auth/login", json={"username": username, "password": "wrong"})
        second = client.post("/api/v1/auth/login", json={"username": username, "password": "wrong"})
        blocked = client.post("/api/v1/auth/login", json={"username": username, "password": "wrong"})
    finally:
        app.config["ctx"].close()

    assert first.status_code == 401
    assert second.status_code == 401
    assert blocked.status_code == 429
    assert blocked.get_json()["error"]["code"] == "RATE_LIMITED"
