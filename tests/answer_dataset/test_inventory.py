"""Inventory tests use only small, synthetic images under pytest's workspace."""

import io
import json
import os
from pathlib import Path

from PIL import Image
import pytest

from experiments.answer_dataset.inventory import scan_sources


def _image(path, *, size=(7, 5), color="red", image_format="PNG"):
    Image.new("RGB", size, color).save(path, format=image_format)
    return path


def _source(root, source_id="s1", source_kind="answer_crop"):
    return {"source_id": source_id, "root": root, "source_kind": source_kind}


def test_content_deduplication_has_deterministic_ids_and_private_paths(tmp_path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    original = _image(first / "private_student_alpha.PNG")
    (second / "private_student_beta.png").write_bytes(original.read_bytes())
    _image(second / "private_template_gamma.bmp", size=(3, 4), color="blue", image_format="BMP")
    (first / "damaged.png").write_bytes(b"\x89PNG\r\n\x1a\nbroken")
    (first / "model_result.json").write_text('{"secret": "not an annotation"}', encoding="utf-8")
    sources = [_source(first, "a"), _source(second, "b", "unclassified_image")]

    manifest, private = scan_sources(sources)
    repeated = scan_sources(list(reversed(sources)))

    assert repeated == (manifest, private)
    assert manifest["schema_version"] == "answer_dataset_v1"
    assert manifest["summary"] == {
        "image_files_seen": 4, "unique_assets": 2, "duplicate_files": 1,
        "invalid_images": 1, "skipped_links": 0, "non_image_files": 1,
    }
    assert [asset["asset_id"] for asset in manifest["assets"]] == sorted(
        asset["asset_id"] for asset in manifest["assets"]
    )
    png = next(asset for asset in manifest["assets"] if asset["media_type"] == "image/png")
    assert png["asset_id"] == "asset_" + png["sha256"]
    assert len(png["sha256"]) == 64
    assert (png["width"], png["height"], png["byte_size"]) == (7, 5, original.stat().st_size)
    assert png["source_ids"] == ["a", "b"]
    assert png["source_kinds"] == ["answer_crop", "unclassified_image"]
    assert private["local_only"] is True
    assert private["roots"] == {"a": str(first.resolve()), "b": str(second.resolve())}
    assert private["assets"][png["asset_id"]] == [
        {"source_id": "a", "relative_path": "private_student_alpha.PNG"},
        {"source_id": "b", "relative_path": "private_student_beta.png"},
    ]
    public_text = json.dumps(manifest)
    for private_value in (str(tmp_path), "private_student_alpha", "private_student_beta", "private_template_gamma"):
        assert private_value not in public_text
    expected_fields = {
        "asset_id", "sha256", "width", "height", "byte_size", "media_type", "source_kinds", "source_ids"
    }
    assert all(set(asset) == expected_fields for asset in manifest["assets"])


def test_non_image_files_are_not_opened_or_hashed(tmp_path, monkeypatch):
    (tmp_path / "private_database.db").write_bytes(b"database sentinel")
    (tmp_path / "model_output.json").write_text("private sentinel", encoding="utf-8")
    (tmp_path / "attachment.pdf").write_bytes(b"%PDF-sentinel")
    (tmp_path / "archive.zip").write_bytes(b"PK-sentinel")
    original_open = io.open

    def guarded_open(file, *args, **kwargs):
        if isinstance(file, (str, Path)) and Path(file).parent == tmp_path:
            pytest.fail("Non-image source contents must not be opened")
        return original_open(file, *args, **kwargs)

    monkeypatch.setattr(io, "open", guarded_open)
    manifest, private = scan_sources([_source(tmp_path)])

    assert manifest["assets"] == []
    assert manifest["summary"]["non_image_files"] == 4
    assert manifest["summary"]["image_files_seen"] == 0
    assert private["assets"] == {}


def test_multiframe_images_are_invalid_and_not_silently_first_frame(tmp_path):
    frames = [Image.new("RGB", (4, 4), color) for color in ("red", "blue")]
    frames[0].save(tmp_path / "animation.gif", save_all=True, append_images=frames[1:], duration=50)

    manifest, private = scan_sources([_source(tmp_path)])

    assert manifest["summary"]["image_files_seen"] == 1
    assert manifest["summary"]["invalid_images"] == 1
    assert manifest["assets"] == []
    assert private["assets"] == {}


def test_dimensions_use_stored_pixels_without_exif_transpose(tmp_path):
    exif = Image.Exif()
    exif[274] = 6
    Image.new("RGB", (4, 9), "green").save(tmp_path / "oriented.jpg", exif=exif)

    manifest, _ = scan_sources([_source(tmp_path)])

    assert (manifest["assets"][0]["width"], manifest["assets"][0]["height"]) == (4, 9)


@pytest.mark.parametrize("suffix,image_format", [(".tiff", "TIFF"), (".gif", "GIF")])
def test_single_frame_supported_images_are_kept(tmp_path, suffix, image_format):
    _image(tmp_path / ("single" + suffix), image_format=image_format)
    manifest, _ = scan_sources([_source(tmp_path)])
    assert manifest["summary"]["invalid_images"] == 0
    assert manifest["summary"]["unique_assets"] == 1


def test_different_encodings_of_the_same_pixels_are_not_deduplicated(tmp_path):
    image = Image.new("RGB", (12, 8), "red")
    first, second = tmp_path / "one.png", tmp_path / "two.png"
    image.save(first, compress_level=0)
    image.save(second, compress_level=9)
    assert first.read_bytes() != second.read_bytes()

    manifest, _ = scan_sources([_source(tmp_path)])

    assert manifest["summary"]["unique_assets"] == 2
    assert manifest["summary"]["duplicate_files"] == 0


def test_file_and_directory_links_are_skipped_without_following(tmp_path):
    source = tmp_path / "source"
    outside = tmp_path / "outside"
    source.mkdir()
    outside.mkdir()
    image = _image(outside / "private_outside.png")
    try:
        (source / "linked_file.png").symlink_to(image)
        (source / "linked_directory").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("This Windows account cannot create symbolic links")

    manifest, private = scan_sources([_source(source)])

    assert manifest["summary"]["skipped_links"] == 2
    assert manifest["summary"]["image_files_seen"] == 0
    assert manifest["assets"] == []
    assert private["assets"] == {}


@pytest.mark.parametrize("field,value", [("source_id", ""), ("source_kind", "model_result")])
def test_invalid_source_definitions_fail_before_scanning(tmp_path, field, value):
    source = _source(tmp_path)
    source[field] = value
    with pytest.raises(ValueError):
        scan_sources([source])


def test_duplicate_source_ids_and_non_directory_roots_are_rejected(tmp_path):
    with pytest.raises(ValueError):
        scan_sources([_source(tmp_path), _source(tmp_path)])
    image = _image(tmp_path / "single.png")
    with pytest.raises(ValueError):
        scan_sources([_source(image)])


def test_empty_string_root_cannot_fall_back_to_the_current_workspace(monkeypatch):
    def no_scan(*args, **kwargs):
        pytest.fail("An empty root must be rejected before any directory is scanned")

    monkeypatch.setattr(os, "scandir", no_scan)
    with pytest.raises(ValueError):
        scan_sources([_source("")])
