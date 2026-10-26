from pathlib import Path


def test_project_workspace_does_not_enable_raw_html_markdown():
    source = Path("frontend/src/pages/ProjectWorkspace.tsx").read_text(encoding="utf-8")

    assert "rehype-raw" not in source
    assert "rehypeRaw" not in source
