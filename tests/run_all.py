#!/usr/bin/env python3
"""The one test runner. Each test is its own file tests/NN_name.test.py (a script: exit 0 = pass, exit 77 = skipped,
anything else = fail; a skipped test is one that needs real kept data that isn't there, see _helpers.skip).

    python3 tests/run_all.py            all tests -> "X Tests Pass X Fail X Skipped" + names of failed and skipped ones
    python3 tests/run_all.py <part>     only tests whose file name contains <part>, full output shown
Full log of the last run: tests/last_run.log
"""
import subprocess, sys
from pathlib import Path

import _helpers

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
part = sys.argv[1] if len(sys.argv) > 1 else None
files = sorted(p for p in HERE.glob("*.test.py") if part is None or part in p.name)
log, failed, skipped = [], [], []
for f in files:
    r = subprocess.run([sys.executable, str(f)], cwd=ROOT, capture_output=True, text=True)
    result = {0: "PASS", _helpers.SKIP_EXIT: "SKIP"}.get(r.returncode, "FAIL")
    out = f"=== {f.name}: {result}\n{r.stdout}{r.stderr}"
    log.append(out)
    if result == "FAIL":
        failed.append(f.name)
    elif result == "SKIP":
        skipped.append(f.name)
    if part:
        print(out)
(HERE / "last_run.log").write_text("\n".join(log))
print(f"{len(files) - len(failed) - len(skipped)} Tests Pass {len(failed)} Fail {len(skipped)} Skipped")
for n in failed:
    print("FAILED:", n)
for n in skipped:
    print("SKIPPED:", n)
sys.exit(1 if failed or not files else 0)          # skipped tests don't fail the run
