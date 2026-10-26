"""批量试卷分析编排服务（SRP：编排，不碰 HTTP 也不碰 SQL 细节）。

职责：
- 解析上传的 zip 包（委托 zip_parser）。
- 复用 AnalysisService.create_job 为每个学生创建分析任务（DRY）。
- 在 batch 表登记聚合关系，提供整体进度查询/失败重试/取消。

它依赖 AnalysisService 和 BatchRepository 两个抽象，便于单元测试注入 fake。
"""

from __future__ import annotations

import io
import json
import zipfile
from dataclasses import dataclass
from typing import Any

from backend.application.analysis_service import AnalysisService, JobCreateInput
from backend.application.zip_parser import ParsedBatch, parse_batch_zip
from backend.infrastructure.repositories import BatchRepository
from backend.infrastructure.security import make_job_id

# batch 状态机：queued → running → (succeeded | partial | failed | canceled)
_BATCH_INFLIGHT = {"queued", "running"}
_BATCH_DONE = {"succeeded", "partial", "failed", "canceled"}
_JOB_INFLIGHT = {"queued", "running"}
_JOB_RETRIABLE = {"failed", "canceled"}


def _make_batch_id() -> str:
    return "bt_" + make_job_id()


def _to_float(value: Any) -> float | None:
    """宽容地把 score/max_score 转 float；失败返回 None（防御 result 结构差异）。"""
    if isinstance(value, bool):  # bool 是 int 子类，需排除
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip())
        except (ValueError, AttributeError):
            return None
    return None


def _safe_filename(name: str) -> str:
    """清理作为 zip 内文件名使用的字符串，移除路径分隔符等危险字符。"""
    cleaned = []
    for ch in name:
        if ch.isalnum() or ch in ("_", "-", "."):
            cleaned.append(ch)
        else:
            cleaned.append("_")
    return "".join(cleaned) or "unknown"


def _now_iso() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class BatchCreateResult:
    batch_id: str
    job_ids: list[str]
    total: int
    effective_mode: str


class BatchService:
    def __init__(self, *, analysis_service: AnalysisService, repo: BatchRepository):
        self.analysis_service = analysis_service
        self.repo = repo

    @staticmethod
    def _resolve_effective_mode(parsed: ParsedBatch, *, explicit: str | None) -> str:
        """显式入参 > manifest > 文件组合自动推断。"""
        if explicit:
            return AnalysisService._validate_input_mode(explicit)
        if parsed.effective_mode:
            return AnalysisService._validate_input_mode(parsed.effective_mode)
        has_paper = bool(parsed.shared_paper_files)
        has_key = bool(parsed.shared_answer_key_files)
        if has_paper and has_key:
            return "paper_answer_with_key"
        if has_paper:
            return "paper_answer_auto_key"
        # 没有 _shared 试卷时用同卷作答模式（答题卡里已含题目）
        return "paper_same_page"

    def create_batch(
        self,
        *,
        zip_bytes: bytes,
        created_by: int,
        input_mode: str | None = None,
        vision_profile: str | None = None,
        text_profile: str | None = None,
        template_job_id: str | None = None,
        student_id_map: dict[str, str] | None = None,
    ) -> BatchCreateResult:
        """Prepare all files before atomically publishing the complete batch."""
        parsed = parse_batch_zip(zip_bytes, student_id_map=student_id_map)
        effective_mode = self._resolve_effective_mode(parsed, explicit=input_mode)
        pre_split_questions: list[dict[str, Any]] = []
        template_key_groups: dict[str, list] = {}
        if template_job_id:
            pre_split_questions, template_key_groups = self._load_template(template_job_id)
        batch_id = _make_batch_id()
        prepared_jobs = []
        try:
            for student in parsed.students:
                same_page = effective_mode == "paper_same_page"
                per_job_groups = {
                    "paper_files": [] if same_page or effective_mode == "pre_split_questions" else
                        [f.as_tuple() for f in parsed.shared_paper_files],
                    "answer_sheet_files": [] if same_page else [f.as_tuple() for f in student.answer_sheets],
                    "combined_files": [f.as_tuple() for f in student.answer_sheets] if same_page else [],
                    "answer_key_files": [f.as_tuple() for f in parsed.shared_answer_key_files]
                        or template_key_groups.get("answer_key_files", []),
                }
                request_model = JobCreateInput(
                    student_id=student.student_id, input_mode=effective_mode,
                    vision_profile=vision_profile, text_profile=text_profile,
                    pre_split_questions=list(pre_split_questions), selected_answer_blocks=[],
                )
                prepared_jobs.append(self.analysis_service.prepare_job(
                    request=request_model, upload_groups=per_job_groups, created_by=created_by,
                ))
            with self.repo.db.transaction():
                self.repo.create_batch(
                    batch_id=batch_id, created_by=created_by, total=len(prepared_jobs),
                    input_mode=effective_mode, effective_mode=effective_mode,
                    template_job_id=template_job_id, vision_profile=vision_profile, text_profile=text_profile,
                )
                for index, prepared in enumerate(prepared_jobs):
                    self.analysis_service.publish_prepared_job(prepared)
                    self.repo.add_job(batch_id=batch_id, job_id=prepared.job_id,
                                      student_id=prepared.student_id, sort_order=index)
        except BaseException:
            for prepared in prepared_jobs:
                self.analysis_service.discard_prepared_job(prepared)
            raise
        return BatchCreateResult(batch_id=batch_id, job_ids=[p.job_id for p in prepared_jobs],
                                 total=len(prepared_jobs), effective_mode=effective_mode)

    def _load_template(self, template_job_id: str) -> tuple[list[dict[str, Any]], dict[str, list]]:
        """从已成功的模板 job 复用预切题与答案卡文件（与 intake submit-batch 对齐）。"""
        from backend.api.deps import _extract_pre_split_questions_from_report  # 延迟导入避免循环

        template_job = self.analysis_service.get_job(template_job_id)
        if str(template_job.get("status") or "") != "succeeded":
            raise ValueError("template_job_id must be succeeded")
        report = self.analysis_service.get_report(template_job_id)
        pre_split = _extract_pre_split_questions_from_report(report)

        template_files = self.analysis_service.repo.list_job_files(template_job_id)
        key_files: list[tuple[str, bytes, str | None]] = []
        for item in template_files:
            if str(item.get("category") or "") != "answer_key_files":
                continue
            local_path = str(item.get("local_path") or "")
            if not local_path:
                continue
            file_name = str(item.get("file_name") or "answer_key.bin")
            content_type = item.get("content_type")
            content = self.analysis_service.storage.read_bytes(local_path)
            key_files.append((file_name, content, content_type))
        return pre_split, {"answer_key_files": key_files} if key_files else {}

    def get_progress(self, batch_id: str) -> dict[str, Any]:
        """聚合查询：batch 元数据 + 各 job 实时状态 + 计数统计。"""
        batch = self.repo.get_batch(batch_id)
        if batch is None:
            raise KeyError("batch not found")
        jobs = self.repo.list_jobs(batch_id)

        counts = {"queued": 0, "running": 0, "succeeded": 0, "failed": 0, "canceled": 0}
        for j in jobs:
            status = str(j.get("status") or "")
            if status in counts:
                counts[status] += 1

        total = int(batch.get("total") or len(jobs))
        finished = counts["succeeded"] + counts["failed"] + counts["canceled"]
        # 整体状态实时计算（不依赖持久化的 status 字段，避免 worker 回写延迟）
        if finished < total:
            overall = "queued" if counts["queued"] == total else "running"
        elif counts["succeeded"] == total and total > 0:
            overall = "succeeded"
        elif counts["canceled"] == total and total > 0:
            overall = "canceled"
        elif counts["succeeded"] > 0:
            overall = "partial"
        elif counts["failed"] > 0:
            overall = "failed"
        elif counts["canceled"] > 0:
            overall = "canceled"
        else:
            overall = "running"
        progress = round(finished / total, 4) if total else 0.0

        return {
            "batch_id": batch_id,
            "status": overall,
            "total": total,
            "succeeded": counts["succeeded"],
            "failed": counts["failed"],
            "running": counts["running"],
            "queued": counts["queued"],
            "canceled": counts["canceled"],
            "progress": progress,
            "input_mode": batch.get("input_mode") or "",
            "effective_mode": batch.get("effective_mode") or "",
            "template_job_id": batch.get("template_job_id"),
            "created_at": batch.get("created_at"),
            "updated_at": batch.get("updated_at"),
            "students": [
                {
                    "student_id": j.get("student_id"),
                    "job_id": j.get("job_id"),
                    "status": j.get("status"),
                    "error_message": j.get("error_message"),
                    "has_result": j.get("has_result"),
                    "finished_at": j.get("finished_at"),
                }
                for j in jobs
            ],
        }

    def retry_failed(self, *, batch_id: str, actor_user_id: int) -> dict[str, Any]:
        """对 batch 内所有 failed/canceled 的 job 触发重试（复用 retry_job，DRY）。"""
        if self.repo.get_batch(batch_id) is None:
            raise KeyError("batch not found")
        jobs = self.repo.list_jobs(batch_id)
        retried: list[str] = []
        for j in jobs:
            if str(j.get("status") or "") in _JOB_RETRIABLE:
                job_id = str(j.get("job_id") or "")
                self.analysis_service.retry_job(job_id=job_id, actor_user_id=actor_user_id)
                retried.append(job_id)
        return {"retried": len(retried), "job_ids": retried}

    def cancel_pending(self, *, batch_id: str) -> dict[str, Any]:
        """取消 batch 内尚未开始（queued）的 job；running 的不强行打断。"""
        if self.repo.get_batch(batch_id) is None:
            raise KeyError("batch not found")
        jobs = self.repo.list_jobs(batch_id)
        canceled: list[str] = []
        for j in jobs:
            if str(j.get("status") or "") == "queued":
                job_id = str(j.get("job_id") or "")
                if self.analysis_service.repo.mark_job_canceled(job_id):
                    canceled.append(job_id)
        return {"canceled": len(canceled), "job_ids": canceled}

    # ---- 汇总下载 ----------------------------------------------------------
    # 复用 AnalysisService.build_report_json_download / build_report_pdf_download
    # 单学生导出逻辑（DRY），这里只做批量聚合，避免重复实现 report 组装。

    def list_succeeded_jobs(self, batch_id: str) -> list[dict[str, Any]]:
        """返回 batch 内所有 succeeded job（按 sort_order 顺序），用于汇总。"""
        if self.repo.get_batch(batch_id) is None:
            raise KeyError("batch not found")
        return [
            j for j in self.repo.list_jobs(batch_id)
            if str(j.get("status") or "") == "succeeded"
        ]

    def build_summary(self, batch_id: str) -> dict[str, Any]:
        """聚合生成 summary.json 内容（纯数据，不含文件名信息）。

        结构：
        - overall: total / succeeded / failed / average_score
        - per_student: [{student_id, job_id, total_score, max_score, question_count, ...}]
        - question_stats: [{question_id, max_score, avg_score, correct_rate}]

        防御性：result 结构可能不一致，统一容错，缺失字段跳过统计而不抛错。
        """
        batch = self.repo.get_batch(batch_id)
        if batch is None:
            raise KeyError("batch not found")
        jobs = self.repo.list_jobs(batch_id)
        results = self.analysis_service.repo.get_batch_results(batch_id)

        per_student: list[dict[str, Any]] = []
        # 按 question_id 聚合：{qid: {max, score_sum, scored_count, correct_count}}
        question_acc: dict[str, dict[str, float]] = {}
        scored_students = 0

        for j in jobs:
            student_id = str(j.get("student_id") or "")
            job_id = str(j.get("job_id") or "")
            status = str(j.get("status") or "")
            entry: dict[str, Any] = {
                "student_id": student_id,
                "job_id": job_id,
                "status": status,
                "total_score": None,
                "max_score": None,
                "question_count": 0,
                "error_message": j.get("error_message"),
            }
            if status != "succeeded":
                per_student.append(entry)
                continue

            result = results.get(job_id)
            if not isinstance(result, dict):
                per_student.append(entry)
                continue

            questions = result.get("questions")
            t_score = 0.0
            t_max = 0.0
            q_count = 0
            if isinstance(questions, list):
                for q in questions:
                    if not isinstance(q, dict):
                        continue
                    q_count += 1
                    qid = str(q.get("question_id") or q.get("qid") or f"q{q_count}")
                    score = _to_float(q.get("score"))
                    max_score = _to_float(q.get("max_score"))
                    if score is not None:
                        t_score += score
                    if max_score is not None:
                        t_max += max_score
                    acc = question_acc.setdefault(qid, {
                        "max_score": max_score if max_score is not None else 0.0,
                        "score_sum": 0.0,
                        "scored_count": 0,
                        "correct_count": 0,
                    })
                    if max_score is not None and acc.get("max_score") in (None, 0.0):
                        acc["max_score"] = max_score
                    if score is not None:
                        acc["score_sum"] += score
                        acc["scored_count"] += 1
                        if max_score is not None and score >= max_score:
                            acc["correct_count"] += 1

            entry["total_score"] = round(t_score, 2) if t_score else None
            entry["max_score"] = round(t_max, 2) if t_max else None
            entry["question_count"] = q_count
            per_student.append(entry)
            scored_students += 1

        # 汇总每题平均得分/正确率
        question_stats: list[dict[str, Any]] = []
        for qid, acc in question_acc.items():
            scored = int(acc.get("scored_count") or 0)
            stats_entry: dict[str, Any] = {
                "question_id": qid,
                "max_score": round(acc.get("max_score") or 0.0, 2),
                "scored_count": scored,
            }
            if scored > 0:
                stats_entry["avg_score"] = round(acc.get("score_sum", 0.0) / scored, 2)
                stats_entry["correct_rate"] = round(acc.get("correct_count", 0) / scored, 4)
            else:
                stats_entry["avg_score"] = None
                stats_entry["correct_rate"] = None
            question_stats.append(stats_entry)

        # 整体平均分
        valid_scores = [e["total_score"] for e in per_student if isinstance(e.get("total_score"), (int, float))]
        average_score = round(sum(valid_scores) / len(valid_scores), 2) if valid_scores else None

        succeeded_count = sum(1 for j in jobs if str(j.get("status") or "") == "succeeded")
        failed_count = sum(1 for j in jobs if str(j.get("status") or "") == "failed")
        return {
            "batch_id": batch_id,
            "meta": {
                "input_mode": batch.get("input_mode") or "",
                "effective_mode": batch.get("effective_mode") or "",
                "template_job_id": batch.get("template_job_id"),
                "generated_at": _now_iso(),
            },
            "overall": {
                "total": len(jobs),
                "succeeded": succeeded_count,
                "failed": failed_count,
                "scored_students": scored_students,
                "average_score": average_score,
            },
            "per_student": per_student,
            "question_stats": question_stats,
        }

    def build_summary_download(self, batch_id: str) -> tuple[str, bytes]:
        """返回 (filename, bytes)，文件内容为 summary.json。"""
        summary = self.build_summary(batch_id)
        body = json.dumps(summary, ensure_ascii=False, indent=2).encode("utf-8")
        return f"summary_{batch_id}.json", body

    def build_reports_zip(self, batch_id: str, *, include_pdf: bool = True) -> tuple[str, bytes]:
        """打包批次内所有 succeeded 学生的报告 + summary.json 为 zip。

        复用单学生导出逻辑（DRY）。每学生生成:
          reports/<student_id>.json  （analysis export）
          reports/<student_id>.pdf   （可选）
        顶层附 summary.json。

        遇到单学生导出失败时记录到 zip 内的 _errors.txt 而不打断整批打包。
        """
        if self.repo.get_batch(batch_id) is None:
            raise KeyError("batch not found")
        jobs = self.list_succeeded_jobs(batch_id)

        # 防重名：相同 student_id 后缀 _<job_id 前 6>
        used_names: set[str] = set()
        errors: list[str] = []

        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
            # 顶层 summary.json
            try:
                summary_name, summary_body = self.build_summary_download(batch_id)
                zf.writestr(summary_name, summary_body)
            except Exception as exc:  # noqa: BLE001 - 打包阶段任何错误都不应中断
                errors.append(f"summary.json: {exc}")

            for j in jobs:
                student_id = _safe_filename(str(j.get("student_id") or "unknown"))
                job_id = str(j.get("job_id") or "")
                base = student_id
                # 处理学号重复
                candidate = base
                if candidate in used_names:
                    candidate = f"{base}_{job_id[:6] or 'dup'}"
                used_names.add(candidate)

                # JSON 报告
                try:
                    _, json_body = self.analysis_service.build_report_json_download(job_id)
                    zf.writestr(f"reports/{candidate}.json", json_body)
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"{candidate}.json (job={job_id}): {exc}")

                # PDF 报告（可选）
                if include_pdf:
                    try:
                        _, pdf_body = self.analysis_service.build_report_pdf_download(job_id)
                        zf.writestr(f"reports/{candidate}.pdf", pdf_body)
                    except Exception as exc:  # noqa: BLE001
                        errors.append(f"{candidate}.pdf (job={job_id}): {exc}")

            if errors:
                zf.writestr("_errors.txt", "\n".join(errors).encode("utf-8"))

        return f"reports_{batch_id}.zip", buffer.getvalue()
