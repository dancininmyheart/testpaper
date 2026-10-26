"""Read-only inventory of supported image files with private location indexing."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import stat
import warnings

from PIL import Image


SCHEMA_VERSION = "answer_dataset_v1"
_SOURCE_KINDS = {"answer_crop", "unclassified_image"}


def _is_link(path: Path) -> bool:
    """Include Windows junctions/reparse points, which are not always symlinks."""
    if path.is_symlink():
        return True
    attributes = getattr(path.lstat(), "st_file_attributes", 0)
    return bool(attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def _metadata(path: Path) -> dict:
    with path.open("rb") as stream:
        before = os.fstat(stream.fileno())
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
        stream.seek(0)
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(stream) as image:
                if getattr(image, "n_frames", 1) != 1:
                    raise ValueError("Multi-frame images are not supported")
                width, height = image.size
                media_type = Image.MIME.get(image.format, "")
                if width <= 0 or height <= 0 or not media_type.startswith("image/"):
                    raise ValueError("Unsupported image metadata")
                image.verify()
        after = os.fstat(stream.fileno())
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise ValueError("Image changed during inventory")
    return {
        "asset_id": "asset_" + digest, "sha256": digest,
        "width": width, "height": height, "byte_size": before.st_size,
        "media_type": media_type,
    }


def scan_sources(sources: list[dict]) -> tuple[dict, dict]:
    """Inventory images without OCR, pixel rotation, database reads, or writes.

    Only Pillow-registered image suffixes are opened. Other files, including JSON,
    databases, ZIP and PDF, are counted without reading their contents. Seen image
    counts include damaged and multi-frame candidates; duplicate counts include
    only verified files with exactly matching bytes, not similar-looking pages.
    """
    if not isinstance(sources, list):
        raise ValueError("Sources must be a list")
    definitions = []
    source_ids = set()
    for source in sources:
        if not isinstance(source, dict):
            raise ValueError("Each source must be an object")
        source_id = source.get("source_id")
        source_kind = source.get("source_kind")
        root_value = source.get("root")
        if not isinstance(source_id, str) or not source_id.strip() or source_id in source_ids:
            raise ValueError("Source IDs must be nonempty and unique")
        if not isinstance(source_kind, str) or source_kind not in _SOURCE_KINDS:
            raise ValueError("Unsupported source kind")
        if (not isinstance(root_value, (str, os.PathLike))
                or isinstance(root_value, str) and not root_value.strip()):
            raise ValueError("Each source requires a local directory")
        root = Path(os.path.abspath(Path(root_value).expanduser()))
        if not root.exists() and not root.is_symlink():
            raise ValueError("Source directory does not exist")
        linked_root = any(_is_link(parent) for parent in (root, *root.parents))
        if not linked_root and not root.is_dir():
            raise ValueError("Source root must be a directory")
        source_ids.add(source_id)
        definitions.append((source_id, source_kind, root, linked_root))

    summary = dict.fromkeys(
        ("image_files_seen", "unique_assets", "duplicate_files", "invalid_images", "skipped_links", "non_image_files"), 0
    )
    assets = {}
    private = {"schema_version": SCHEMA_VERSION, "local_only": True, "roots": {}, "assets": {}}
    image_suffixes = set(Image.registered_extensions()) - {".pdf", ".zip"}
    for source_id, source_kind, root, linked_root in sorted(definitions):
        private["roots"][source_id] = str(root)
        if linked_root:
            summary["skipped_links"] += 1
            continue
        pending = [root]
        while pending:
            directory = pending.pop()
            with os.scandir(directory) as iterator:
                entries = sorted(iterator, key=lambda entry: entry.name)
            for entry in entries:
                path = Path(entry.path)
                if _is_link(path):
                    summary["skipped_links"] += 1
                    continue
                if entry.is_dir(follow_symlinks=False):
                    pending.append(path)
                    continue
                if not entry.is_file(follow_symlinks=False) or path.suffix.lower() not in image_suffixes:
                    summary["non_image_files"] += 1
                    continue
                summary["image_files_seen"] += 1
                try:
                    metadata = _metadata(path)
                except (OSError, ValueError, SyntaxError, EOFError,
                        Image.DecompressionBombWarning, Image.DecompressionBombError):
                    summary["invalid_images"] += 1
                    continue
                asset_id = metadata["asset_id"]
                if asset_id in assets:
                    summary["duplicate_files"] += 1
                else:
                    assets[asset_id] = {**metadata, "source_kinds": set(), "source_ids": set()}
                    private["assets"][asset_id] = []
                assets[asset_id]["source_kinds"].add(source_kind)
                assets[asset_id]["source_ids"].add(source_id)
                private["assets"][asset_id].append(
                    {"source_id": source_id, "relative_path": path.relative_to(root).as_posix()}
                )

    ordered_assets = []
    for asset_id, asset in sorted(assets.items()):
        ordered_assets.append({
            **asset,
            "source_kinds": sorted(asset["source_kinds"]),
            "source_ids": sorted(asset["source_ids"]),
        })
    private["assets"] = {
        asset_id: sorted(locations, key=lambda item: (item["source_id"], item["relative_path"]))
        for asset_id, locations in sorted(private["assets"].items())
    }
    summary["unique_assets"] = len(ordered_assets)
    return {"schema_version": SCHEMA_VERSION, "assets": ordered_assets, "summary": summary}, private
