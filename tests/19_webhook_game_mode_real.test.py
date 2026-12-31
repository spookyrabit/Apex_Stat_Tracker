"""Game-mode webhooks on real kept matches: the live mode read (Live_Events.read_info, the legend select screens of a
match as they were recorded) gives the mode the stats say; a Ranked-only webhook fires in a Ranked game only, a
Trios-only one in Trios only, an any-mode one in both, and a game whose mode isn't read fires the any-mode one and the
Crown (not Ranked), no Ranked one; the read is kept for a restart.
Win presets (King look / badge rain / the Crown) checked the same way. The read runs in place (no thread). RapidOCR:
run under a memory cap. Skips when those matches aren't kept."""
import json, shutil, sys, tempfile, types
from datetime import datetime
from pathlib import Path

import _helpers
sys.path.insert(0, str(_helpers.ROOT))
_helpers.need_cv2(__file__)
import Extract_Stats as E
import Live_Events as L
import Webhooks as W

# the kept matches with their legend select pictures: Ranked, Trios, Wildcard, and a Mixtape game (Gun Run: nothing)
RANKED, TRIOS, WILDCARD, GUN_RUN = "2026-12-27_05-11-27", "2026-11-05_20-55-42", "2026-12-27_05-32-51", "2026-12-27_05-23-05"
folders = {m: _helpers.captures_folder() / m for m in (RANKED, TRIOS, WILDCARD, GUN_RUN)}
if not all((f / "match.json").is_file() and (f / "stats.json").is_file() for f in folders.values()):
    print("skipped: those real matches aren't kept in Captures/")
    sys.exit(0)

assert W.GAME_MODES == tuple(E.MODES), "the webhook modes are the ones Extract_Stats reads"
assert set(W.MIXTAPE_MODES) == set(E.KNOWN_MODES) - set(E.MODES)

class Now:                       # the read_info thread, run where it's started: the mode is known when asked
    def __init__(self, target, daemon=None, name=None):
        self.target = target
    def start(self):
        self.target()
    def is_alive(self):
        return False

L.threading = types.SimpleNamespace(Thread=Now)

class Calls:
    def __init__(self):
        self.calls = []
    def put(self, call):
        self.calls.append(call["name"])

tmp = Path(tempfile.mkdtemp())
data = W.load(tmp / "none")
data["gaze_url"] = "http://127.0.0.1:1"          # nothing is sent: the sender only records
W.add_preset(data, "win")
for key in ("ranked-king-look", "ranked-badge-rain"):
    W.add_preset(data, key)
data["webhooks"].append(W.new_hook("Any win", "win", "http://127.0.0.1:1/any", enabled=True))
for hook in data["webhooks"]:
    hook["enabled"] = True
W.save(data, tmp / "webhooks.json")
CROWN = ["Win: Crown", "Win: CHAMPION text", "Win: show the box"]
RANKED_ONES = ["Ranked win: King look", "Ranked win: badge rain"]

def match_at(name, drop_legend=False, jumped=True):
    """A recorded match as Live_Events sees it: its folder (links to its pictures), its events, in game."""
    real = folders[name]
    events = json.loads((real / "match.json").read_text())["events"]
    if drop_legend:
        events = [e for e in events if e.get("screen") != "legend_select" and e.get("event") != "pick_reveal"]
    folder = tmp / (name + ("-nolegend" if drop_legend else ""))
    folder.mkdir(exist_ok=True)
    for e in events:
        if e.get("file") and (real / e["file"]).is_file() and not (folder / e["file"]).exists():
            (folder / e["file"]).parent.mkdir(parents=True, exist_ok=True)
            (folder / e["file"]).symlink_to(real / e["file"])
    return types.SimpleNamespace(folder=folder, finished=False, events=events,
                                 jumped_at=datetime.now() if jumped else None)

def win_calls(name, drop_legend=False, jumped=True):
    """(the mode Live_Events read, the webhooks a win sets off), the stats screen's win for that match."""
    calls = Calls()
    dispatcher = W.Dispatcher(tmp / "webhooks.json", calls, say=lambda text: None)
    events = L.LiveEvents(dispatcher, reader=object())
    match = match_at(name, drop_legend, jumped)
    when = datetime.now()
    events.open(match, when)
    events.read_info(match)
    events.placement(match, 1, when)
    return events.info.get("mode", ""), sorted(calls.calls)

for name, want_mode in ((RANKED, "Ranked"), (TRIOS, "Trios"), (WILDCARD, "Wildcard")):
    stats_mode = json.loads((folders[name] / "stats.json").read_text()).get("mode")
    assert stats_mode == want_mode, (name, stats_mode)
    mode, got = win_calls(name)
    assert mode == want_mode, (name, mode)
    if want_mode == "Ranked":
        assert got == sorted(RANKED_ONES + ["Any win"]), got
    else:
        assert got == sorted(CROWN + ["Any win"]), got
    print(f"{want_mode} win: {got}")

mode, got = win_calls(TRIOS, drop_legend=True)              # legend select not there: mode unknown
assert mode == "" and got == sorted(CROWN + ["Any win"]), (mode, got)
print("unknown mode:", got)

# the capture restarted mid-match: what was read is taken back from the match's folder, nothing read again
again = L.LiveEvents(W.Dispatcher(tmp / "webhooks.json", Calls(), say=lambda text: None), reader=object())
again.open(match_at(RANKED), datetime.now())
assert again.info.get("mode") == "Ranked" and again.asked, again.info

mode, got = win_calls(GUN_RUN, jumped=False)                # Mixtape: its place calls nothing at all
assert got == [], got
print("mixtape:", got)

shutil.rmtree(tmp, ignore_errors=True)
print("ok")
