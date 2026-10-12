"""已审核证据读取的端口接口。

定义批量读取冻结审核证据的抽象接口，供群体画像和个人时序服务使用。
这是六边形架构中的端口（Port），具体实现在 infrastructure/repositories。
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class ApprovedEvidencePort(ABC):
    """已审核证据读取接口。

    职责：
    1. 批量读取项目或学生范围内的最新已审核证据
    2. 返回冻结的正文（evidence_json）和上下文（learning_context_json）
    3. 处理 owner 隔离、revision 选择、legacy_unfrozen 排除
    """

    @abstractmethod
    def get_project_approved_evidence(
        self,
        *,
        project_id: str,
        owner_user_id: int,
        subject_key: str | None = None
    ) -> dict[int, dict[str, Any]]:
        """批量读取项目下所有学生的最新已审核证据。

        Args:
            project_id: 试卷项目 ID
            owner_user_id: 证据所有者（教师）
            subject_key: 可选的学科筛选

        Returns:
            {student_pk: {
                "student_id": str,
                "student_pk": int,
                "revision_id": int,
                "project_id": str,
                "job_id": str,
                "evidence_json": dict,  # 冻结的评分正文
                "learning_context_json": dict | None,  # 冻结的上下文
                "context_hash": str | None,
                "reviewed_at": str,
                "reviewed_by": int,
                "observed_at": str,
                "time_source": str
            }}

        Notes:
            - 同 owner/学生/项目选最新 revision_id
            - 排除 legacy_unfrozen（无冻结正文）
            - SQL 查询次数不应随学生数线性增长（避免 N+1）
        """
        pass

    @abstractmethod
    def get_student_approved_timeline(
        self,
        *,
        student_pk: int,
        owner_user_id: int,
        subject_key: str | None = None,
        limit: int = 12,
        offset: int = 0
    ) -> dict[str, Any]:
        """读取学生的已审核证据时间线。

        Args:
            student_pk: 学生内部主键
            owner_user_id: 证据所有者（教师）
            subject_key: 可选的学科筛选
            limit: 每页数量（默认 12，上限 50）
            offset: 偏移量

        Returns:
            {
                "student_pk": int,
                "student_id": str,
                "total_count": int,
                "revisions": [
                    {
                        "revision_id": int,
                        "project_id": str,
                        "job_id": str,
                        "evidence_json": dict,
                        "learning_context_json": dict | None,
                        "context_hash": str | None,
                        "reviewed_at": str,
                        "observed_at": str,
                        "time_source": str
                    }
                ],
                "has_more": bool
            }
        """
        pass

    @abstractmethod
    def get_approved_revision_by_id(
        self,
        *,
        revision_id: int,
        owner_user_id: int,
        project_id: str | None = None
    ) -> dict[str, Any] | None:
        """根据 revision_id 读取单个已审核证据（用于证据下钻）。

        Args:
            revision_id: 审核修订 ID
            owner_user_id: 必须匹配证据的 owner
            project_id: 可选的项目校验

        Returns:
            证据详情，或 None（不存在 / 权限不足）

        Security:
            必须验证 revision 属于指定 owner 和 project，防止越权访问。
        """
        pass

    @abstractmethod
    def count_project_submission_coverage(
        self,
        *,
        project_id: str,
        owner_user_id: int
    ) -> dict[str, int]:
        """统计项目的提交与审核覆盖情况。

        Returns:
            {
                "submitted_student_count": int,  # 已关联提交的不同学生数
                "reviewed_student_count": int,   # 有冻结审核的不同学生数
                "legacy_unfrozen_count": int     # 旧版无冻结正文的数量
            }
        """
        pass
