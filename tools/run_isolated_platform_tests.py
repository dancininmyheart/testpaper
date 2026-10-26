"""Run pytest in a child process with disposable platform databases and storage."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile


def isolated_environment(root: Path) -> dict[str, str]:
    env = os.environ.copy()
    repo = Path(__file__).resolve().parents[1]
    env.update({
        "APP_DB_PATH": str(root / "app.db"),
        "APP_STORAGE_ROOT": str(root / "storage"),
        "MASTERY_DB_PATH": str(root / "mastery.db"),
        "WORKER_ENABLED": "false",
        "DEMO_MOCK_MODE": "true",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUTF8": "1",
        "PYTHONPATH": os.pathsep.join(filter(None, (str(repo), env.get("PYTHONPATH")))),
    })
    return env


def main() -> int:
    args = sys.argv[1:] or ["tests/platform"]
    if any(arg.startswith("--basetemp") for arg in args):
        raise SystemExit("--basetemp is managed by the isolated test runner")
    repo = Path(__file__).resolve().parents[1]
    # The child exits before cleanup, releasing Windows SQLite file handles.
    with tempfile.TemporaryDirectory(prefix="testpaper-tests-") as directory:
        root = Path(directory)
        result = subprocess.run(
            [sys.executable, "-B", "-m", "pytest", "-p", "no:cacheprovider",
             "--basetemp", str(root / "pytest"), *args],
            cwd=repo, env=isolated_environment(root), check=False,
        )
        return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
