"""Extract_Stats.clean_up / work_due also clean a finished Mixtape match (not tracked: it never gets a `location`)."""
import json, os, sys, tempfile, time
from pathlib import Path

import _helpers
ROOT = _helpers.ROOT
sys.path.insert(0, str(ROOT))
_helpers.need_cv2(__file__)
import Extract_Stats as E

def make(captures, name, stats, age_minutes):
    """A match folder: stats.json (written `age_minutes` ago), match.json, a summary page, a screenshot, trails.json."""
    folder = captures / name
    folder.mkdir()
    stats = dict(stats, match=name, version=E.STATS_VERSION, summary={"file": "page_summary.jpg"})
    (folder / "stats.json").write_text(json.dumps(stats))
    for f in ("match.json", "page_summary.jpg", "0001_in_game.jpg", "trails.json"):
        (folder / f).write_text("x")
    then = time.time() - age_minutes * 60
    for f in folder.iterdir():
        os.utime(f, (then, then))
    return folder, stats

old = E.KEEP_FOR_MINUTES + 5
with tempfile.TemporaryDirectory() as tmp:
    E.CAPTURES_FOLDER = Path(tmp)
    (Path(tmp) / "full_games.json").write_text("{}")
    # (the newest match, "fresh", is still being played, so work_due only looks at the clean-ups)
    over = max(old, E.OVER_AFTER_MINUTES + 5)
    waiting, _ = make(Path(tmp), "2026-12-04_16-20-46", {"mode": "Control", "finished": True}, over)
    fresh, fresh_stats = make(Path(tmp), "2026-12-04_16-39-26", {"mode": "Gun Run", "finished": True}, 1)
    unfinished, unfinished_stats = make(Path(tmp), "2026-12-04_16-10-00", {"mode": "Team Deathmatch"}, over)
    assert E.work_due() == "clean up 2026-12-04_16-20-46", E.work_due()

    # Too fresh (KEEP_FOR_MINUTES) and not finished: nothing is deleted
    E.clean_up(fresh, fresh_stats)
    E.clean_up(unfinished, unfinished_stats)
    for folder in (fresh, unfinished):
        assert (folder / "0001_in_game.jpg").exists() and not (folder / ".cleaned").exists(), folder.name

    E.clean_up(waiting, json.loads((waiting / "stats.json").read_text()))
    assert not (waiting / "0001_in_game.jpg").exists(), "screenshot left"
    assert (waiting / ".cleaned").exists()
    for kept in ("stats.json", "match.json", "trails.json", "summary.jpg"):
        assert (waiting / kept).exists(), kept
    assert E.work_due() is None, E.work_due()
print("ok")
