import re
from contextlib import closing
from io import BytesIO
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

from mineru_client import MinerUStandardClient

from .models import OcrResult


class _QuestionOCR(MinerUStandardClient):
    def _request_json(self, method, url, **kwargs):
        # The shared client normally disables formulas and OCR for page layout.
        body = kwargs.get("json_body")
        if method == "POST" and body and "files" in body:
            body["enable_formula"] = True
            for item in body["files"]:
                item["is_ocr"] = True
        return super()._request_json(method, url, **kwargs)

    def _parse_result_archive(self, archive_bytes):
        # Only the Markdown is needed. Avoid loading unrelated layout JSON.
        return {}


def read_image(path: Path, config_path: Path, profile: str | None, output: Path) -> OcrResult:
    with closing(_QuestionOCR(config_path, profile)) as client:
        bundle, data = client.run_file_archive(path)
    with ZipFile(BytesIO(data)) as archive:
        files = [entry for entry in archive.infolist() if entry.filename.lower().endswith(".md")]
        primary = min(files, key=lambda f: (
            PurePosixPath(f.filename).name.lower() != "full.md", f.filename,
        ))
        if primary.file_size > 2 * 1024 * 1024:
            raise ValueError("单题 Markdown 过大")
        markdown = archive.read(primary).decode("utf-8-sig")
    # Treat references as text only. Archive members never become paths.
    refs = re.findall(r'!\[[^\]]*\]\(\s*<?([^\s)>]+)>?|<img\b[^>]*\bsrc=["\']([^"\']+)', markdown, re.I)
    result = OcrResult(batch_id=bundle["batch_id"], markdown=markdown,
                       figures=list(dict.fromkeys(left or right for left, right in refs)))
    (output / "ocr.md").write_text(markdown, encoding="utf-8")
    return result
