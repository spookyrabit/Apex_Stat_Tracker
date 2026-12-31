"""Shared by the tests that import Extract_Stats (it needs cv2: the system python has none, the repo's .venv does)
and the ones that read the real kept data (Captures/)."""
import subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKIP_EXIT = 77          # a test's exit code for "skipped" (run_all.py counts it apart from passes and fails)

def skip(reason):
    """End the calling test as skipped: it needs real kept data that isn't here (prints "skipped: <reason>")."""
    print("skipped:", reason)
    sys.exit(SKIP_EXIT)

def main_folder():
    """The repo's main folder: where the .venv and the kept data (Captures/) are; a worktree's own folder has neither."""
    common = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=ROOT,
                            capture_output=True, text=True, check=True).stdout.strip()
    return Path(common).parent

def captures_folder():
    """Captures/ with the real kept matches (git-ignored): this folder's, else the main folder's (a worktree has
    none). Real data only: the tests that use it skip when it holds no match."""
    own = ROOT / "Captures"
    return own if any(own.glob("*/stats.json")) else main_folder() / "Captures"

def kept_matches(*files, newest):
    """The `newest` real match folders that have stats.json and every one of `files`, newest first (names are timestamps)."""
    folders = sorted((p.parent for p in captures_folder().glob("*/stats.json") if all((p.parent / f).exists() for f in files)),
                     reverse=True)
    return folders[:newest]

def need_cv2(test_file):
    """Run the calling test again under the repo's .venv python when this python has no cv2 (a worktree has no .venv of
    its own: the main folder's is used). Call it first thing; it returns only when cv2 imports."""
    try:
        import cv2  # noqa: F401
        return
    except ImportError:
        pass
    venvs = [p for p in (ROOT / ".venv/bin/python", main_folder() / ".venv/bin/python") if p.exists()]
    sys.exit(subprocess.run([str(venvs[0]), test_file]).returncode if venvs else "no python with cv2 (.venv)")
