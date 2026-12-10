"""restart_capture.sh --after-match waits for a "<match>: <DONE>" line in capture.log: Sheet_Write.write_pending must
print one for a Mixtape match (it never gets written to the workbook)."""
import contextlib, io, json, re, sys, tempfile
from pathlib import Path

import _helpers
ROOT = _helpers.ROOT
sys.path.insert(0, str(ROOT))
_helpers.need_cv2(__file__)
import Sheet_Write
from Extract_Stats import UNTRACKED_MODES, tracked

done = re.search(r'^\s*DONE="(.*)"', (ROOT / "restart_capture.sh").read_text(), re.M).group(1)
assert 'grep -qE "  $MATCH: $DONE"' in (ROOT / "restart_capture.sh").read_text(), "first check doesn't use DONE"
assert '-E "  $MATCH: $DONE|' in (ROOT / "restart_capture.sh").read_text(), "tail -F check doesn't use DONE"

with tempfile.TemporaryDirectory() as tmp:
    Sheet_Write.CAPTURES_FOLDER = Path(tmp)
    Sheet_Write.PENDING_FLAG = Path(tmp) / ".pending"
    for mode in UNTRACKED_MODES:
        match = "2026-12-08_14-16-14"
        stats = {"match": match, "mode": mode, "summary": True}
        assert not tracked(stats), mode
        (Path(tmp) / match).mkdir(exist_ok=True)
        (Path(tmp) / match / "stats.json").write_text(json.dumps(stats))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            Sheet_Write.write_pending([stats])
        assert re.search(f"  {match}: {done}", out.getvalue()), (mode, out.getvalue(), done)
print("ok")
