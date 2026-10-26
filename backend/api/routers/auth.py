from __future__ import annotations

import os
import threading
import time

from flask import Blueprint, Response, request

from backend.api.deps import (
    ApiError,
    _get_ctx,
    _json_response,
    _parse_json_body,
    _require_user,
)

bp = Blueprint("auth", __name__)

_LOGIN_FAILURES: dict[str, tuple[int, float, float]] = {}
_LOGIN_FAILURES_LOCK = threading.Lock()


def _positive_int_env(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return max(1, int(raw))
    except ValueError:
        return default


def _login_limit_settings() -> tuple[int, int, int]:
    return (
        _positive_int_env("AUTH_MAX_FAILED_LOGINS", 5),
        _positive_int_env("AUTH_LOGIN_WINDOW_SECONDS", 300),
        _positive_int_env("AUTH_LOGIN_LOCK_SECONDS", 300),
    )


def _login_rate_limit_key(username: str) -> str:
    return f"{request.remote_addr or 'unknown'}:{username.lower()}"


def _raise_if_login_limited(key: str) -> None:
    _, window_seconds, _ = _login_limit_settings()
    now = time.monotonic()
    with _LOGIN_FAILURES_LOCK:
        record = _LOGIN_FAILURES.get(key)
        if record is None:
            return
        _count, first_seen, locked_until = record
        if locked_until <= now and now - first_seen > window_seconds:
            _LOGIN_FAILURES.pop(key, None)
            return
        if locked_until > now:
            raise ApiError(
                status_code=429,
                message="too many login attempts, try again later",
                code="RATE_LIMITED",
            )


def _record_login_failure(key: str) -> None:
    max_failures, window_seconds, lock_seconds = _login_limit_settings()
    now = time.monotonic()
    with _LOGIN_FAILURES_LOCK:
        count, first_seen, locked_until = _LOGIN_FAILURES.get(key, (0, now, 0.0))
        if locked_until <= now and now - first_seen > window_seconds:
            count = 0
            first_seen = now
            locked_until = 0.0
        count += 1
        if count >= max_failures:
            locked_until = now + lock_seconds
        _LOGIN_FAILURES[key] = (count, first_seen, locked_until)


def _clear_login_failures(key: str) -> None:
    with _LOGIN_FAILURES_LOCK:
        _LOGIN_FAILURES.pop(key, None)


@bp.post("/api/v1/auth/login")
def auth_login() -> Response:
    ctx = _get_ctx()
    body = _parse_json_body()
    username = str(body.get("username") or "").strip()
    password = str(body.get("password") or "")
    if not username or not password:
        raise ApiError(status_code=400, message="username and password are required")
    rate_limit_key = _login_rate_limit_key(username)
    _raise_if_login_limited(rate_limit_key)
    try:
        token, user, expires_at = ctx.auth_service.login(username=username, password=password)
    except ValueError as exc:
        _record_login_failure(rate_limit_key)
        raise ApiError(status_code=401, message=str(exc)) from exc
    _clear_login_failures(rate_limit_key)
    ctx.audit_service.log(
        actor_user_id=user.id,
        action="auth_login",
        target_type="session",
        target_id=token[:12],
        detail={"role": user.role},
    )
    return _json_response(
        {
            "token": token,
            "expires_at": expires_at,
            "user": {"id": user.id, "username": user.username, "role": user.role},
        }
    )


@bp.post("/api/v1/auth/logout")
def auth_logout() -> Response:
    ctx = _get_ctx()
    user, token = _require_user()
    ctx.auth_service.logout(token=token)
    ctx.audit_service.log(
        actor_user_id=user.id,
        action="auth_logout",
        target_type="session",
        target_id=token[:12],
        detail={},
    )
    return _json_response({"ok": True})


@bp.get("/api/v1/auth/me")
def auth_me() -> Response:
    user, _ = _require_user()
    return _json_response({"id": user.id, "username": user.username, "role": user.role})
