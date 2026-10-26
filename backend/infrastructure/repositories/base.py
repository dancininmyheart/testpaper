from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _decode_json(value: str, default: Any) -> Any:
    try:
        return json.loads(value)
    except Exception:
        return default


@dataclass
class SessionInfo:
    token: str
    user_id: int
    username: str
    role: str
    expires_at: str
