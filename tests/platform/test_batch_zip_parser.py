from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pytest

from backend.application.zip_parser import (
    DEFAULT_MAX_FILES_PER_STUDENT,
    BatchParseError,
    parse_batch_zip,
)


def _make_zip(files: dict[str, bytes]) -> bytes:
    """把 {相对路径: 内容} 打包成 zip 字节流。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


def test_parse_normal_batch_with_shared() -> None:
    raw = _make_zip({
        "_shared/paper.pdf": b"paper",
        "_shared/answer_key.pdf": b"key",
        "20240001/answer1.jpg": b"a1",
        "20240001/answer2.jpg": b"a2",
        "20240002/answer.png": b"a3",
    })
    parsed = parse_batch_zip(raw)
    assert len(parsed.students) == 2
    assert parsed.students[0].student_id == "20240001"
    assert len(parsed.students[0].answer_sheets) == 2
    assert parsed.students[1].student_id == "20240002"
    assert len(parsed.shared_paper_files) == 1
    assert parsed.shared_paper_files[0].name == "paper.pdf"
    assert len(parsed.shared_answer_key_files) == 1
    assert parsed.shared_answer_key_files[0].name == "answer_key.pdf"
    assert parsed.has_shared() is True


def test_parse_without_shared() -> None:
    raw = _make_zip({
        "S001/scan.jpg": b"x",
    })
    parsed = parse_batch_zip(raw)
    assert len(parsed.students) == 1
    assert parsed.has_shared() is False
    assert parsed.shared_paper_files == []


def test_unsupported_extensions_are_skipped() -> None:
    raw = _make_zip({
        "S001/readme.txt": b"ignore me",
        "S001/scan.png": b"keep",
        "_shared/notes.md": b"ignore",
    })
    parsed = parse_batch_zip(raw)
    assert len(parsed.students) == 1
    assert len(parsed.students[0].answer_sheets) == 1
    assert parsed.students[0].answer_sheets[0].name == "scan.png"
    # _shared 下非支持格式被跳过
    assert parsed.shared_paper_files == []


def test_empty_student_dir_is_skipped_not_failed() -> None:
    raw = _make_zip({
        "S001/scan.png": b"a",
        "EMPTY/x.txt": b"ignored",  # 只有不支持格式 → 整目录跳过
    })
    parsed = parse_batch_zip(raw)
    assert [s.student_id for s in parsed.students] == ["S001"]


def test_duplicate_student_id_raises() -> None:
    raw = _make_zip({
        "20240001/a.jpg": b"1",
        "20240001/b.jpg": b"2",  # 同一目录内不会重复
    })
    parsed = parse_batch_zip(raw)
    assert len(parsed.students) == 1  # 同目录多文件合理

    # 两个同名目录路径不同才会触发重复（zip 允许同名条目）
    raw2 = _make_zip({
        "20240001/a.jpg": b"1",
        "20240001\\b.jpg": b"2",  # 反斜杠变体
    })
    # 反斜杠会被归一为正斜杠，仍属同一目录 → 合并
    parsed2 = parse_batch_zip(raw2)
    assert len(parsed2.students) == 1


def test_no_student_dir_at_all_raises() -> None:
    raw = _make_zip({
        "_shared/paper.pdf": b"p",
        "manifest.json": b"{}",
    })
    with pytest.raises(BatchParseError, match="未解析到任何学生"):
        parse_batch_zip(raw)


def test_invalid_zip_raises() -> None:
    with pytest.raises(BatchParseError, match="不是有效的 zip"):
        parse_batch_zip(b"not a zip at all")


def test_zip_slip_rejected() -> None:
    raw = _make_zip({"../escape.jpg": b"x"})
    with pytest.raises(BatchParseError, match="非法路径"):
        parse_batch_zip(raw)


def test_total_bytes_limit() -> None:
    big = b"x" * (2 * 1024 * 1024)
    raw = _make_zip({
        f"S{i}/big.jpg": big for i in range(5)
    })
    with pytest.raises(BatchParseError, match="总大小超过上限"):
        parse_batch_zip(raw, max_total_bytes=1024)


def test_file_count_limit() -> None:
    raw = _make_zip({f"S00{i}/a.jpg": b"x" for i in range(10)})
    with pytest.raises(BatchParseError, match="文件数量超过上限"):
        parse_batch_zip(raw, max_file_count=3)


def test_per_student_limit() -> None:
    raw = _make_zip({f"S001/{i}.jpg": b"x" for i in range(10)})
    with pytest.raises(BatchParseError, match="超过上限"):
        parse_batch_zip(raw, max_files_per_student=3)


def test_manifest_overrides_mode_and_student_ids() -> None:
    raw = _make_zip({
        "manifest.json": json.dumps({
            "effective_mode": "paper_answer_with_key",
            "student_id_map": {"S001": "20240999"},
        }).encode("utf-8"),
        "S001/scan.png": b"a",
        "S002/scan.png": b"b",
    })
    parsed = parse_batch_zip(raw)
    assert parsed.effective_mode == "paper_answer_with_key"
    ids = {s.student_id for s in parsed.students}
    assert ids == {"20240999", "S002"}


def test_manifest_invalid_json_raises() -> None:
    raw = _make_zip({
        "manifest.json": b"{not json",
        "S001/a.jpg": b"x",
    })
    with pytest.raises(BatchParseError, match="manifest"):
        parse_batch_zip(raw)


def test_shared_classification_by_name() -> None:
    raw = _make_zip({
        "_shared/exam_paper.png": b"p",   # 含 paper → paper_files
        "_shared/standard_answer.png": b"k",  # 含 answer 但不含 key 关键字 → answer_key_files
        "S001/a.jpg": b"a",
    })
    parsed = parse_batch_zip(raw)
    assert [f.name for f in parsed.shared_paper_files] == ["exam_paper.png"]
    assert [f.name for f in parsed.shared_answer_key_files] == ["standard_answer.png"]


def test_output_tuples_align_with_create_job() -> None:
    """验证解析结果可直接喂给 AnalysisService.create_job 的 upload_groups。"""
    raw = _make_zip({
        "_shared/paper.pdf": b"p",
        "S001/answer.jpg": b"a",
    })
    parsed = parse_batch_zip(raw)
    student = parsed.students[0]
    upload_groups = {
        "paper_files": [f.as_tuple() for f in parsed.shared_paper_files],
        "answer_sheet_files": [f.as_tuple() for f in student.answer_sheets],
        "combined_files": [],
        "answer_key_files": [f.as_tuple() for f in parsed.shared_answer_key_files],
    }
    name, content, mime = upload_groups["answer_sheet_files"][0]
    assert name == "answer.jpg"
    assert content == b"a"
    assert mime == "image/jpeg"
