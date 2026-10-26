"""Repository layer — split by aggregate.

Import from the public surface here to keep existing call sites working:

    from backend.infrastructure.repositories import UserRepository, ...

Each submodule owns one or two closely-related repositories. ``base.py`` holds
the shared helpers (``now_iso``, ``_decode_json``) and the ``SessionInfo`` DTO.
"""

from .audit import AuditRepository
from .base import SessionInfo, now_iso
from .analysis import AnalysisRepository, BatchRepository, AnalysisReviewRepository
from .mastery import MasteryEventRepository
from .paper import PaperRepository
from .student import StudentRepository, StudentStateRepository
from .user import SessionRepository, UserRepository

__all__ = [
    "now_iso",
    "SessionInfo",
    "AuditRepository",
    "AnalysisRepository",
    "BatchRepository",
    "AnalysisReviewRepository",
    "MasteryEventRepository",
    "PaperRepository",
    "StudentRepository",
    "StudentStateRepository",
    "SessionRepository",
    "UserRepository",
]
