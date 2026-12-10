"""Shared by the tests that import Extract_Stats (it needs cv2: the system python has none, the repo's .venv does)."""
import subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

def need_cv2(test_file):
    """Run the calling test again under the repo's .venv python when this python has no cv2 (a worktree has no .venv of
    its own: the main folder's is used). Call it first thing; it returns only when cv2 imports."""
    try:
        import cv2  # noqa: F401
        return
    except ImportError:
        pass
    common = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=ROOT,
                            capture_output=True, text=True, check=True).stdout.strip()
    venvs = [p for p in (ROOT / ".venv/bin/python", Path(common).parent / ".venv/bin/python") if p.exists()]
    sys.exit(subprocess.run([str(venvs[0]), test_file]).returncode if venvs else "no python with cv2 (.venv)")
