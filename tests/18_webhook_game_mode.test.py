"""Webhooks limited to game modes: a rule fires only in a game whose mode is picked (a Ranked one never while unknown;
"Not Ranked" in every other game, unknown ones too, never Mixtape's), no rule on match_start,
any-mode webhooks and an old webhooks.json unchanged, the rule's text in the list, the win presets split (the Crown
not in Ranked, the Ranked presets only in Ranked), mode rules asking for the mode to be read. No cv2."""
import json, sys, tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import Webhooks as W

URL = "http://127.0.0.1:1"          # never called: the sender here only records
tmp = Path(tempfile.mkdtemp())

class Recorder:
    def __init__(self):
        self.calls = []
    def put(self, call):
        self.calls.append(call)

def fired(data, event, mode):
    """Names of the webhooks an event sets off in this game mode ("" = not known)."""
    path = tmp / "webhooks.json"
    W.save(data, path)
    rec = Recorder()
    W.Dispatcher(path, rec, say=lambda text: None).emit([event], {"mode": mode, "match": "m"})
    return sorted(c["name"] for c in rec.calls)

# the modes offered, and what a rule accepts
assert W.GAME_MODES == ("Ranked", "Trios", "Duos", "Wildcard", "Bot Royale")
assert all(W.check(W.new_hook("x", "win", URL, modes=[m])) is None for m in W.GAME_MODES)
assert W.check(W.new_hook("x", "win", URL, modes=["Ranked", "Trios"])) is None
for bad in (["Mixtape"], ["Control"], ["Gun Run"], ["ranked"], "Ranked", [3]):
    assert W.check(W.new_hook("x", "win", URL, modes=bad)), bad

# fits_mode: a rule needs the mode known and in its list; no rule is any game (also a mode never read)
ranked = W.new_hook("r", "win", URL, modes=["Ranked"])
assert W.fits_mode(ranked, "Ranked") and not W.fits_mode(ranked, "Trios") and not W.fits_mode(ranked, "")
assert W.fits_mode(W.new_hook("a", "win", URL), "") and W.fits_mode(W.new_hook("a", "win", URL), "Trios")

# "Not Ranked": every game not read as Ranked, also a new or unread mode; never Mixtape's
other = W.new_hook("n", "win", URL, modes=[W.NOT_RANKED])
assert W.check(other) is None and W.rule(other) == "Win · Not Ranked"
for mode in ("", "Trios", "Duos", "Wildcard", "Bot Royale", "Some New Ltm"):
    assert W.fits_mode(other, mode) and not W.fits_mode(ranked, mode), mode
for mode in ("Ranked", *W.MIXTAPE_MODES):
    assert not W.fits_mode(other, mode), mode

# match_start comes before the mode is read: no rule there
assert W.check(W.new_hook("s", "match_start", URL)) is None
for m in W.MODE_CHOICES:
    assert W.check(W.new_hook("s", "match_start", URL, modes=[m])), m
assert W.rule({"event": "win", "modes": "Ranked"}) == "Win · Ranked"

# an old webhooks.json (no "modes" key) loads unchanged and fires in any game, mode known or not
old = {"gaze_url": URL, "gaze_token": "", "webhooks": [
    {"name": "old", "enabled": True, "event": "win", "condition": "", "method": "POST", "url": URL + "/x",
     "headers": {}, "body": "{kills}", "cooldown": 0}]}
(tmp / "old.json").write_text(json.dumps(old))
assert W.check(old["webhooks"][0]) is None
for mode in ("", "Ranked", "Trios"):
    rec = Recorder()
    W.Dispatcher(tmp / "old.json", rec, say=lambda text: None).emit([{"event": "win", "placement": 1}], {"mode": mode})
    assert [c["name"] for c in rec.calls] == ["old"], mode

# the rule in a switched-on webhook: fires in its modes only, never while the mode is unknown
data = W.load(tmp / "none")
data["gaze_url"] = URL
data["webhooks"] = [
    W.new_hook("Win · Ranked", "win", URL + "/r", enabled=True, modes=["Ranked"]),
    W.new_hook("Win · two", "win", URL + "/t", enabled=True, modes=["Trios", "Duos"]),
    W.new_hook("Win · any", "win", URL + "/a", enabled=True),
    W.new_hook("Win · off", "win", URL + "/o", enabled=False, modes=["Trios"]),
]
assert fired(data, {"event": "win", "placement": 1}, "Ranked") == ["Win · Ranked", "Win · any"]
assert fired(data, {"event": "win", "placement": 1}, "Trios") == ["Win · any", "Win · two"]
assert fired(data, {"event": "win", "placement": 1}, "Duos") == ["Win · any", "Win · two"]
assert fired(data, {"event": "win", "placement": 1}, "") == ["Win · any"]
assert fired(data, {"event": "win", "placement": 1}, "Wildcard") == ["Win · any"]
W.save(data, tmp / "webhooks.json")
disp = W.Dispatcher(tmp / "webhooks.json", Recorder(), say=lambda t: None)
assert disp.active() and disp.mode_rules()
data["webhooks"] = [h for h in data["webhooks"] if not h.get("modes")]
W.save(data, tmp / "webhooks.json")
disp = W.Dispatcher(tmp / "webhooks.json", Recorder(), say=lambda t: None)
assert disp.active() and not disp.mode_rules()

# the list's text: "Win · Ranked", a plain event for any game
assert W.rule(ranked) == "Win · Ranked" and W.rule(W.new_hook("m", "match_start", URL)) == "Match start"
assert W.rule(W.new_hook("t", "win", URL, modes=["Trios", "Duos"])) == "Win · Trios, Duos"

# the presets: the Crown's win for every mode but Ranked; the two Ranked presets only in Ranked
presets = W.presets(URL)
win = presets["win"][1]
assert [h["name"] for h in win] == ["Win: Crown", "Win: CHAMPION text", "Win: show the box"]
assert all(h["modes"] == [W.NOT_RANKED] for h in win), [h["modes"] for h in win]
king = presets["ranked-king-look"][1]
badges = presets["ranked-badge-rain"][1]
assert [(h["name"], h["event"], h["modes"]) for h in king] == [("Ranked win: King look", "win", ["Ranked"])]
assert [(h["name"], h["event"], h["modes"]) for h in badges] == [("Ranked win: badge rain", "win", ["Ranked"])]
assert json.loads(king[0]["body"]) == {"filter": "King look", "duration": 60}
assert json.loads(badges[0]["body"]) == {"filter": "Picture rain", "duration": 20}
for key in ("ranked-king-look", "ranked-badge-rain"):
    assert all(W.check(h) is None and not h["enabled"] for h in presets[key][1]), key
# every preset still adds switched off, and only once
data = W.load(tmp / "none")
data["gaze_url"] = URL
assert W.add_preset(data, "ranked-king-look") == ["Ranked win: King look"]
assert W.add_preset(data, "ranked-king-look") == []
print("ok")
