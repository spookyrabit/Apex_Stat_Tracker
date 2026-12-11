"""Extract_Stats.banner_placement (what Stat_Capture reads while the SUMMARY tab is up, to save a replay clip) on the
newest real kept stats screens (Captures/<match>/summary.jpg): the placement stored in stats.json, so a win and every
top finish up to Stat_Capture.REPLAY_TOP is seen, and a worse one never is. RapidOCR, ~1 s a screen: run under a memory
cap. Skips when no kept match has a stats screen with a placement."""
import json, os, sys

import _helpers
sys.path.insert(0, str(_helpers.ROOT))
_helpers.need_cv2(__file__)
import cv2
import Extract_Stats as E
import Stat_Capture as S

EACH = 5      # newest screens that should save a clip, and newest that shouldn't

def stored_placement(folder):
    return (json.loads((folder / "stats.json").read_text()).get("summary") or {}).get("placement")

kept = [(f, stored_placement(f)) for f in _helpers.kept_matches("summary.jpg", newest=400)]
kept = [(f, p) for f, p in kept if p]
worth = [(f, p) for f, p in kept if S.should_save_replay(p)][:EACH]
not_worth = [(f, p) for f, p in kept if not S.should_save_replay(p)][:EACH]
if not (worth and not_worth):
    print("skipped: no kept stats screen with a placement in Captures/")
    sys.exit(0)
os.nice(15)
for folder, placement in worth + not_worth:
    read = E.banner_placement(cv2.imread(str(folder / "summary.jpg")))
    assert read == placement, f"{folder.name}: stats.json says #{placement}, the banner read {read}"
print(f"ok: {len(worth)} top finishes and {len(not_worth)} others")
