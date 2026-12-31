"""Sheet_Write.run_job: one workbook job at a time across processes (job_lock). Two processes start a job together,
with a stand-in for LibreOffice (a script that answers the job file after a second): the second waits
for the first, and each gets its own result. A job that finds the lock held past its time limit gives up
(TimeoutError) without touching the job files, and a failed job leaves the lock free."""
import fcntl, json, subprocess, sys, tempfile, time
from pathlib import Path

import _helpers
sys.path.insert(0, str(_helpers.ROOT))
import Sheet_Write as SW

LIBREOFFICE_SECONDS = 1.0
# Stands in for LibreOffice (called like it: <it> -env:UserInstallation=<PROFILE uri> --headless --norestore <macro url>):
# reads the job file next to PROFILE, takes a while, writes the result the macro would and notes when it ran
FAKE_LIBREOFFICE = f"""#!{sys.executable}
import json, sys, time
from pathlib import Path
from urllib.parse import unquote, urlparse
folder = Path(unquote(urlparse(sys.argv[1].split("=", 1)[1]).path)).parent
start = time.time()
job = json.loads((folder / ".calc_job.json").read_text())
time.sleep({LIBREOFFICE_SECONDS})
Path(job["result"]).write_text(json.dumps({{"ok": job["tag"] != "fail", "tag": job["tag"], "error": "macro failed"}}))
with open(folder / "calls.log", "a") as f:
    f.write(f"{{job['tag']}} {{start}} {{time.time()}}\\n")
"""

def use_folder(folder):
    """Point every file run_job uses at `folder` (never the real Captures/), and LibreOffice at the stand-in."""
    folder = Path(folder)
    SW.CAPTURES_FOLDER = folder
    SW.JOB_FILE, SW.RESULT_FILE = folder / ".calc_job.json", folder / ".calc_result.json"
    SW.LOG_FILE, SW.PROFILE, SW.JOB_LOCK = folder / "libreoffice.log", folder / ".libreoffice_profile", folder / ".calc_job.lock"
    SW.libreoffice = lambda: str(folder / "fake_libreoffice")

def calls(folder):
    """{tag: (start, end)} of every job the stand-in ran."""
    log = Path(folder) / "calls.log"
    lines = log.read_text().splitlines() if log.exists() else []
    return {tag: (float(a), float(b)) for tag, a, b in (line.split() for line in lines)}

if sys.argv[1:2] == ["worker"]:                      # one of the two writer processes
    use_folder(sys.argv[2])
    print(json.dumps({"tag": SW.run_job({"action": "append", "tag": sys.argv[3]})["tag"]}))
    sys.exit(0)

with tempfile.TemporaryDirectory() as tmp:
    fake = Path(tmp) / "fake_libreoffice"
    fake.write_text(FAKE_LIBREOFFICE)
    fake.chmod(0o755)
    # Two writers at once (the capture's Extract_Stats.py and the window's Sheet_Write.py --update)
    writers = [subprocess.Popen([sys.executable, __file__, "worker", tmp, tag], stdout=subprocess.PIPE, text=True)
               for tag in ("capture", "window")]
    try:
        outs = [w.communicate(timeout=60)[0] for w in writers]
    finally:
        for w in writers:
            w.kill()
            w.wait()
    assert all(w.returncode == 0 for w in writers), outs
    results = [json.loads(o.strip().splitlines()[-1]) for o in outs]
    assert [r["tag"] for r in results] == ["capture", "window"], results      # each its own result
    (a_start, a_end), (b_start, b_end) = sorted(calls(tmp).values())
    assert b_start >= a_end, f"the jobs overlapped: {a_start:.2f}-{a_end:.2f} and {b_start:.2f}-{b_end:.2f}"
    assert sum("Waiting for another workbook write" in o for o in outs) == 1, outs   # the second one said it waits

    use_folder(tmp)
    assert not SW.JOB_FILE.exists() and not SW.RESULT_FILE.exists()        # both jobs cleaned up after themselves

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
        assert set(calls(tmp)) == {"capture", "window"} and not SW.JOB_FILE.exists()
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
    assert SW.run_job({"action": "append", "tag": "next"})["tag"] == "next" and len(calls(tmp)) == 4
print("ok")
