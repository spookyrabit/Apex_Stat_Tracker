"""Extract_Stats.build_rows on the newest real kept matches (Captures/*/stats.json): the Past Games row is as long as
SHEET_HEADER, every Sheet_Write.GAME_CELLS index is inside it (and is its column letter's number), every squad row has
every SQUAD_HEADER column, SQUAD_KINDS names only real columns, and Sheet_Write.match_job builds a job from each.
Skips when there is no kept match."""
import json, sys

import _helpers
sys.path.insert(0, str(_helpers.ROOT))
_helpers.need_cv2(__file__)
import Extract_Stats as E
import Sheet_Write as SW

NEWEST = 30

def column_number(letters):
    """Sheet column letters -> 0-based index (A = 0, AA = 26)."""
    n = 0
    for c in letters:
        n = n * 26 + ord(c) - 64
    return n - 1

# What needs no match: the column mapping itself
for col, (i, kind) in SW.GAME_CELLS.items():
    assert 0 <= i < len(E.SHEET_HEADER), f"GAME_CELLS {col}: index {i} is outside build_rows' row ({len(E.SHEET_HEADER)})"
    assert column_number(col) == i, f"GAME_CELLS {col} reads row[{i}], but column {col} is number {column_number(col)}"
assert not set(SW.SQUAD_KINDS) - set(E.SQUAD_HEADER), f"SQUAD_KINDS names no such column: {set(SW.SQUAD_KINDS) - set(E.SQUAD_HEADER)}"
assert not set(SW.ALWAYS_SET) - set(SW.GAME_CELLS), "ALWAYS_SET names a column GAME_CELLS doesn't write"
assert not set(SW.GAME_HEADERS) - set(SW.GAME_CELLS), "GAME_HEADERS names a column GAME_CELLS doesn't write"

folders = _helpers.kept_matches(newest=NEWEST)
if not folders:
    print("skipped: no kept match in Captures/")
    sys.exit(0)
E.CAPTURES_FOLDER = _helpers.captures_folder()        # fixes.json of the real matches count, as when they're written
jobs = 0
for folder in folders:
    stats = json.loads((folder / "stats.json").read_text())
    row, squad_rows = E.build_rows(stats)
    assert len(row) == len(E.SHEET_HEADER), (folder.name, len(row), len(E.SHEET_HEADER))
    assert max(i for i, _ in SW.GAME_CELLS.values()) < len(row), folder.name
    for r in squad_rows:
        assert set(r) == set(E.SQUAD_HEADER), (folder.name, set(r) ^ set(E.SQUAD_HEADER))
    job = SW.match_job(stats)
    if job:
        jobs += 1
        assert {c[0] for c in job["cells"]} <= set(SW.GAME_CELLS) | {"K"}, folder.name
        assert all(len(cells) == len(E.SQUAD_HEADER) for cells in job["squad_rows"]), folder.name
        assert job["placement"] == row[0] and job["damage"] == row[8], folder.name
print(f"ok: {len(folders)} matches ({jobs} with a workbook job)")
