from __future__ import annotations

import logging
from typing import Any

from backend.application.audit_service import AuditService
from backend.infrastructure.repositories import MasteryEventRepository, PaperRepository, StudentRepository
from mastery_api import MasteryApiService
from backend.domain.mastery_events import MODEL_VERSION, config_hash
from mastery_engine import (
    EngineConfig, MasteryStore, engine_config_payload, ingest_event_records, ingest_records,
    normalize_event_record, normalize_record, positive_id, register_engine_config,
)

logger = logging.getLogger(__name__)


class MasteryService:
    """Orchestrates mastery ingestion and queries.

    The independent mastery file uses the shared Database abstraction. Its
    transaction is separate from the main application's audit mirror.
    """

    def __init__(
        self,
        *,
        mastery_db: Any,
        event_repo: MasteryEventRepository,
        audit: AuditService,
        student_repo: StudentRepository,
        paper_repo: PaperRepository,
        event_ledger_enabled: bool = False,
        default_config: EngineConfig | None = None,
    ) -> None:
        self._db = mastery_db
        self.event_repo = event_repo
        self.audit = audit
        self.student_repo = student_repo
        self.paper_repo = paper_repo
        self.event_ledger_enabled = event_ledger_enabled
        self.default_config = default_config or EngineConfig()
        if event_ledger_enabled:
            register_engine_config(self._db, self.default_config)

    def get_engine_info(self) -> dict[str, Any]:
        return {"event_ledger_enabled": self.event_ledger_enabled,
                "model_version": MODEL_VERSION if self.event_ledger_enabled else "mastery_scoped_v1",
                "config_hash": config_hash(engine_config_payload(self.default_config))}

    def close(self) -> None:
        self._db.close()

    @staticmethod
    def _owner(*, actor_user_id: int, actor_role: str, owner_user_id: Any = None) -> int:
        if actor_role not in {"teacher", "admin"}:
            raise PermissionError("forbidden")
        if actor_role == "admin":
            if owner_user_id is None:
                raise ValueError("admin must specify owner_user_id")
            return positive_id(owner_user_id, "owner_user_id")
        if owner_user_id is not None and positive_id(owner_user_id, "owner_user_id") != actor_user_id:
            raise PermissionError("forbidden")
        return positive_id(actor_user_id, "actor_user_id")

    def _student(self, student_id: str, owner_user_id: int) -> dict[str, Any]:
        student = self.student_repo.get_student(student_id=student_id, created_by=owner_user_id)
        if student is None:
            raise LookupError("student not found")
        return student

    def _project(self, project_id: Any, owner_user_id: int) -> None:
        if project_id is None:
            return
        if not isinstance(project_id, str) or not project_id.strip():
            raise ValueError("project_id must be a non-empty string")
        project = self.paper_repo.get_project(project_id)
        if project is None:
            raise LookupError("project not found")
        if int(project["created_by"]) != owner_user_id:
            raise PermissionError("forbidden")

    def ingest(self, *, payload: dict[str, Any], actor_user_id: int, actor_role: str) -> dict[str, Any]:
        records = payload.get("records")
        if not isinstance(records, list) or not records:
            raise ValueError("records is required and must be non-empty list")
        owner = self._owner(actor_user_id=actor_user_id, actor_role=actor_role,
                            owner_user_id=payload.get("owner_user_id"))
        self._project(payload.get("project_id"), owner)
        resolved = []
        for item in records:
            if not isinstance(item, dict) or not isinstance(item.get("student_id"), str):
                raise ValueError("each record requires student_id")
            if "_origin" in item:
                raise ValueError("migration origin is reserved for trusted maintenance tools")
            student = self._student(item["student_id"].strip(), owner)
            for key, expected in (("owner_user_id", owner), ("student_pk", student["id"])):
                if key in item and positive_id(item[key], key) != expected:
                    raise PermissionError("forbidden")
            self._project(item.get("project_id"), owner)
            self._project(item.get("paper_project_id"), owner)
            trusted = dict(item, student_id=student["student_id"], student_pk=student["id"], owner_user_id=owner)
            if self.event_ledger_enabled:
                normalize_event_record(trusted, owner_user_id=owner)
            else:
                normalize_record(trusted)
            resolved.append(trusted)
        store = MasteryStore(self._db, owner_user_id=owner)
        result = (ingest_event_records(store, resolved, self.default_config, actor_user_id=actor_user_id)
                  if self.event_ledger_enabled else ingest_records(store, resolved, self.default_config))
        if self.event_ledger_enabled and result["revisions_inserted"] == 0:
            # Event retry is safe even when the earlier app.db mirror failed.
            # No durable delivery state exists, so do not claim it was mirrored.
            return dict(result, audit_recorded=None, audit_status="duplicate_not_mirrored")
        # The mastery commit cannot be rolled back by a failure in app.db.
        # Report that distinction; durable reconciliation is a separate task.
        try:
            self.event_repo.add_event(student_id=resolved[0]["student_id"],
                                      payload={"owner_user_id": owner, "records": resolved,
                                               "receipts": result.get("receipts", [])}, created_by=actor_user_id)
            self.audit.log(
                actor_user_id=actor_user_id, action="mastery_events_ingested", target_type="mastery",
                target_id=resolved[0]["student_id"],
                detail={"owner_user_id": owner, "records_in": len(records),
                        "updates_applied": result.get("updates_applied"), "revisions_inserted": result.get("revisions_inserted"),
                        "data_version": result.get("data_version")},
            )
        except Exception:
            logger.exception("Mastery committed but app audit failed; actor=%s owner=%s", actor_user_id, owner)
            result["audit_recorded"] = False
            result["audit_status"] = "mastery_committed_mirror_failed"
        else:
            result["audit_recorded"] = True
            result["audit_status"] = "recorded"
        return result

    def _api(self, owner: int) -> MasteryApiService:
        return MasteryApiService(self._db, owner_user_id=owner, event_ledger_enabled=self.event_ledger_enabled,
                                 default_config=self.default_config)

    def get_student_mastery(self, student_id: str, recent_limit: int = 20, *, as_of: str | None = None,
                            data_version: Any = None, config_hash: str | None = None, **scope: Any) -> dict[str, Any]:
        owner = self._owner(**scope)
        student = self._student(student_id, owner)
        return self._api(owner).get_student_mastery(student_id=student_id, recent_limit=recent_limit, student_pk=student["id"],
                                                   as_of=as_of, data_version=data_version, config_hash=config_hash)

    def get_student_report(self, student_id: str, range_expr: str = "30d", *, as_of: str | None = None,
                           data_version: Any = None, config_hash: str | None = None, **scope: Any) -> dict[str, Any]:
        owner = self._owner(**scope)
        student = self._student(student_id, owner)
        return self._api(owner).get_student_report(student_id=student_id, range_expr=range_expr, student_pk=student["id"],
                                                  as_of=as_of, data_version=data_version, config_hash=config_hash)

    def get_exam_analysis(self, paper_id: str, *, project_id: str | None = None, as_of: str | None = None,
                          data_version: Any = None, config_hash: str | None = None, **scope: Any) -> dict[str, Any]:
        owner = self._owner(**scope)
        self._project(project_id, owner)
        return self._api(owner).get_exam_analysis(paper_id=paper_id, as_of=as_of, data_version=data_version, config_hash=config_hash)

    def get_group_exam_summary(self, paper_id: str, **scope: Any) -> dict[str, Any]:
        analysis = self.get_exam_analysis(paper_id, **scope)
        problems = analysis.get("problems")
        if not isinstance(problems, list):
            return {"paper_id": paper_id, "problem_count": 0, "skill_count": 0, "skills": []}
        by_skill: dict[str, dict[str, Any]] = {}
        for problem in problems:
            if not isinstance(problem, dict):
                continue
            skills = problem.get("skills")
            if not isinstance(skills, list):
                continue
            for item in skills:
                if not isinstance(item, dict):
                    continue
                skill_id = item.get("skill_id")
                if not isinstance(skill_id, str) or not skill_id.strip():
                    continue
                count = int(item.get("count") or 0)
                score_ratio = float(item.get("score_ratio") or 0.0)
                error_type = item.get("error_type")
                node = by_skill.setdefault(
                    skill_id,
                    {
                        "skill_id": skill_id,
                        "total_count": 0,
                        "weighted_sum": 0.0,
                        "error_types": {},
                    },
                )
                node["total_count"] += count
                node["weighted_sum"] += score_ratio * count
                if isinstance(error_type, str) and error_type.strip():
                    error_map = node["error_types"]
                    error_map[error_type] = int(error_map.get(error_type, 0)) + count
        skills_summary: list[dict[str, Any]] = []
        for node in by_skill.values():
            total_count = int(node["total_count"])
            if total_count <= 0:
                continue
            avg_ratio = float(node["weighted_sum"]) / float(total_count)
            error_types = node["error_types"]
            top_error = ""
            if error_types:
                top_error = sorted(error_types.items(), key=lambda x: x[1], reverse=True)[0][0]
            skills_summary.append(
                {
                    "skill_id": node["skill_id"],
                    "total_count": total_count,
                    "avg_score_ratio": round(avg_ratio, 4),
                    "top_error_type": top_error,
                    "risk_level": "high" if avg_ratio < 0.4 else ("medium" if avg_ratio < 0.7 else "low"),
                }
            )
        skills_summary.sort(key=lambda x: (x["avg_score_ratio"], -x["total_count"], x["skill_id"]))
        return {
            "paper_id": paper_id,
            **{key: analysis[key] for key in ("as_of", "data_version", "model_version", "config_hash", "attempt_count", "legacy_skill_row_count") if key in analysis},
            "problem_count": len([p for p in problems if isinstance(p, dict)]),
            "skill_count": len(skills_summary),
            "skills": skills_summary,
        }
