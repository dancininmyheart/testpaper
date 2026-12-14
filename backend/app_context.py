from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from backend.application.analysis_service import AnalysisService
from backend.application.audit_service import AuditService
from backend.application.auth_service import AuthService
from backend.application.batch_service import BatchService
from backend.application.job_worker import JobWorker
from backend.application.legacy_api import LegacyDemoApiService
from backend.application.mastery_service import MasteryService
from backend.application.paper_service import PaperService
from backend.application.project_state_service import ProjectStateService
from backend.application.project_command_service import ProjectCommandService
from backend.application.student_service import StudentService
from backend.application.student_state_service import StudentStateService, StudentTimelineService
from backend.application.workflows import AnalysisWorkflow
from backend.application.exam_generation_service import ExamGenerationService
from backend.application.paper_generation_service import PaperGenerationService
from backend.application.question_variant_service import QuestionVariantService
from backend.application.group_portrait_service import GroupPortraitService
from backend.infrastructure.ai.q2q import VariantEngine
from backend.infrastructure.repositories.variants import VariantRepository
from backend.infrastructure.repositories.generation import GenerationRepository
from backend.infrastructure.repositories.learning_portraits import LearningPortraitRepository
from backend.config import AppSettings
from backend.infrastructure.db import Database
from backend.infrastructure.repositories import (
    AnalysisRepository,
    AnalysisReviewRepository,
    AuditRepository,
    BatchRepository,
    MasteryEventRepository,
    PaperRepository,
    SessionRepository,
    StudentStateRepository,
    StudentRepository,
    UserRepository,
)
from backend.infrastructure.storage import LocalFileStorage
from demo.service import DemoService


@dataclass
class AppContext:
    settings: AppSettings
    db: Database
    auth_service: AuthService
    audit_service: AuditService
    analysis_service: AnalysisService
    mastery_service: MasteryService
    legacy_service: LegacyDemoApiService
    worker: JobWorker
    demo_service: Any
    paper_service: PaperService | None = None
    paper_repo: PaperRepository | None = None
    student_service: StudentService | None = None
    student_state_service: StudentStateService | None = None
    student_timeline_service: StudentTimelineService | None = None
    student_repo: StudentRepository | None = None
    storage: LocalFileStorage | None = None
    state_service: ProjectStateService | None = None
    exam_generation_service: ExamGenerationService | None = None
    batch_repo: BatchRepository | None = None
    batch_service: BatchService | None = None
    project_command_service: ProjectCommandService | None = None
    paper_generation_service: PaperGenerationService | None = None
    group_portrait_service: GroupPortraitService | None = None
    evidence_port: LearningPortraitRepository | None = None
    question_variant_service: QuestionVariantService | None = None

    # ------------------------------------------------------------------
    # Assembly is split into three phases so each method stays small and
    # the dependency flow is explicit:
    #   1. _build_infrastructure  — Database + Repositories + Storage
    #   2. _build_services        — Auth / Audit / State / Paper / Student
    #   3. _build_app_services    — Analysis / Batch / Mastery / Worker
    #                               (depend on 1 + 2)
    # ------------------------------------------------------------------

    @classmethod
    def _build_infrastructure(cls, settings: AppSettings) -> dict[str, Any]:
        db = Database(settings.app_db_path)
        storage = LocalFileStorage(settings.storage_root)
        demo_service = DemoService(
            settings.llm_config_path,
            None,
            settings.keyword_path,
            mock_mode=settings.demo_mock_mode,
        )
        from mastery_engine import MASTERY_MIGRATIONS

        mastery_db = Database(
            settings.mastery_db_path, migrations=MASTERY_MIGRATIONS
        )
        return {
            "db": db,
            "storage": storage,
            "demo_service": demo_service,
            "mastery_db": mastery_db,
            "users": UserRepository(db),
            "sessions": SessionRepository(db),
            "analysis_repo": AnalysisRepository(db),
            "audit_repo": AuditRepository(db),
            "mastery_event_repo": MasteryEventRepository(db),
            "student_repo": StudentRepository(db),
            "analysis_review_repo": AnalysisReviewRepository(db),
            "student_state_repo": StudentStateRepository(db),
            "paper_repo": PaperRepository(db),
            "batch_repo": BatchRepository(db),
            "generation_repo": GenerationRepository(db),
            "variant_repo": VariantRepository(db),
            "portrait_repo": LearningPortraitRepository(db),
        }

    @classmethod
    def _build_services(
        cls,
        settings: AppSettings,
        infra: dict[str, Any],
    ) -> dict[str, Any]:
        db: Database = infra["db"]
        audit_service = AuditService(infra["audit_repo"])
        auth_service = AuthService(
            users=infra["users"],
            sessions=infra["sessions"],
            session_ttl_hours=settings.session_ttl_hours,
        )
        auth_service.ensure_default_user(
            username=settings.default_admin_username,
            password=settings.default_admin_password,
            role="admin",
        )
        auth_service.ensure_default_user(
            username=settings.default_teacher_username,
            password=settings.default_teacher_password,
            role="teacher",
        )
        state_service = ProjectStateService(
            paper_repo=infra["paper_repo"],
            audit_service=audit_service,
        )
        paper_service = PaperService(
            paper_repo=infra["paper_repo"],
            storage=infra["storage"],
            audit=audit_service,
            state_service=state_service,
            require_reference_manifest=settings.require_reference_manifest,
        )
        student_service = StudentService(
            repo=infra["student_repo"], paper_repo=infra["paper_repo"]
        )
        student_state_service = StudentStateService(
            student_repo=infra["student_repo"],
            review_repo=infra["analysis_review_repo"],
            state_repo=infra["student_state_repo"],
            keyword_path=settings.keyword_path,
            model_version=settings.student_state_model,
            v3_owner_ids=settings.student_state_v3_owner_ids,
        )
        student_timeline_service = StudentTimelineService(
            student_repo=infra["student_repo"],
            review_repo=infra["analysis_review_repo"],
            state_service=student_state_service,
        )
        return {
            "audit_service": audit_service,
            "auth_service": auth_service,
            "state_service": state_service,
            "paper_service": paper_service,
            "student_service": student_service,
            "student_state_service": student_state_service,
            "student_timeline_service": student_timeline_service,
        }

    @classmethod
    def _build_app_services(
        cls,
        settings: AppSettings,
        infra: dict[str, Any],
        services: dict[str, Any],
    ) -> dict[str, Any]:
        # The runner seam: AnalysisWorkflow (v2) implements AnalysisRunner and
        # wraps DemoService via LegacyAnalysisAdapter. Keeping the legacy
        # runner configurable means we can swap in a non-DemoService v2
        # implementation here without touching AnalysisService.
        analysis_workflow = AnalysisWorkflow(legacy_runner=infra["demo_service"])
        analysis_service = AnalysisService(
            repo=infra["analysis_repo"],
            paper_repo=infra["paper_repo"],
            paper_service=services["paper_service"],
            storage=infra["storage"],
            audit=services["audit_service"],
            runner=analysis_workflow,
            state_service=services["state_service"],
        )
        batch_service = BatchService(
            analysis_service=analysis_service, repo=infra["batch_repo"]
        )
        project_command_service = ProjectCommandService(
            paper_service=services["paper_service"], analysis_service=analysis_service,
            student_service=services["student_service"],
        )
        mastery_service = MasteryService(
            mastery_db=infra["mastery_db"],
            event_repo=infra["mastery_event_repo"],
            audit=services["audit_service"],
            student_repo=infra["student_repo"],
            paper_repo=infra["paper_repo"],
            event_ledger_enabled=settings.mastery_event_ledger_enabled,
        )
        legacy_service = LegacyDemoApiService(demo_service=infra["demo_service"])
        exam_generation_service = ExamGenerationService(
            paper_repo=infra["paper_repo"],
            storage=infra["storage"],
        )
        paper_generation_service = PaperGenerationService(
            repo=infra["generation_repo"], paper_repo=infra["paper_repo"],
            state_service=services["state_service"], exam_generation_service=exam_generation_service,
            audit=services["audit_service"],
        )
        question_variant_service = QuestionVariantService(
            repo=infra["variant_repo"], storage=infra["storage"], audit=services["audit_service"],
            engine=VariantEngine(config_path=settings.llm_config_path),
        )
        worker = JobWorker(
            analysis_service=analysis_service, generation_service=paper_generation_service,
            variant_service=question_variant_service,
            poll_sec=settings.worker_poll_sec, concurrency=settings.worker_concurrency,
        )
        group_portrait_service = GroupPortraitService(
            evidence_port=infra["portrait_repo"],
        )
        return {
            "analysis_workflow": analysis_workflow,
            "analysis_service": analysis_service,
            "batch_service": batch_service,
            "project_command_service": project_command_service,
            "mastery_service": mastery_service,
            "legacy_service": legacy_service,
            "worker": worker,
            "exam_generation_service": exam_generation_service,
            "paper_generation_service": paper_generation_service,
            "question_variant_service": question_variant_service,
            "group_portrait_service": group_portrait_service,
        }

    @classmethod
    def build(cls, settings: AppSettings) -> "AppContext":
        infra = cls._build_infrastructure(settings)
        services = cls._build_services(settings, infra)
        app = cls._build_app_services(settings, infra, services)
        return cls(
            settings=settings,
            db=infra["db"],
            auth_service=services["auth_service"],
            audit_service=services["audit_service"],
            analysis_service=app["analysis_service"],
            mastery_service=app["mastery_service"],
            legacy_service=app["legacy_service"],
            worker=app["worker"],
            demo_service=infra["demo_service"],
            paper_service=services["paper_service"],
            paper_repo=infra["paper_repo"],
            student_service=services["student_service"],
            student_state_service=services["student_state_service"],
            student_timeline_service=services["student_timeline_service"],
            student_repo=infra["student_repo"],
            storage=infra["storage"],
            state_service=services["state_service"],
            exam_generation_service=app["exam_generation_service"],
            batch_repo=infra["batch_repo"],
            batch_service=app["batch_service"],
            project_command_service=app["project_command_service"],
            paper_generation_service=app["paper_generation_service"],
            question_variant_service=app["question_variant_service"],
            group_portrait_service=app["group_portrait_service"],
            evidence_port=infra["portrait_repo"],
        )

    def close(self) -> bool:
        if not self.worker.stop():
            return False
        self.db.close()
        self.mastery_service.close()
        return True
