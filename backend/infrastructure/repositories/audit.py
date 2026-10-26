from __future__ import annotations

import json
from typing import Any

from ..db import Database
from .base import now_iso


class AuditRepository:
    def __init__(self, db: Database):
        self.db = db

    def log(
        self,
        *,
        actor_user_id: int | None,
        action: str,
        target_type: str | None,
        target_id: str | None,
        detail: dict[str, Any],
    ) -> None:
        self.db.execute(
            """
            INSERT INTO audit_logs(actor_user_id, action, target_type, target_id, detail_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                actor_user_id,
                action,
                target_type,
                target_id,
                json.dumps(detail, ensure_ascii=False),
                now_iso(),
            ),
        )
