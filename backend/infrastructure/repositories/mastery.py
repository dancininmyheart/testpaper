from __future__ import annotations

import json
from typing import Any

from ..db import Database
from .base import now_iso


class MasteryEventRepository:
    def __init__(self, db: Database):
        self.db = db

    def add_event(self, *, student_id: str, payload: dict[str, Any], created_by: int) -> None:
        self.db.execute(
            "INSERT INTO mastery_events(student_id, payload_json, created_by, created_at) VALUES(?, ?, ?, ?)",
            (student_id, json.dumps(payload, ensure_ascii=False), created_by, now_iso()),
        )
