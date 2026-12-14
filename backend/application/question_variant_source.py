"""Build a reproducible, answer-free Q2Q input from the teacher's saved question."""
from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict

TYPES = {"单选题", "多选题", "填空题", "解答题", "判断题", "简答题"}
ALIASES = {"fill": "填空题", "solve": "解答题", "single_choice": "单选题",
           "multiple_choice": "多选题", "单项选择题": "单选题", "多项选择题": "多选题"}
_OPTION = re.compile(r"(?:^|\s)([A-H])[.．、]\s*")
_PART = re.compile(r"(?m)(?:^|(?<=[。：；;]))[ \t]*[（(](\d{1,2})[)）][ \t]*")
_FIGURE = re.compile(r"如图|见图|下图|图中|!\[.*?\]\(|\[image:", re.I)


def _text(row: dict) -> str:
    for fields in (row, row.get("raw") or {}):
        for key in ("content", "problem_text_full", "problem_text", "content_markdown",
                    "question_anchor_text", "question_text", "sub_text", "text"):
            value = fields.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return ""


def _split_labels(stem: str, pattern: re.Pattern, values: list[str], issues: list[str]):
    """Only separate a complete ordered sequence, retaining ambiguous edits for review."""
    matches = list(pattern.finditer(stem))
    if not matches:
        if values:
            lines = stem.splitlines()
            if [s.strip() for s in lines[-len(values):]] == values:
                stem = "\n".join(lines[:-len(values)]).strip()
        return stem, values
    is_option = pattern is _OPTION
    labels = [m[1] for m in matches]
    expected = [chr(65 + i) if is_option else str(i + 1) for i in range(len(matches))]
    if labels != expected or len(matches) < 2 or not stem[:matches[0].start()].strip():
        issues.append("选项或小问编号不完整，请核对题面")
        return stem, values
    ends = [m.start() for m in matches[1:]] + [len(stem)]
    extracted = [stem[m.end():end].strip() for m, end in zip(matches, ends)]
    if is_option and all(extracted):
        extracted = [f"{label}. {text}" for label, text in zip(labels, extracted)]
    if values and extracted != values:
        issues.append("题面与保存的选项或小问不一致，请核对")
    return stem[:matches[0].start()].strip(), extracted


def _build(row: dict, children: list[dict], missing_parent: bool) -> dict:
    raw = row.get("raw") or {}
    kind = row.get("question_type")
    kind = kind if kind in TYPES else ALIASES.get(kind, "未知")
    issues = ["缺少母题，请补全公共条件"] if missing_parent else []
    stem = _text(row)
    options = raw.get("options") or []
    if isinstance(options, dict):
        options = [f"{key}. {str(value).strip()}" if str(value or "").strip() else ""
                   for key, value in sorted(options.items())]
    elif isinstance(options, list):
        options = [str(value).strip() for value in options]
    else:
        issues.append("请核对选项格式")
        options = []
    if kind in ("单选题", "多选题", "未知") or options:
        stem, options = _split_labels(stem, _OPTION, options, issues)

    parts = raw.get("sub_questions") or []
    subs = [_text(sub) if isinstance(sub, dict) else str(sub).strip()
            for sub in parts] if isinstance(parts, list) else []
    if children:
        child_text = [_text(child) for child in children]
        if subs and subs != child_text:
            issues.append("母题与子题内容不一致，请核对")
        subs = child_text
    stem, subs = _split_labels(stem, _PART, subs, issues)
    if not all(subs) or not all(options):
        issues.append("选项或小问内容为空")
        subs = [text for text in subs if text]
        options = [text for text in options if text]
    figure = any(_FIGURE.search(_text(q)) or any((q.get("raw") or {}).get(k)
                 for k in ("image_refs", "images_on_page", "matched_image_ids"))
                 for q in [row, *children])
    return {
        "question_count": 1, "number": str(row["question_id"]),
        "question": dict(type=kind, stem=stem, options=options, subquestions=subs) if stem else None,
        "original_answer": None, "figure_refs": [], "requires_unreadable_figure": figure,
        "issues": issues,
    }


def project_sources(rows: list[dict]) -> dict[str, tuple[dict, str]]:
    """All children share the complete parent snapshot, including the sibling order."""
    ids = {row["question_id"] for row in rows}
    children = defaultdict(list)
    for row in rows:
        parent = row.get("parent_question_id")
        if parent in ids and parent != row["question_id"]:
            children[parent].append(row)
    result = {}
    for row in rows:
        key = row["question_id"]
        parent = row.get("parent_question_id")
        if parent in ids and parent != key:
            continue
        source = _build(row, children[key], bool(parent))
        encoded = json.dumps(source, sort_keys=True, ensure_ascii=False).encode()
        result[key] = source, hashlib.sha256(encoded).hexdigest()
        for child in children[key]:
            result[child["question_id"]] = result[key]
    return result


def revise_source(source: dict, question: dict) -> dict:
    if source.get("question_count") != 1 or not source.get("question"):
        raise ValueError("请重新上传一张完整的单题图片")
    if not isinstance(question, dict) or set(question) != {"type", "stem", "options", "subquestions"}:
        raise ValueError("请提供题型、题干、选项和小问")
    kind = question["type"]
    if not isinstance(kind, str) or kind not in TYPES:
        raise ValueError("请选择题型")
    for key in ("options", "subquestions"):
        if not isinstance(question[key], list) or len(question[key]) > 50:
            raise ValueError("请检查选项或小问格式")
    texts = [question["stem"], *question["options"], *question["subquestions"]]
    if any(not isinstance(s, str) or not s.strip() for s in texts) or sum(map(len, texts)) > 20000:
        raise ValueError("题目内容为空或过长")
    if kind in ("单选题", "多选题") and len(question["options"]) < 2:
        raise ValueError("请补全选择题选项")
    if any(_FIGURE.search(text) for text in texts):
        raise ValueError("请将关键图形条件完整改写成文字")
    if source.get("requires_unreadable_figure") and question["stem"] == source["question"]["stem"]:
        raise ValueError("请补全图形条件后再试")
    return dict(source, question=question, original_answer=None, issues=[],
                figure_refs=[], requires_unreadable_figure=False)
