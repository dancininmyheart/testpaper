from __future__ import annotations

from pathlib import Path

import pytest


def _build_app(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.setenv("APP_STORAGE_ROOT", str(tmp_path / "storage"))
    monkeypatch.setenv("WORKER_ENABLED", "false")
    monkeypatch.delenv("CORS_ALLOW_ORIGINS", raising=False)

    from backend.main import create_app

    return create_app(start_worker=False)


def test_default_cors_does_not_reflect_untrusted_origins(monkeypatch, tmp_path: Path):
    app = _build_app(monkeypatch, tmp_path)
    try:
        response = app.test_client().get("/health", headers={"Origin": "https://evil.example"})
    finally:
        app.config["ctx"].close()

    assert response.status_code == 200
    assert "Access-Control-Allow-Origin" not in response.headers
    assert "Access-Control-Allow-Credentials" not in response.headers


def test_default_cors_allows_vite_dev_origin(monkeypatch, tmp_path: Path):
    app = _build_app(monkeypatch, tmp_path)
    try:
        response = app.test_client().get("/health", headers={"Origin": "http://localhost:5173"})
    finally:
        app.config["ctx"].close()

    assert response.status_code == 200
    assert response.headers.get("Access-Control-Allow-Origin") == "http://localhost:5173"
    assert response.headers.get("Access-Control-Allow-Credentials") == "true"


def test_wildcard_cors_config_fails_closed(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.setenv("APP_STORAGE_ROOT", str(tmp_path / "storage"))
    monkeypatch.setenv("WORKER_ENABLED", "false")
    monkeypatch.setenv("CORS_ALLOW_ORIGINS", "*")

    from backend.main import create_app

    with pytest.raises(ValueError, match="CORS_ALLOW_ORIGINS"):
        create_app(start_worker=False)
