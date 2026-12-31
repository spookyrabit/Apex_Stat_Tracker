"""Live_Events on the real kept full games (Captures/full_games.json keeps every screenshot): their squad panel crops
(every 5 s) and full frames (every 45 s) replayed through the detector with webhook presets on, sent to a local
receiver (port 0). Kills and assists fired = the stats screen's; knocks and deaths = what the screenshots show (looked
at by eye); each frame seen twice and the capture restarting every few frames fire the same events; squads left only
drops, and its last drop fired is what the HUD crops (Map_Locate.read_squads_left) show then. Only reads Captures/.
RapidOCR, ~1 min: run under a memory cap. Skips when none of those matches is kept."""
import json, os, sys, tempfile, threading, types
from collections import Counter
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import _helpers
sys.path.insert(0, str(_helpers.ROOT))
_helpers.need_cv2(__file__)
import cv2
import numpy as np
import Live_Events as L
import Map_Locate
import Webhooks as W
from Extract_Stats import is_me
from Screen_Detection import load_config

# match -> (times knocked, deaths seen on its squad crops)
SEEN = {"2026-11-05_20-55-42": (1, 1), "2026-11-05_23-30-49": (0, 0), "2026-11-06_22-06-23": (4, 2)}

kept = [f for f in (_helpers.captures_folder() / m for m in SEEN) if (f / "squad").is_dir() and (f / "full").is_dir()]
if not kept:
    print("skipped: none of the full games is kept in Captures/")
    sys.exit(0)
os.nice(15)
cv2.setNumThreads(2)
got = []

class Receiver(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        got.append(json.loads(self.rfile.read(length)) if length else {})
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()
    def log_message(self, *a):
        pass

server = ThreadingHTTPServer(("127.0.0.1", 0), Receiver)
threading.Thread(target=server.serve_forever, daemon=True).start()
tmp = Path(tempfile.mkdtemp())
data = W.load(tmp / "none")
data["gaze_url"] = f"http://127.0.0.1:{server.server_address[1]}"
for preset in ("kill-surprise", "death-x-eyes", "knocked-crack"):
    W.add_preset(data, preset)
data["webhooks"].append(W.new_hook("Squads", "squads_left", data["gaze_url"] + "/squads",
                                   '{"squads_left": "{squads_left}"}'))
for hook in data["webhooks"]:
    hook["enabled"] = True
W.save(data, tmp / "webhooks.json")
squad_box = load_config()["crops"]["squad"]["box"]
reader = L.HudReader()

class Recording(W.Dispatcher):
    def emit(self, events, info=None):
        self.seen += [e["event"] for e in events]
        self.kill_moments += any(e["event"] == "kill" for e in events)
        self.squads += [(e["squads_left"], self.now) for e in events if e["event"] == "squads_left"]
        super().emit(events, info)

def replay(folder, state, sender, times=1, restart_every=None):
    """The events fired going through a match's kept frames. `times`: each frame seen that often;
    `restart_every`: a new detector (as after a capture restart) every that many frames, which sees the last one again."""
    match = json.loads((folder / "match.json").read_text())
    frames = sorted((e["time"], e["event"], e["screen"], e["file"]) for e in match["events"]
                    if e["event"] in ("squad", "full") and (folder / e.get("file", "-")).is_file())
    dispatcher = Recording(tmp / "webhooks.json", sender, say=lambda text: None)
    dispatcher.seen, dispatcher.kill_moments, dispatcher.squads = [], 0, []
    events = L.LiveEvents(dispatcher, reader)
    seen_match = types.SimpleNamespace(folder=state, finished=False, events=match["events"], jumped_at=None)
    if restart_every:
        frames = [f for i, f in enumerate(frames) for _ in range(2 if i and i % restart_every == 0 else 1)]
    last = None
    for i, frame in enumerate(frames):
        time, kind, screen, file = frame
        if restart_every and frame == last:
            events = L.LiveEvents(dispatcher, reader)
        last = frame
        when = dispatcher.now = datetime.fromisoformat(time)
        image = cv2.imread(str(folder / file))
        if kind == "squad":
            full = np.zeros((1080, 1920, 3), np.uint8)
            x, y = squad_box[:2]
            full[y:y + image.shape[0], x:x + image.shape[1]] = image
            image = full
        if seen_match.jumped_at is None and screen == "in_game":
            seen_match.jumped_at = when
        screen = "spectate" if screen == "after_squad" else screen
        for _ in range(times):
            events.look(lambda: image, when, screen, seen_match)
            if events.confirm:                  # the second read of a changed counter, grabbed straight away
                events.look(lambda: image, when, screen, seen_match)
    events.match_over(seen_match, when)
    events.match_over(seen_match, when)
    return Counter(dispatcher.seen), dispatcher.kill_moments, dispatcher.squads

for folder in kept:
    stats = json.loads((folder / "stats.json").read_text())
    mine = next(p for p in stats["summary"]["players"] if is_me(p["name"]))
    state = tmp / folder.name
    state.mkdir()
    sender = W.Sender(size=1000, say=lambda text: None)
    del got[:]
    fired, kill_moments, squads = replay(folder, state, sender)
    sender.queue.join()
    knocked, deaths = SEEN[folder.name]
    want = {"kill": mine["kills"], "assist": mine["assists"], "knocked": knocked, "death": deaths,
            "match_start": 1, "match_end": 1}
    assert {k: fired[k] for k in want} == want, f"{folder.name}: fired {dict(fired)}, expected {want}"
    filters = Counter(b["filter"] for b in got if "filter" in b)
    # (two kills seen on one frame ask for the same timed filter: one call, Webhooks.merge_timed)
    assert filters == +Counter({"Surprise !!": kill_moments, "X eyes": deaths, "Screen crack": knocked}), filters
    numbers = [n for n, _ in squads]
    assert numbers, f"{folder.name}: no squads left read"                    # (its full frames show it)
    assert numbers == sorted(set(numbers), reverse=True) and all(1 <= n <= L.SQUADS_MOST for n in numbers), numbers
    assert [b["squads_left"] for b in got if "squads_left" in b] == [str(n) for n in numbers]
    events = json.loads((folder / "match.json").read_text())["events"]
    last, when = squads[-1]
    before = Map_Locate.read_squads_left(folder, events, when)
    after = Map_Locate.read_squads_left(folder, events, when + timedelta(seconds=5))       # (HUD crops: every 5 s)
    assert before is None or after is None or after <= last <= before, (folder.name, before, last, after)
    restarted = tmp / (folder.name + "-restarted")
    restarted.mkdir()
    again, _, again_squads = replay(folder, restarted, sender, times=2, restart_every=10)
    assert again_squads == squads, (again_squads, squads)
    assert again == fired, f"{folder.name}: with restarts and frames seen twice {dict(again)}, without {dict(fired)}"
    print(f"ok {folder.name}: {dict(fired)}, squads left {numbers}")
server.shutdown()
