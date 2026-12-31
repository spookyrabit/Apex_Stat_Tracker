"""Movement.py on the newest real kept matches (Captures/*/trails.json): match_movement is called directly (for_matches
drops a match whose numbers throw, so a break would only make them vanish from the Latest Match tab), never throws,
gives numbers for every match on a map with a scale, and they fit the map: glide, dropship distance and every distance
between squadmates at most the map's diagonal, distances on foot and seconds not negative, shares between 0 and 1;
ship_time is None or 0..SHIP_MOST s. for_matches then returns every one of them with the same numbers, and again from
its cache (pointed at a temp folder: the real Captures/.notes/movement.json isn't touched). Skips with no kept trails."""
import atexit, json, math, shutil, sys, tempfile
from pathlib import Path

import _helpers
sys.path.insert(0, str(_helpers.ROOT))
_helpers.need_cv2(__file__)
import Movement as M

NEWEST = 20

folders = _helpers.kept_matches("trails.json", newest=NEWEST)
if not folders:
    _helpers.skip("no kept match with a trails.json in Captures/")
captures = _helpers.captures_folder()
M.CAPTURES = captures
M.MAPS = captures.parent / "Maps"                   # the learned px_per_m (info.json) lives beside the real data
tmp = Path(tempfile.mkdtemp())
atexit.register(shutil.rmtree, tmp, True)           # gone on a failed check too
M.CACHE = tmp / "movement.json"


def check_distance(folder, what, value, most):
    if value is not None:
        assert math.isfinite(value) and 0 <= value <= most, f"{folder.name}: {what} {value:.0f} m (map diagonal {most:.0f} m)"


def check_share(folder, what, value):
    if value is not None:
        assert 0 <= value <= 1, f"{folder.name}: {what} {value}"


direct, scaled = {}, 0
for folder in folders:
    data = json.loads((folder / "trails.json").read_text())
    try:
        m = M.match_movement(data)
    except Exception as e:
        raise AssertionError(f"{folder.name}: match_movement threw {e!r}") from e
    events = json.loads((folder / "match.json").read_text()).get("events") or [] if (folder / "match.json").exists() else []
    m["ship_s"] = M.ship_time(data, events)
    assert m["ship_s"] is None or 0 <= m["ship_s"] <= M.SHIP_MOST, f"{folder.name}: ship_s {m['ship_s']}"
    direct[folder.name] = m
    scale = M.map_scale(data.get("map"))
    me = any(p.get("is_me") and p.get("points") for p in data.get("players") or [])
    if not (scale and me):
        continue                                        # nothing can be worked out: every number stays None
    scaled += 1
    width, height = (data.get("reference_size") or [1030, 1030])[:2]
    diagonal = math.hypot(width, height) / scale
    assert m["walked"] is not None and m["moving"] is not None, f"{folder.name}: a map with a scale and your trail, no numbers"
    for key in ("glide", "ship_m", "spread", "death_gap"):
        check_distance(folder, key, m[key], diagonal)
    for player in m["players"]:
        assert player["walked"] >= 0 and player["moving"] >= 0, (folder.name, player["name"], player["walked"], player["moving"])
        assert player["pace"] is None or player["pace"] >= 0, (folder.name, player["name"], player["pace"])
        check_distance(folder, f"{player['name']} spread", player["spread"], diagonal)
        check_distance(folder, f"{player['name']} gap_me", player.get("gap_me"), diagonal)
        for key in ("together", "alone", "near_me"):
            check_share(folder, f"{player['name']} {key}", player.get(key))
    assert m["players"][0]["is_me"], f"{folder.name}: your own numbers aren't first"
    for key in ("together", "alone"):
        check_share(folder, key, m[key])
    assert m["last_up"] in (None, True, False), (folder.name, m["last_up"])

names = [f.name for f in folders]
worked = M.for_matches(names)
assert set(worked) == set(names), f"for_matches dropped {sorted(set(names) - set(worked))}"
assert worked == direct, [n for n in names if worked[n] != direct[n]]
assert M.CACHE.is_file(), "for_matches wrote no cache"
again = M.for_matches(names)                        # every one from the cache now (trails.json unchanged)
assert again == direct, [n for n in names if again[n] != direct[n]]
cached = json.loads(M.CACHE.read_text())
assert cached["version"] == M.VERSION and set(names) <= set(cached), sorted(set(names) - set(cached))
print(f"ok: {len(folders)} matches ({scaled} on a map with a scale), cache round-trips")
