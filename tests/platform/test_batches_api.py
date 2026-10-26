from __future__ import annotations

import io
import json
import shutil
import uuid
import zipfile
from contextlib import contextmanager
from pathlib import Path

import pytest

from backend.main import create_app


def _make_zip(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


@contextmanager
def _isolated_app():
    """用临时目录起一个完整 app（含 worker，但用 mock runner 不做真实分析）。"""
    root = Path.cwd() / "outputs" / "test_runtime"
    tmp_dir = root / f"batches_api_{uuid.uuid4().hex}"
    tmp_dir.mkdir(parents=True, exist_ok=False)
    import os

    old_env = {k: os.environ.get(k) for k in (
        "APP_DB_PATH", "APP_STORAGE_ROOT", "WORKER_ENABLED",
        "DEMO_MOCK_MODE", "MASTERY_DB_PATH",
    )}
    os.environ["APP_DB_PATH"] = str(tmp_dir / "app.db")
    os.environ["APP_STORAGE_ROOT"] = str(tmp_dir / "storage")
    os.environ["WORKER_ENABLED"] = "false"  # 关闭 worker，手动控制 job 消费
    os.environ["DEMO_MOCK_MODE"] = "true"
    os.environ["MASTERY_DB_PATH"] = str(tmp_dir / "mastery.db")
    try:
        app = create_app(start_worker=False)
        app.config["TESTING"] = True
        with app.app_context():
            yield app, tmp_dir
    finally:
        for k, v in old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _login(app, client, username: str, password: str) -> str:
    resp = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.get_data(as_text=True)
    body = resp.get_json()
    token = body.get("data", {}).get("token") if body.get("ok") else body.get("token")
    assert token, f"login failed: {body}"
    return token


def test_create_batch_requires_auth() -> None:
    with _isolated_app() as (app, _):
        client = app.test_client()
        resp = client.post("/api/v1/analysis/batches")
        assert resp.status_code == 401


def test_create_batch_missing_file() -> None:
    with _isolated_app() as (app, _):
        client = app.test_client()
        token = _login(app, client, "teacher", "teacher123")
        resp = client.post(
            "/api/v1/analysis/batches",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 400
        body = resp.get_json()
        assert body["ok"] is False
        assert "batch_file" in body["error"]["message"]


def test_create_batch_invalid_zip_returns_400() -> None:
    with _isolated_app() as (app, _):
        client = app.test_client()
        token = _login(app, client, "teacher", "teacher123")
        resp = client.post(
            "/api/v1/analysis/batches",
            data={"batch_file": (io.BytesIO(b"not a zip"), "bad.zip")},
            content_type="multipart/form-data",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 400
        assert "zip" in resp.get_json()["error"]["message"].lower()


def test_full_flow_create_get_retry_cancel() -> None:
    with _isolated_app() as (app, _):
        client = app.test_client()
        token = _login(app, client, "teacher", "teacher123")
        headers = {"Authorization": f"Bearer {token}"}

        # 1. 创建 batch
        zip_bytes = _make_zip({
            "_shared/paper.pdf": b"paper",
            "_shared/answer_key.pdf": b"key",
            "20240001/a.jpg": b"1",
            "20240002/a.jpg": b"2",
        })
        resp = client.post(
            "/api/v1/analysis/batches",
            data={"batch_file": (io.BytesIO(zip_bytes), "batch.zip")},
            content_type="multipart/form-data",
            headers=headers,
        )
        assert resp.status_code == 201, resp.get_data(as_text=True)
        body = resp.get_json()
        assert body["ok"] is True
        progress = body["data"]
        batch_id = progress["batch_id"]
        assert progress["total"] == 2
        assert progress["effective_mode"] == "paper_answer_with_key"
        assert progress["status"] == "queued"
        assert len(progress["students"]) == 2

        # 2. 查询进度（此时仍是 queued，因为 worker 关闭）
        resp = client.get(f"/api/v1/analysis/batches/{batch_id}", headers=headers)
        assert resp.status_code == 200
        progress2 = resp.get_json()["data"]
        assert progress2["total"] == 2
        assert progress2["queued"] == 2

        # 3. 取消未开始
        resp = client.post(f"/api/v1/analysis/batches/{batch_id}/cancel", headers=headers)
        assert resp.status_code == 200
        cancel_info = resp.get_json()["data"]
        assert cancel_info["canceled"] == 2

        # 4. 再查进度，全部 canceled
        resp = client.get(f"/api/v1/analysis/batches/{batch_id}", headers=headers)
        progress3 = resp.get_json()["data"]
        assert progress3["canceled"] == 2
        assert progress3["status"] == "canceled"
        assert progress3["progress"] == 1.0

        # 5. 重试失败项（canceled 也可重试）
        resp = client.post(f"/api/v1/analysis/batches/{batch_id}/retry-failed", headers=headers)
        assert resp.status_code == 200
        retry_info = resp.get_json()["data"]
        assert retry_info["retried"] == 2


def test_get_unknown_batch_returns_404() -> None:
    with _isolated_app() as (app, _):
        client = app.test_client()
        token = _login(app, client, "teacher", "teacher123")
        resp = client.get(
            "/api/v1/analysis/batches/bt_nonexistent",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 404


def test_list_batches() -> None:
    with _isolated_app() as (app, _):
        client = app.test_client()
        token = _login(app, client, "teacher", "teacher123")
        headers = {"Authorization": f"Bearer {token}"}
        zip_bytes = _make_zip({"S001/a.jpg": b"1"})
        client.post(
            "/api/v1/analysis/batches",
            data={"batch_file": (io.BytesIO(zip_bytes), "b.zip")},
            content_type="multipart/form-data",
            headers=headers,
        )
        resp = client.get("/api/v1/analysis/batches?limit=10", headers=headers)
        assert resp.status_code == 200
        data = resp.get_json()["data"]
        assert len(data["items"]) == 1
        assert data["items"][0]["total"] == 1
