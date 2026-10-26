from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from ..db import Database
from .base import SessionInfo, now_iso


class UserRepository:
    def __init__(self, db: Database):
        self.db = db

    def get_by_username(self, username: str) -> dict[str, Any] | None:
        row = self.db.query_one(
            "SELECT id, username, password_hash, role, created_at, updated_at FROM users WHERE username=?",
            (username,),
        )
        return dict(row) if row else None

    def get_by_id(self, user_id: int) -> dict[str, Any] | None:
        row = self.db.query_one(
            "SELECT id, username, password_hash, role, created_at, updated_at FROM users WHERE id=?",
            (user_id,),
        )
        return dict(row) if row else None

    def create_user(self, *, username: str, password_hash: str, role: str) -> int:
        ts = now_iso()
        cur = self.db.execute(
            "INSERT INTO users(username, password_hash, role, created_at, updated_at) VALUES(?, ?, ?, ?, ?)",
            (username, password_hash, role, ts, ts),
        )
        return int(cur.lastrowid)


class SessionRepository:
    def __init__(self, db: Database):
        self.db = db

    def create_session(self, *, token: str, user_id: int, ttl_hours: int) -> str:
        created = datetime.now(timezone.utc)
        expires = created + timedelta(hours=ttl_hours)
        self.db.execute(
            "INSERT INTO sessions(token, user_id, created_at, expires_at, revoked_at) VALUES(?, ?, ?, ?, NULL)",
            (token, user_id, created.isoformat(), expires.isoformat()),
        )
        return expires.isoformat()

    def get_active_session(self, token: str) -> SessionInfo | None:
        row = self.db.query_one(
            """
            SELECT s.token, s.user_id, s.expires_at, u.username, u.role
            FROM sessions s
            JOIN users u ON u.id=s.user_id
            WHERE s.token=? AND s.revoked_at IS NULL
            """,
            (token,),
        )
        if row is None:
            return None
        expires_at = datetime.fromisoformat(str(row["expires_at"]))
        if expires_at < datetime.now(timezone.utc):
            return None
        return SessionInfo(
            token=str(row["token"]),
            user_id=int(row["user_id"]),
            username=str(row["username"]),
            role=str(row["role"]),
            expires_at=str(row["expires_at"]),
        )

    def revoke(self, token: str) -> None:
        self.db.execute("UPDATE sessions SET revoked_at=? WHERE token=?", (now_iso(), token))
