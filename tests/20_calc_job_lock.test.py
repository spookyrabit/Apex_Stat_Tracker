"""Sheet_Write.run_job: one workbook job at a time across processes (job_lock). Two processes start a job together,
with a stand-in for LibreOffice (subprocess.run patched: it answers the job file after a second): the second waits
for the first, and each gets its own result. A job that finds the lock held past its time limit gives up
(TimeoutError) without touching the job files, and a failed job leaves the lock free."""
import fcntl, json, subprocess, sys, tempfile, time
from pathlib import Path

import _helpers
sys.path.insert(0, str(_helpers.ROOT))
import Sheet_Write as SW

LIBREOFFICE_SECONDS = 1.0

def use_folder(folder):
    """Point every file run_job uses at `folder` (never the real Captures/)."""
    folder = Path(folder)
    SW.CAPTURES_FOLDER = folder
    SW.JOB_FILE, SW.RESULT_FILE = folder / ".calc_job.json", folder / ".calc_result.json"
    SW.LOG_FILE, SW.PROFILE, SW.JOB_LOCK = folder / "libreoffice.log", folder / ".libreoffice_profile", folder / ".calc_job.lock"

def fake_libreoffice(calls):
    """Stands in for subprocess.run(soffice ...): reads the job file, takes a while, writes the result the macro would."""
    def run(cmd, **kwargs):
        start = time.time()
        job = json.loads(SW.JOB_FILE.read_text())
        time.sleep(LIBREOFFICE_SECONDS)
        Path(job["result"]).write_text(json.dumps({"ok": job["tag"] != "fail", "tag": job["tag"], "error": "macro failed"}))
        calls.append((start, time.time()))
    return run

if sys.argv[1:2] == ["worker"]:                      # one of the two writer processes
    use_folder(sys.argv[2])
    calls = []
    SW.subprocess.run = fake_libreoffice(calls)
    result = SW.run_job({"action": "append", "tag": sys.argv[3]})
    print(json.dumps({"tag": result["tag"], "calls": calls}))
    sys.exit(0)

with tempfile.TemporaryDirectory() as tmp:
    # Two writers at once (the capture's Extract_Stats.py and the window's Sheet_Write.py --update)
    writers = [subprocess.Popen([sys.executable, __file__, "worker", tmp, tag], stdout=subprocess.PIPE, text=True)
               for tag in ("capture", "window")]
    outs = [w.communicate(timeout=60)[0] for w in writers]
    assert all(w.returncode == 0 for w in writers), outs
    results = [json.loads(o.strip().splitlines()[-1]) for o in outs]
    assert [r["tag"] for r in results] == ["capture", "window"], results      # each its own result
    (a_start, a_end), (b_start, b_end) = sorted(r["calls"][0] for r in results)
    assert b_start >= a_end, f"the jobs overlapped: {a_start:.2f}-{a_end:.2f} and {b_start:.2f}-{b_end:.2f}"
    assert sum("Waiting for another workbook write" in o for o in outs) == 1, outs   # the second one said it waits

    use_folder(tmp)
    assert not SW.JOB_FILE.exists() and not SW.RESULT_FILE.exists()        # both jobs cleaned up after themselves
    calls = []
    SW.subprocess.run = fake_libreoffice(calls)

    # The lock held by another process past the time limit: give up, LibreOffice never started, no job file written
    holder = subprocess.Popen([sys.executable, "-c", "import fcntl, sys, time; f = open(sys.argv[1], 'a'); "
                               "fcntl.flock(f, fcntl.LOCK_EX); print('held', flush=True); time.sleep(30)", str(SW.JOB_LOCK)],
                              stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "held"
        started = time.monotonic()
        SW.LOCK_WAIT = 1
        try:
            SW.run_job({"action": "append", "tag": "late"})
            raise AssertionError("run_job must give up while another job holds the lock")
        except TimeoutError as e:
            assert "still running" in str(e), e
        assert 1 <= time.monotonic() - started < 5
        assert calls == [] and not SW.JOB_FILE.exists()
    finally:
        holder.kill()
        holder.wait()

    # A job whose macro fails raises, and the lock is free again for the next one (no wait)
    try:
        SW.run_job({"action": "append", "tag": "fail"})
        raise AssertionError("a failed macro must raise")
    except RuntimeError as e:
        assert "macro failed" in str(e)
    with open(SW.JOB_LOCK, "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)  # raises BlockingIOError if still held
        fcntl.flock(f, fcntl.LOCK_UN)
    assert SW.run_job({"action": "append", "tag": "next"})["tag"] == "next" and len(calls) == 2
print("ok")
