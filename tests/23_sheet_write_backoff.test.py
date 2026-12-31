"""Sheet_Write after a failed workbook write: note_failure keeps the try count in .sheet_pending and pending_ready waits
RETRY_AFTER (1, 5, 15, 60 min) instead of being ready every minute; a flag naming a workbook open in Calc still waits;
the same error counts as not new (logged once). A job whose LibreOffice hangs past JOB_TIMEOUT is killed with
everything it started (a stand-in launcher that starts a child), and the job lock is free again."""
import contextlib, fcntl, io, json, os, signal, subprocess, sys, tempfile, time
from pathlib import Path

import _helpers
sys.path.insert(0, str(_helpers.ROOT))
import Sheet_Write as SW

NOW = time.time()

def alive(pid):
    """The process is running (a zombie waiting to be reaped counts as gone)."""
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except (FileNotFoundError, IndexError):
        return False

with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    SW.HERE = SW.CAPTURES_FOLDER = tmp
    SW.PENDING_FLAG = tmp / ".sheet_pending"
    SW.JOB_FILE, SW.RESULT_FILE = tmp / ".calc_job.json", tmp / ".calc_result.json"
    SW.LOG_FILE, SW.PROFILE, SW.JOB_LOCK = tmp / "libreoffice.log", tmp / ".libreoffice_profile", tmp / ".calc_job.lock"
    SW.calc_running = lambda: ["bash"]

    assert not SW.pending_ready(NOW)                                   # no flag: nothing waits
    SW.PENDING_FLAG.touch()                                            # an empty flag from before: one try now
    assert SW.pending_ready(NOW)

    # Failures in a row: each waits longer; the same error isn't new, another one is
    errors = ["FileNotFoundError: [Errno 2] No such file or directory: '/snap/bin/libreoffice'"] * 5
    for tries, error in enumerate(errors, 1):
        new, wait = SW.note_failure(error, NOW)
        assert new == (tries == 1) and wait == SW.RETRY_AFTER[min(tries, 4) - 1], (tries, new, wait)
        assert not SW.pending_ready(NOW) and not SW.pending_ready(NOW + wait - 1)
        assert SW.pending_ready(NOW + wait)
    assert SW.RETRY_AFTER == (60, 300, 900, 3600)
    saved = json.loads(SW.PENDING_FLAG.read_text())
    assert saved["failures"] == 5 and saved["error"] == errors[0] and saved["waiting"] == []
    assert SW.note_failure("RuntimeError: macro failed", NOW) == (True, 3600)

    # A workbook open in Calc (fresh lock) keeps waiting after the back-off; closed, it goes
    book = tmp / "Apex Game Data S99.ods"
    SW.PENDING_FLAG.write_text(book.name)
    SW.lock_file(book).write_text("lock")
    assert SW.note_failure("TimeoutError: LibreOffice didn't finish the job", NOW) == (True, 60)
    assert json.loads(SW.PENDING_FLAG.read_text())["waiting"] == [book.name]
    assert not SW.pending_ready(NOW + 3600)
    SW.lock_file(book).unlink()
    assert SW.pending_ready(NOW + 60) and not SW.pending_ready(NOW + 59)

    # A hung LibreOffice: the launcher stand-in starts a child and both sleep; after JOB_TIMEOUT both are killed
    launcher, child_pid = tmp / "fake_libreoffice", tmp / "child.pid"
    launcher.write_text(f"#!/bin/sh\nsleep 120 &\necho $! > '{child_pid}'\nwait\n")
    launcher.chmod(0o755)
    SW.libreoffice = lambda: str(launcher)
    SW.JOB_TIMEOUT = 1
    out = io.StringIO()
    started = time.monotonic()
    try:
        with contextlib.redirect_stdout(out):
            SW.run_job({"action": "append"})
        raise AssertionError("a hung job must raise")
    except subprocess.TimeoutExpired:
        pass
    assert time.monotonic() - started < 10
    pid = int(child_pid.read_text())
    for _ in range(20):                                             # killed: gone within a moment
        if not alive(pid):
            break
        time.sleep(0.1)
    else:
        os.kill(pid, signal.SIGKILL)
        raise AssertionError("the LibreOffice stand-in's child was left running")
    assert "Stopped the headless LibreOffice" in out.getvalue(), out.getvalue()

    # The lock went with the failed job: the next one doesn't wait
    with open(SW.JOB_LOCK, "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)  # raises BlockingIOError if still held
print("ok")
