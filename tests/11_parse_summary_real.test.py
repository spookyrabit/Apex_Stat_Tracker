"""Extract_Stats.parse_summary on the newest kept stats screens (Captures/<match>/summary.jpg) reads the placement and the
number of cards that stats.json stored (Check_Reads.differences is the compare). RapidOCR: ~2 s a screen, run under a
memory cap. Skips when no kept match has a stats screen."""
import json, os, sys

import _helpers
sys.path.insert(0, str(_helpers.ROOT))
_helpers.need_cv2(__file__)
import cv2
import Check_Reads
import Extract_Stats as E

NEWEST = 10
COMPARED = ("summary", "placement", "cards")    # what Check_Reads.differences calls these (card names differ in OCR noise)

folders = [f for f in _helpers.kept_matches("summary.jpg", newest=NEWEST * 3)
           if json.loads((f / "stats.json").read_text()).get("summary")][:NEWEST]
if not folders:
    print("skipped: no kept stats screen in Captures/")
    sys.exit(0)
os.nice(15)
for folder in folders:
    stored = json.loads((folder / "stats.json").read_text())["summary"]
    now = E.parse_summary(cv2.imread(str(folder / "summary.jpg")))
    wrong = [d for d in Check_Reads.differences(stored, now) if d[0] in COMPARED]
    assert not wrong, f"{folder.name}: {wrong}"
print(f"ok: {len(folders)} stats screens")
