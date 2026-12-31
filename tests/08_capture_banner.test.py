"""Control_Panel's capture banner (Latest Match tab): which capture.log lines mean "waiting for OBS", what the bar says for
each service state, and the background CaptureWatch that finds both."""
import sys, tempfile
from pathlib import Path

import _helpers
ROOT = _helpers.ROOT
sys.path.insert(0, str(ROOT))
_helpers.need_cv2(__file__)
import Control_Panel as C
import Capture_Tab   # CaptureWatch looks these up where it lives
import Capture_Tab   # CaptureWatch looks these up where it lives

# The markers are what Stat_Capture.py prints
source = (ROOT / "Stat_Capture.py").read_text()
for marker in (*C.OBS_LOST, C.OBS_BACK):
    assert f'print(f"{marker}' in source, f"Stat_Capture.py no longer prints {marker!r}"

waiting = "Waiting for OBS WebSocket at localhost:4455 (ConnectionError: OBSSDKTimeoutError: Timeout while trying to send the request)"
lost = "Lost OBS (ConnectionError: OBSSDKTimeoutError: Timeout while trying to send the request); reconnecting..."
back = "Connected to OBS, watching source 'Capture Card'"
busy = ["[14:35:20] Nothing new for a while: clean up 2026-12-08_14-04-10", "[14:35:20] Reading stats -> Extract_Stats.py"]
assert C.waiting_for_obs([]) is False
assert C.waiting_for_obs([back, "[14:09:12] post_game"]) is False
assert C.waiting_for_obs([waiting]) is True
assert C.waiting_for_obs([back, lost]) is True
assert C.waiting_for_obs([back, lost] + busy) is True, "reading finished matches while waiting isn't OBS being back"
assert C.waiting_for_obs([back, lost, waiting, back] + busy) is False
assert C.waiting_for_obs(["Stopped."]) is False

# The bar: nothing while recording (or before the first look), red / amber otherwise
assert C.capture_problem("active", False) is None
assert C.capture_problem("checking", False) is None
text, colour = C.capture_problem("active", True)
assert "OBS" in text and colour == C.ALERT_RED
text, colour = C.capture_problem("inactive", False)
assert "stopped" in text and colour == C.ALERT_RED
assert "crashed" in C.capture_problem("failed", False)[0]
assert C.capture_problem("activating", False)[1] == C.ALERT_AMBER
assert "unknown" in C.capture_problem("unknown", False)[0]

# log_tail: only the end of a long log; nothing for a missing file
with tempfile.TemporaryDirectory() as tmp:
    log = Path(tmp) / "capture.log"
    log.write_text("\n".join([lost] + ["[14:00:00] map"] * 200 + [back]) + "\n")
    tail = C.log_tail(log, size=200)
    assert tail[-1] == back and lost not in tail and len(tail) < 20, tail
    assert C.log_tail(log)[0] == lost
    assert C.log_tail(Path(tmp) / "nothing.log") == []

    # CaptureWatch.look: the service's state and the log decide, one look at a time (no thread)
    states = {C.SERVICE: "active", C.RESTART_LATER: "inactive"}
    Capture_Tab.unit_state = lambda unit: states[unit]
    Capture_Tab.LOG = log
    log.write_text("\n".join([back, lost] + busy) + "\n")
    watch = C.CaptureWatch(start=False)
    assert watch.state == "checking" and C.capture_problem(watch.state, watch.obs_waiting) is None
    watch.look()
    assert (watch.state, watch.restart_queued, watch.obs_waiting) == ("active", False, True)
    states[C.SERVICE], states[C.RESTART_LATER] = "inactive", "active"
    watch.look()
    assert (watch.state, watch.restart_queued, watch.obs_waiting) == ("inactive", True, False), "log says nothing while stopped"
    log.write_text("\n".join([lost, back]) + "\n")
    states[C.SERVICE] = "active"
    watch.look()
    assert watch.obs_waiting is False
print("ok")
