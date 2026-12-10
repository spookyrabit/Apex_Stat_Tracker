"""Sheet_Write: a Calc lock file left behind by a crashed or killed Calc (no soffice running, older than STALE_LOCK_AGE)
no longer counts as "open in Calc"; a fresh lock, or one with soffice running, still does."""
import contextlib, io, os, sys, tempfile, time
from pathlib import Path

import _helpers
sys.path.insert(0, str(_helpers.ROOT))
import Sheet_Write as SW

NOW = time.time()
OLD = SW.STALE_LOCK_AGE + 60
FRESH = SW.STALE_LOCK_AGE - 60

def lock_of(folder, age):
    """The lock file of a workbook in `folder`, `age` seconds old."""
    book = Path(folder) / "Apex Game Data S99.ods"
    lock = SW.lock_file(book)
    lock.write_text("lock")
    os.utime(lock, (NOW - age, NOW - age))
    return book, lock

def check(book, running):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        return SW.open_in_calc(book, running, NOW), out.getvalue()

with tempfile.TemporaryDirectory() as tmp:
    for calc in SW.CALC_PROCESSES:                    # a running LibreOffice keeps even an old lock
        book, lock = lock_of(tmp, OLD)
        assert check(book, ["bash", calc]) == (True, ""), calc
        assert lock.exists(), calc
    book, lock = lock_of(tmp, FRESH)                  # a fresh lock is never stale (Calc may just have crashed)
    assert check(book, ["bash"]) == (True, "")
    assert lock.exists()
    book, lock = lock_of(tmp, OLD)                    # old lock, no Calc: stale -> logged and removed
    is_open, said = check(book, ["bash", "python3"])
    assert not is_open and not lock.exists()
    assert lock.name in said and "stale" in said, said
    assert check(book, []) == (False, "")             # no lock at all: not open, nothing said
    assert not SW.stale_lock(lock_of(tmp, FRESH)[1], [], NOW) and SW.stale_lock(lock_of(tmp, OLD)[1], [], NOW)

    # What waits on it: check_closed (the Sheet_Write.py commands) and pending_ready (the capture's retry)
    real_running, SW.calc_running = SW.calc_running, lambda: ["bash"]
    real_now, SW.time = SW.time, type("T", (), {"time": staticmethod(lambda: NOW), "sleep": time.sleep})
    try:
        book, lock = lock_of(tmp, OLD)
        with contextlib.redirect_stdout(io.StringIO()):
            SW.check_closed([book])                   # would sys.exit("Close ... in Calc first") on a live lock
        assert not lock.exists()
        SW.HERE, SW.PENDING_FLAG = Path(tmp), Path(tmp) / ".sheet_pending"
        SW.PENDING_FLAG.write_text(book.name)
        book, lock = lock_of(tmp, FRESH)
        assert not SW.pending_ready() and lock.exists()
        os.utime(lock, (NOW - OLD, NOW - OLD))
        with contextlib.redirect_stdout(io.StringIO()):
            assert SW.pending_ready() and not lock.exists()
        book, lock = lock_of(tmp, OLD)
        SW.calc_running = lambda: ["soffice.bin"]
        try:
            SW.check_closed([book])
            raise AssertionError("an old lock with Calc running must block")
        except SystemExit as e:
            assert "in Calc first" in str(e)
        assert not SW.pending_ready() and lock.exists()
    finally:
        SW.calc_running, SW.time = real_running, real_now
print("ok")
