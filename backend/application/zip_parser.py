"""批量试卷压缩包解析器。

将一个 zip 包解析为按学号组织的文件分组，供 BatchService 批量创建分析任务复用。

设计原则：
- 纯函数式，只依赖标准库，便于单元测试（SRP：解析职责单一）。
- 输出结构直接对齐 AnalysisService.create_job 的 upload_groups 入参，
  避免在调用方再做一次转换（DRY）。

约定的目录结构（KISS：只支持一种清晰格式）::

    batch.zip
    ├── _shared/                 # 全班共享文件（可选）
    │   ├── paper.pdf            # 试卷
    │   └── answer_key.pdf       # 标准答案
    ├── 20240001/                # 学号命名的文件夹（必需）
    │   ├── answer_1.jpg
    │   └── answer_2.jpg
    └── manifest.json            # 可选：显式覆盖映射/场景配置

解析规则：
- ``_shared/`` 下的文件按文件名含 ``paper``/``key``/``answer`` 关键字
  归入 ``paper_files``/``answer_key_files``。
- 学号文件夹名作为 ``student_id``；文件夹内文件归入该生的 ``answer_sheet_files``。
- 重复学号、缺少答题卡、文件过多等会以错误形式抛出，调用方决定如何呈现。
"""

from __future__ import annotations

import io
import json
import zipfile
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any

# 与 intake/_read_uploads 保持一致的扩展名白名单
SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".pdf"}

# 默认防爆阈值：避免 zip bomb 导致内存/磁盘耗尽
DEFAULT_MAX_TOTAL_BYTES = 500 * 1024 * 1024  # 500 MB
DEFAULT_MAX_FILE_COUNT = 500
DEFAULT_MAX_FILES_PER_STUDENT = 50

SHARED_DIR = "_shared"
MANIFEST_NAME = "manifest.json"

# _shared 下文件名关键字 → 归类（顺序敏感：先判 paper 再判 key）
_SHARED_PAPER_HINTS = ("paper", "exam", "test", "试卷")
_SHARED_KEY_HINTS = ("key", "answer_key", "standard", "标准答案", "答案")


class BatchParseError(ValueError):
    """zip 解析失败。message 会直接透传给 API 的 400 响应。"""


@dataclass
class FileEntry:
    """解析后的单个文件。content 为原始字节，格式对齐 create_job 的 (name, bytes, mime)。"""
    name: str
    content: bytes
    content_type: str | None = None

    def as_tuple(self) -> tuple[str, bytes, str | None]:
        return (self.name, self.content, self.content_type)


@dataclass
class StudentGroup:
    """单个学生的文件分组。"""
    student_id: str
    answer_sheets: list[FileEntry] = field(default_factory=list)


@dataclass
class ParsedBatch:
    """zip 解析结果。shared_* 字段会下发给每个学生的 job。"""
    students: list[StudentGroup] = field(default_factory=list)
    shared_paper_files: list[FileEntry] = field(default_factory=list)
    shared_answer_key_files: list[FileEntry] = field(default_factory=list)
    effective_mode: str | None = None
    student_id_override: dict[str, str] | None = None

    def has_shared(self) -> bool:
        return bool(self.shared_paper_files or self.shared_answer_key_files)


def _guess_content_type(name: str) -> str | None:
    """与 analysis_service._mime_guess 保持一致的精简版。"""
    suffix = PurePosixPath(name).suffix.lower()
    mapping = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
        ".bmp": "image/bmp",
        ".tif": "image/tiff",
        ".tiff": "image/tiff",
        ".pdf": "application/pdf",
    }
    return mapping.get(suffix)


def _classify_shared_file(name: str) -> str:
    """根据文件名判定 _shared 下文件归属：paper_files / answer_key_files。

    若名字同时含 paper 与 answer（如 paper_answer.pdf）按 paper 优先，
    因为试卷优先级高于答案卡。
    """
    lowered = name.lower()
    if any(hint in lowered for hint in _SHARED_PAPER_HINTS):
        return "paper_files"
    if any(hint in lowered for hint in _SHARED_KEY_HINTS):
        return "answer_key_files"
    # 无法判定时默认归为试卷，避免试卷丢失导致全批失败
    return "paper_files"


def _is_supported(name: str) -> bool:
    return PurePosixPath(name).suffix.lower() in SUPPORTED_EXTENSIONS


def _read_manifest(entries: dict[str, bytes]) -> dict[str, Any] | None:
    """从条目里读取可选的 manifest.json。"""
    raw = entries.get(MANIFEST_NAME)
    if raw is None:
        return None
    try:
        data = json.loads(raw.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise BatchParseError("manifest.json 格式错误，必须是合法 JSON") from exc
    if not isinstance(data, dict):
        raise BatchParseError("manifest.json 必须是 JSON 对象")
    return data


def _apply_manifest(parsed: ParsedBatch, manifest: dict[str, Any]) -> None:
    """应用 manifest 覆盖项（effective_mode / student_id 映射）。"""
    mode = manifest.get("effective_mode") or manifest.get("input_mode")
    if isinstance(mode, str) and mode.strip():
        parsed.effective_mode = mode.strip()
    override_raw = manifest.get("student_ids") or manifest.get("student_id_map")
    if isinstance(override_raw, dict):
        parsed.student_id_override = {
            str(k).strip(): str(v).strip()
            for k, v in override_raw.items()
            if str(k).strip() and str(v).strip()
        }


def _split_entries(zf: zipfile.ZipFile) -> tuple[dict[str, list[str]], dict[str, bytes]]:
    """遍历 zip 成员，分桶为「目录→文件名列表」与「特殊文件内容」。

    返回:
        dirs: top-level 目录名 -> 其下相对文件路径列表（过滤掉目录条目本身）
        special: manifest.json 等单文件的内容
    """
    dirs: dict[str, list[str]] = {}
    special: dict[str, bytes] = {}
    for info in zf.infolist():
        if info.is_dir():
            continue
        # 防止 zip slip：拒绝绝对路径或 .. 段
        name = info.filename.replace("\\", "/")
        if name.startswith("/") or ".." in PurePosixPath(name).parts:
            raise BatchParseError(f"非法路径条目: {info.filename}")
        parts = PurePosixPath(name).parts
        if not parts:
            continue
        top = parts[0]
        # 顶层单文件只接受 manifest.json
        if len(parts) == 1:
            if top.lower() == MANIFEST_NAME:
                special[MANIFEST_NAME] = zf.read(info)
            continue
        dirs.setdefault(top, []).append(name)
    return dirs, special


def parse_batch_zip(
    raw: bytes,
    *,
    max_total_bytes: int = DEFAULT_MAX_TOTAL_BYTES,
    max_file_count: int = DEFAULT_MAX_FILE_COUNT,
    max_files_per_student: int = DEFAULT_MAX_FILES_PER_STUDENT,
    student_id_map: dict[str, str] | None = None,
) -> ParsedBatch:
    """解析批量 zip 字节流。

    Args:
        raw: zip 文件的原始字节。
        max_total_bytes: 所有解压文件总字节上限。
        max_file_count: 文件总数上限。
        max_files_per_student: 单个学生文件数上限。
        student_id_map: 显式学号映射 {目录名: 学号}，覆盖 manifest 中的配置。
            优先级：显式入参 > manifest.student_ids。

    Returns:
        ParsedBatch: 解析结果。

    Raises:
        BatchParseError: 任何结构性问题（空包、无学号目录、文件超限、重复学号等）。
    """
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile as exc:
        raise BatchParseError("上传文件不是有效的 zip 包") from exc

    # 防爆：先按 ZipInfo 累计，避免真正解压时撑爆内存
    total = 0
    count = 0
    for info in zf.infolist():
        if info.is_dir():
            continue
        total += info.file_size
        count += 1
        if total > max_total_bytes:
            raise BatchParseError(
                f"解压后总大小超过上限 {max_total_bytes // (1024 * 1024)} MB"
            )
        if count > max_file_count:
            raise BatchParseError(f"文件数量超过上限 {max_file_count}")

    dirs, special = _split_entries(zf)
    parsed = ParsedBatch()

    manifest = _read_manifest(special)
    if manifest is not None:
        _apply_manifest(parsed, manifest)

    # 显式入参覆盖 manifest（以 manifest 为底，逐项覆盖；显式优先级最高）
    if student_id_map:
        merged: dict[str, str] = dict(parsed.student_id_override or {})
        for k, v in student_id_map.items():
            k_str = str(k).strip()
            v_str = str(v).strip()
            if k_str and v_str:
                merged[k_str] = v_str
        parsed.student_id_override = merged or None

    # 处理 _shared
    shared_entries = dirs.pop(SHARED_DIR, [])
    for rel in shared_entries:
        # 取末段作为展示文件名
        base = PurePosixPath(rel).name
        if not _is_supported(base):
            continue
        content = zf.read(rel)
        entry = FileEntry(name=base, content=content, content_type=_guess_content_type(base))
        bucket = _classify_shared_file(base)
        if bucket == "paper_files":
            parsed.shared_paper_files.append(entry)
        else:
            parsed.shared_answer_key_files.append(entry)

    # 处理各学号目录
    students: list[StudentGroup] = []
    seen_ids: set[str] = set()
    for dir_name, files in dirs.items():
        student_id = dir_name.strip()
        if not student_id:
            continue
        # manifest 可覆盖学号
        if parsed.student_id_override and student_id in parsed.student_id_override:
            student_id = parsed.student_id_override[student_id]
        if student_id in seen_ids:
            raise BatchParseError(f"重复的学号目录: {student_id}")
        supported = [f for f in files if _is_supported(PurePosixPath(f).name)]
        if not supported:
            # 没有任何支持格式的文件，跳过该目录（而非整体失败，KISS）
            continue
        if len(supported) > max_files_per_student:
            raise BatchParseError(
                f"学号 {student_id} 的文件数 {len(supported)} 超过上限 {max_files_per_student}"
            )
        group = StudentGroup(student_id=student_id)
        for rel in supported:
            base = PurePosixPath(rel).name
            group.answer_sheets.append(
                FileEntry(name=base, content=zf.read(rel), content_type=_guess_content_type(base))
            )
        students.append(group)
        seen_ids.add(student_id)

    if not students:
        raise BatchParseError(
            "未解析到任何学生答题卡：请确认 zip 内包含以学号命名的文件夹，"
            "且每个文件夹下有图片或 PDF。"
        )

    parsed.students = students
    return parsed
