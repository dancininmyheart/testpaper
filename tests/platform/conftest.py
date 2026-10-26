from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture
def client():
    """创建 Flask 测试客户端。"""
    from backend.main import create_app

    # 创建临时目录
    tmp_dir = Path.cwd() / "outputs" / "test_runtime" / f"api_test_{uuid.uuid4().hex}"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    # 设置临时环境变量
    old_env = {
        k: os.environ.get(k)
        for k in ("APP_DB_PATH", "APP_STORAGE_ROOT", "WORKER_ENABLED", "DEMO_MOCK_MODE", "MASTERY_DB_PATH")
    }
    os.environ["APP_DB_PATH"] = str(tmp_dir / "app.db")
    os.environ["APP_STORAGE_ROOT"] = str(tmp_dir / "storage")
    os.environ["WORKER_ENABLED"] = "false"
    os.environ["DEMO_MOCK_MODE"] = "true"
    os.environ["MASTERY_DB_PATH"] = str(tmp_dir / "mastery.db")

    try:
        app = create_app(start_worker=False)
        app.config["TESTING"] = True

        with app.test_client() as client:
            with app.app_context():
                yield client
    finally:
        # 恢复环境变量
        for k, v in old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

        # 清理临时目录
        import shutil
        if tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)


@pytest.fixture
def mock_auth_user(client):
    """创建一个 mock 认证用户并返回 token。"""
    # 创建用户
    ctx = client.application.config["ctx"]
    ctx.auth_service.ensure_default_user(username="test@example.com", password="password123", role="teacher")

    # 登录获取 token
    token, user, expires_at = ctx.auth_service.login(username="test@example.com", password="password123")

    return {
        "user_id": user.id,
        "username": user.username,
        "token": token,
    }


@pytest.fixture
def app_context(client):
    """提供应用上下文（包含所有服务）。"""
    return client.application.config["ctx"]


@pytest.fixture
def auth_headers(client, app_context):
    """提供认证 header（默认用户 token）。"""
    # 创建默认用户并登录
    username = "test@example.com"
    password = "testpass123"

    app_context.auth_service.ensure_default_user(
        username=username,
        password=password,
        role="teacher"
    )
    token, _, _ = app_context.auth_service.login(
        username=username,
        password=password
    )
    return {"Authorization": f"Bearer {token}"}
