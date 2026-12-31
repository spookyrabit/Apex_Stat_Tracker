"""
Put finished matches into the LibreOffice workbook (local, offline).

One workbook per season ("Apex Game Data S<n>.ods", see Seasons.py): each match goes into the workbook of
the season it was played in. The first match of a new season makes its workbook (a copy of the last one
with the games taken out) once its start is in Seasons.SEASON_STARTS.

Each match goes into the next empty row of "Past Games" (only the data cells; the formula columns
are left to the workbook), and every player on the squad goes into "Squad Stats". LibreOffice
itself does the editing (see Calc_Macro.py), so dashboards and charts you build are never touched.

If the workbook is open in Calc, nothing is written (that would fight with your edits); the
matches wait and go in automatically once you close it. A match is only added once
(Captures/<match>/sheet.json remembers its row), and a match you typed in by hand is skipped.

Usage:
    python Sheet_Write.py                # add any matches that aren't in the workbook yet
    python Sheet_Write.py --convert      # one-time: build the .ods from the Google Sheets .xlsx
    python Sheet_Write.py --new-season   # make the newest season's workbook now (else the first match does)
"""
import argparse
import contextlib
import fcntl
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import Seasons

# ---------------------------
# CONFIGURATION
# ---------------------------

HERE = Path(__file__).parent
CONVERT_SEASON = 30            # --convert built this season's workbook from its Google Sheets export
GOOGLE_EXPORT = Seasons.PAST_SEASONS / f"Apex Game Data S{CONVERT_SEASON}.xlsx"
CAPTURES_FOLDER = HERE / "Captures"
# Matches waiting: for a workbook to be closed (their names inside, one a line), or after a failed write for the next
# try (JSON, see note_failure)
PENDING_FLAG = CAPTURES_FOLDER / ".sheet_pending"
JOB_FILE = CAPTURES_FOLDER / ".calc_job.json"
RESULT_FILE = CAPTURES_FOLDER / ".calc_result.json"
# Only one job at a time: the capture's Extract_Stats.py and the window (Sheet_Write.py --update, the Capture tab's
# buttons) share JOB_FILE, RESULT_FILE and PROFILE, so a second job waits for the first (flock on this file)
JOB_LOCK = CAPTURES_FOLDER / ".calc_job.lock"
LOG_FILE = CAPTURES_FOLDER / "libreoffice.log"
MACRO_SOURCE = HERE / "Calc_Macro.py"
# A private LibreOffice profile for the background jobs, so they never share (or get handed to)
# the LibreOffice you have open yourself
PROFILE = CAPTURES_FOLDER / ".libreoffice_profile"
MACRO_NAME = "apex_stats.py"
JOB_TIMEOUT = 300              # seconds
LOCK_WAIT = 2 * JOB_TIMEOUT + 60   # seconds a job waits for another one to finish (it can take 2 x JOB_TIMEOUT)
# After a failed write (LibreOffice missing, macro error, timeout) the next tries wait this long: 1, 5, 15 min, then hourly
RETRY_AFTER = (60, 300, 900, 3600)  # seconds
# A Calc lock file (.~lock.<book>#) is stale, a leftover of a crashed or killed Calc, when no LibreOffice process
# is running and it is older than this
STALE_LOCK_AGE = 600           # seconds
CALC_PROCESSES = ("soffice", "soffice.bin", "oosplash")   # process names (/proc/<pid>/comm) of a running LibreOffice

KEEP_SHEETS = ["Past Games", "Ranked RP Info", "Ring Info", "Legend Classes", "Gun Data", "Worlds Edge",
               "E-District", "Olympus", "Storm Point", "Broken Moon", "Kings Canyon", "Copy of Map"]
# How each Squad Stats column is stored (s text, n number, d date-time, t duration, p percent)
SQUAD_KINDS = {"Time": "d", "Placement": "n", "Squad Kills": "n", "Entry": "n", "Dropship Heading": "n",
               "Flight Path": "n", "Survey Scans": "n", "Slot": "n", "Kills": "n", "Assists": "n", "Knocks": "n", "Damage": "n",
               "Damage %": "p", "Survival Time": "t", "Revives": "n", "Respawns": "n"}

# Past Games cells this writes: column -> (index in Extract_Stats' row, kind). Death Zone, POI,
# Contested etc. aren't listed, so whatever you type there is never overwritten.
GAME_CELLS = {"A": (0, "n"), "B": (1, "n"), "C": (2, "n"), "D": (3, "n"), "E": (4, "n"), "F": (5, "t"),
              "G": (6, "n"), "H": (7, "n"), "I": (8, "n"), "J": (9, "s"), "L": (11, "p"), "O": (14, "s"),
              "P": (15, "s"), "Q": (16, "s"), "R": (17, "s"), "S": (18, "s"), "T": (19, "n"),
              "W": (22, "s"), "X": (23, "n"), "Y": (24, "n"), "AA": (26, "s"), "AI": (34, "n"),
              # Worked out from the minimap / kill feed; only filled if you haven't typed something there
              "M": (12, "s?"), "U": (20, "s?"), "V": (21, "s?")}
ALWAYS_SET = {"T"}             # blank Entery matters to the RP formulas, so clear it when there's none
# Headers for Past Games columns the scripts added: written in row 1 only if that cell is empty
GAME_HEADERS = {"W": "Rank Distribution", "X": "Lobby Position", "AI": "Real RP"}

# ---------------------------
# LIBREOFFICE
# ---------------------------

def libreoffice():
    return shutil.which("libreoffice") or shutil.which("soffice") or "/snap/bin/libreoffice"

def install_macro():
    folder = PROFILE / "user/Scripts/python"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / MACRO_NAME
    source = MACRO_SOURCE.read_text().replace("@JOB_FILE@", str(JOB_FILE))
    if not target.exists() or target.read_text() != source:
        target.write_text(source)

def lock_file(path):
    return path.parent / f".~lock.{path.name}#"

def calc_running():
    """Names of every running process (a fake list stands in for it in the tests)."""
    names = []
    for comm in Path("/proc").glob("[0-9]*/comm"):
        try:
            names.append(comm.read_text().strip())
        except OSError:
            pass                                    # the process ended meanwhile
    return names

def stale_lock(lock, running=None, now=None):
    """True when `lock` (an existing lock file) was left behind by a crashed or killed Calc: no LibreOffice
    process is running (`running`: process names, default the real ones) and the lock is STALE_LOCK_AGE old."""
    if any(name in CALC_PROCESSES for name in (calc_running() if running is None else running)):
        return False
    age = (time.time() if now is None else now) - lock.stat().st_mtime
    return age >= STALE_LOCK_AGE

def open_in_calc(book, running=None, now=None):
    """The workbook is open in Calc: its lock file exists. A stale lock (see stale_lock) doesn't count: it is
    logged and removed, so a crashed Calc never blocks the writes for good."""
    lock = lock_file(book)
    try:
        if not stale_lock(lock, running, now):
            return True
        print(f"  {lock.name}: stale lock (no LibreOffice running, {STALE_LOCK_AGE // 60}+ min old), removed")
        lock.unlink(missing_ok=True)
    except FileNotFoundError:                       # no lock (or Calc just closed it)
        pass
    return False

def workbook_of(match):
    """The workbook a match (Captures folder name) belongs in: its season's."""
    return Seasons.workbook(Seasons.season_of_match(match))

def by_workbook(items, match=lambda item: item["match"]):
    """{workbook: [items]} for items naming a match."""
    out = defaultdict(list)
    for item in items:
        out[workbook_of(match(item))].append(item)
    return out

def check_closed(books):
    open_ones = [b.name for b in books if open_in_calc(b)]
    if open_ones:
        sys.exit(f"Close {', '.join(open_ones)} in Calc first")

def read_pending():
    """What PENDING_FLAG says: {"waiting": [workbook names], and after a failed write "failures": tries in a row,
    "failed_at": time.time() of the last one, "error": its text}. None when nothing waits."""
    try:
        text = PENDING_FLAG.read_text()
    except FileNotFoundError:
        return None
    if text.startswith("{"):
        try:
            return json.loads(text)
        except ValueError:
            pass                                    # half written: treat it as a failure with no back-off
        return {"waiting": [], "failures": 1, "failed_at": 0, "error": ""}
    return {"waiting": [name for name in text.splitlines() if name]}

def retry_wait(failures):
    """Seconds to wait after this many failed writes in a row (RETRY_AFTER)."""
    return RETRY_AFTER[min(max(failures, 1), len(RETRY_AFTER)) - 1] if failures else 0

def note_failure(error, now=None):
    """Remember a failed workbook write in PENDING_FLAG, so the capture tries again later (RETRY_AFTER) instead of
    every minute. Returns (new, wait): whether `error` differs from the last failure's (worth logging), and seconds
    to the next try."""
    now = time.time() if now is None else now
    pending = read_pending() or {"waiting": []}
    new = pending.get("error") != error
    failures = pending.get("failures", 0) + 1
    PENDING_FLAG.write_text(json.dumps({"waiting": pending.get("waiting", []), "failures": failures,
                                        "failed_at": now, "error": error}))
    return new, retry_wait(failures)

def pending_ready(now=None):
    """Matches are waiting, none of the workbooks they wait for is open in Calc any more, and after a failed write
    its back-off (RETRY_AFTER) has passed."""
    pending = read_pending()
    if pending is None:
        return False
    if pending.get("failures"):
        now = time.time() if now is None else now
        if now - pending.get("failed_at", 0) < retry_wait(pending["failures"]):
            return False
    return not any(open_in_calc(HERE / name) for name in pending.get("waiting", []))

@contextlib.contextmanager
def job_lock(wait=None):
    """Hold JOB_LOCK, so only one process at a time uses JOB_FILE / RESULT_FILE / PROFILE. Waits up to `wait`
    seconds (default LOCK_WAIT) for a job that is running, then raises TimeoutError. The lock goes with the
    process, so a killed job never leaves it held."""
    wait = LOCK_WAIT if wait is None else wait
    JOB_LOCK.parent.mkdir(parents=True, exist_ok=True)
    with open(JOB_LOCK, "a") as f:
        deadline = time.monotonic() + wait
        said = False
        while True:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"another workbook write was still running after {wait:.0f} s; try again later")
                if not said:
                    print("  Waiting for another workbook write to finish…", flush=True)
                    said = True
                time.sleep(0.25)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)

def run_job(job):
    """Hand a job to the macro in a headless LibreOffice and wait for its result. One job at a time (job_lock):
    a second one waits for the first instead of taking over its job and result files."""
    with job_lock():
        return _run_job(job)

def stop_office(office):
    """Kill a headless LibreOffice this script started (`office`: its Popen) and everything in its process group,
    so a hung job doesn't keep PROFILE locked for the next one."""
    try:
        os.killpg(office.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass                                        # already gone
    office.wait()

def _run_job(job):
    install_macro()
    job["result"] = str(RESULT_FILE)
    job["log"] = str(LOG_FILE)
    job.setdefault("headers", GAME_HEADERS)
    RESULT_FILE.unlink(missing_ok=True)
    with open(JOB_FILE, "w") as f:
        json.dump(job, f)
    url = f"vnd.sun.star.script:{MACRO_NAME}$run_job?language=Python&location=user"
    # Its own process group, so a job that hangs can be stopped whole (the launcher and the soffice.bin under it)
    # without touching a LibreOffice you have open yourself
    office = subprocess.Popen([libreoffice(), f"-env:UserInstallation={PROFILE.as_uri()}", "--headless", "--norestore", url],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        office.wait(timeout=JOB_TIMEOUT)
        deadline = time.monotonic() + JOB_TIMEOUT
        while not RESULT_FILE.exists():
            if time.monotonic() > deadline:
                raise TimeoutError("LibreOffice didn't finish the job")
            time.sleep(0.5)
    except (subprocess.TimeoutExpired, TimeoutError):
        stop_office(office)
        print(f"  Stopped the headless LibreOffice (pid {office.pid}) after {JOB_TIMEOUT // 60} min", flush=True)
        raise
    except BaseException:                          # Ctrl+C: its own session doesn't get it, so stop it here too
        stop_office(office)
        raise
    time.sleep(0.2)
    with open(RESULT_FILE) as f:
        result = json.load(f)
    JOB_FILE.unlink(missing_ok=True)
    RESULT_FILE.unlink(missing_ok=True)
    if not result.get("ok"):
        raise RuntimeError(result.get("error"))
    return result

# ---------------------------
# MATCH -> CELLS
# ---------------------------

def iso_time(text):
    """Extract_Stats writes "M/D/YYYY H:MM:SS"; the macro wants ISO."""
    return datetime.strptime(text, "%m/%d/%Y %H:%M:%S").isoformat() if text else ""

def squad_cells(squad_rows):
    """Extract_Stats' squad rows (dicts) -> [kind, value] cells in Squad Stats column order."""
    from Extract_Stats import SQUAD_HEADER
    out = []
    for row in squad_rows:
        row = dict(row, Time=iso_time(row["Time"]))
        if row["Survival Time"]:
            row["Survival Time"] = f"0:{row['Survival Time']}"      # "6:05" -> "0:6:05"
        out.append([[SQUAD_KINDS.get(col, "s"), row[col]] for col in SQUAD_HEADER])
    return out

def match_job(stats):
    """The macro's view of one match, or None if it's missing the basics."""
    from Extract_Stats import build_rows
    row, squad_rows = build_rows(stats)
    if not stats.get("ended") or row[0] == "":
        return None   # no placement: a row without Placement would look empty to the next write
    cells = []
    for col, (i, kind) in GAME_CELLS.items():
        if row[i] != "" or col in ALWAYS_SET:
            cells.append([col, kind, row[i]])
    cells.append(["K", "d", stats["ended"]])
    return {"match": stats["match"], "ended": stats["ended"], "placement": row[0], "damage": row[8],
            "cells": cells, "squad_rows": squad_cells(squad_rows)}

# ---------------------------
# MAIN SCRIPT
# ---------------------------

def write_pending(all_stats):
    """Add matches that aren't in the workbook yet. `all_stats`: stats.json dicts from Extract_Stats."""
    jobs = []
    for stats in all_stats:
        if (CAPTURES_FOLDER / stats["match"] / "sheet.json").exists():
            continue
        from Extract_Stats import tracked
        if not tracked(stats):
            # Mixtape (Control / Gun Run / Team Deathmatch): never added. The line is what `restart_capture.sh
            # --after-match` waits for (its DONE pattern)
            print(f"  {stats['match']}: not tracked, not a battle royale game")
            continue
        job = match_job(stats)
        if job is None:
            print(f"  {stats['match']}: not added, no placement - type it in by hand")
            continue
        jobs.append(job)
    waiting = []
    for book, matches in by_workbook(jobs).items():
        if not book.exists() and Seasons.season_of_match(matches[0]["match"]) == max(Seasons.SEASON_STARTS):
            new_season()                           # the first match of a new season
        if not book.exists():
            print(f"  No {book.name}: {len(matches)} match(es) not added")
            continue
        if open_in_calc(book):
            print(f"  {book.name} is open in Calc; {len(matches)} match(es) will be added when it's closed")
            waiting.append(book.name)
            continue
        result = run_job({"action": "append", "workbook": str(book), "matches": matches})
        for r in result["matches"]:
            note = "already there (typed in by hand)" if r["already_there"] else "added"
            print(f"  {r['match']}: {note}, {book.name} Past Games row {r['row']}")
            with open(CAPTURES_FOLDER / r["match"] / "sheet.json", "w") as f:
                json.dump({"row": r["row"], "already_there": r["already_there"], "workbook": book.name,
                           "written": datetime.now().isoformat(timespec="seconds")}, f, indent=2)
    if waiting:
        PENDING_FLAG.write_text("\n".join(waiting))
    else:
        PENDING_FLAG.unlink(missing_ok=True)

def new_season():
    """Make the newest season's workbook (Seasons.SEASON_STARTS): a copy of the newest one there is, with its
    games taken out. Nothing happens if it's there already."""
    season = max(Seasons.SEASON_STARTS)
    target = Seasons.workbook(season)
    if target.exists():
        print(f"{target.name} is there already")
        return
    older = {s: b for s, b in Seasons.workbooks().items() if s < season}
    if not older:
        sys.exit(f"No earlier season's workbook to start {target.name} from")
    last = older[max(older)]
    # Work from a copy: if the old workbook is open in Calc its lock would stall the headless LibreOffice
    source = CAPTURES_FOLDER / ".new_season_source.ods"
    shutil.copyfile(last, source)
    try:
        result = run_job({"action": "new_season", "source": str(source), "target": str(target)})
    finally:
        source.unlink(missing_ok=True)
    print(f"Made {target.name} from {last.name} ({result['games_removed']} games and "
          f"{result['squad_rows_removed']} Squad Stats rows left out)")

def remove(match_names):
    check_closed({workbook_of(name) for name in match_names})
    matches = []
    for name in match_names:
        folder = CAPTURES_FOLDER / name
        marker = json.loads((folder / "sheet.json").read_text()) if (folder / "sheet.json").exists() else {}
        stats = json.loads((folder / "stats.json").read_text())
        # A row typed in by hand stays put; only a row this script wrote gets cleared
        row = None if marker.get("already_there") else marker.get("row")
        matches.append({"match": name, "ended": stats.get("ended", ""), "row": row})
    columns = list(GAME_CELLS) + ["K"]
    for book, some in by_workbook(matches).items():
        for r in run_job({"action": "remove", "workbook": str(book), "matches": some, "columns": columns})["matches"]:
            print(f"  {r['match']}: {book.name} Past Games row {'cleared' if r['row_cleared'] else 'left alone'}, "
                  f"{r['squad_rows_removed']} Squad Stats rows removed")
            (CAPTURES_FOLDER / r["match"] / "sheet.json").unlink(missing_ok=True)

def squad_header():
    from Extract_Stats import SQUAD_HEADER
    return SQUAD_HEADER

def rebuild_squad():
    """Start Squad Stats over from every captured match (after its columns change)."""
    from Extract_Stats import build_rows
    seasons = by_workbook(load_all_stats())
    for book in Seasons.workbooks().values():
        rows = []
        for stats in seasons.get(book, []):
            rows += squad_cells(build_rows(stats)[1])
        result = run_job({"action": "rebuild_squad", "workbook": str(book),
                          "squad_header": squad_header(), "squad_rows": rows})
        print(f"{book.name}: Squad Stats rebuilt, {result['rows']} player rows")

def refresh():
    """Rewrite the data cells of rows this script wrote, with what the matches read as now (after
    fixes to the reading). Rows you typed in by hand are left alone, empty readings never blank a cell,
    and Death Zone / POI / Contested are still only filled where empty."""
    updates = []
    for stats in load_all_stats():
        marker = CAPTURES_FOLDER / stats["match"] / "sheet.json"
        if not marker.exists() or json.loads(marker.read_text()).get("already_there"):
            continue
        job = match_job(stats)
        if job:
            cells = [c for c in job["cells"] if c[2] != ""]
            updates.append({"match": stats["match"], "row": json.loads(marker.read_text())["row"], "cells": cells})
    for book, some in by_workbook(updates).items():
        run_job({"action": "update_rows", "workbook": str(book), "updates": some})
        print(f"{book.name}: refreshed {len(some)} rows")

def update_matches(match_names):
    """Rewrite these matches in the workbook after a correction (Captures/<match>/fixes.json, e.g. legends
    typed in): their Past Games row (only if this script wrote it; a correction wins over what's there,
    empty readings still never blank a cell) and their Squad Stats rows."""
    from Extract_Stats import build_rows
    updates, squads, rows = [], [], {}
    for name in match_names:
        folder = CAPTURES_FOLDER / name
        stats = json.loads((folder / "stats.json").read_text())
        marker = json.loads((folder / "sheet.json").read_text()) if (folder / "sheet.json").exists() else {}
        job = match_job(stats)
        if job and marker.get("row") and not marker.get("already_there"):
            rows[name] = marker["row"]
            updates.append({"match": name, "row": marker["row"], "cells": [c for c in job["cells"] if c[2] != ""]})
        squads.append({"match": name, "squad_rows": squad_cells(build_rows(stats)[1])})
    check_closed({workbook_of(name) for name in match_names})
    done = []
    for book, some in by_workbook(squads).items():
        mine = [u for u in updates if workbook_of(u["match"]) == book]
        done += run_job({"action": "update_matches", "workbook": str(book), "updates": mine, "squads": some,
                         "squad_header": squad_header()})["squads"]
    for squad in done:
        print(f"  {squad['match']}: " + (f"Past Games row {rows[squad['match']]} rewritten, " if squad["match"] in rows else "")
              + f"{squad['squad_rows']} Squad Stats rows")

def fill_in():
    """Fill Death Zone / POI / Contested on rows already written, where they're still empty."""
    from Extract_Stats import build_rows
    updates = []
    for stats in load_all_stats():
        marker = CAPTURES_FOLDER / stats["match"] / "sheet.json"
        if not marker.exists():
            continue
        row = build_rows(stats)[0]
        cells = [[col, GAME_CELLS[col][1], row[GAME_CELLS[col][0]]] for col in ("M", "U", "V")
                 if row[GAME_CELLS[col][0]] != ""]
        if cells:
            updates.append({"match": stats["match"], "row": json.loads(marker.read_text())["row"], "cells": cells})
    for book, some in by_workbook(updates).items():
        run_job({"action": "update_rows", "workbook": str(book), "updates": some})
        for u in some:
            print(f"  {book.name} row {u['row']}: " + ", ".join(f"{c}={v}" for c, _, v in u["cells"]) + " (only where empty)")

def load_all_stats():
    out = []
    for path in sorted(CAPTURES_FOLDER.glob("*/stats.json")):
        with open(path) as f:
            stats = json.load(f)
        if stats.get("summary") or (stats.get("location") or {}).get("squads_left_at_end"):
            out.append(stats)
    return out

def convert():
    """One-time: Google Sheets export -> LibreOffice workbook, keeping the data and lookup tabs."""
    import openpyxl
    target = Seasons.workbook(CONVERT_SEASON)
    if target.exists():
        sys.exit(f"{target.name} already exists - delete it first if you really want to rebuild it")
    cached = openpyxl.load_workbook(GOOGLE_EXPORT, data_only=True)["Gun Data"]
    gun_types = {f"M{r}": cached[f"M{r}"].value for r in list(range(2, 9)) + list(range(13, 19))}
    # Squad rows for matches captured before the workbook existed; their Past Games rows were typed by hand
    from Extract_Stats import build_rows
    squad_rows = []
    for stats in load_all_stats():
        squad_rows += squad_cells(build_rows(stats)[1])
    checks = ["Past Games!Z2", "Past Games!AB2", "Past Games!AC2", "Past Games!AH794", "Past Games!AG2",
              "Ranked RP Info!G4", "Ranked RP Info!H4", "Ranked RP Info!I5", "Ranked RP Info!Q2",
              "Gun Data!N2", "Gun Data!O14", "Gun Data!P2"]
    # Work from a copy: if the .xlsx is open in Calc its lock would stall the headless LibreOffice
    source = CAPTURES_FOLDER / ".convert_source.xlsx"
    shutil.copyfile(GOOGLE_EXPORT, source)
    try:
        result = run_job({"action": "convert", "source": str(source), "target": str(target),
                          "keep": KEEP_SHEETS, "gun_types": gun_types, "squad_header": squad_header(),
                          "squad_rows": squad_rows, "checks": checks})
    finally:
        source.unlink(missing_ok=True)
    print(f"Built {target.name} (last game on row {result['last_game_row']})")
    for cell, value in result["checks"].items():
        print(f"  {cell} = {value}")

def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--convert", action="store_true", help="build the .ods from the Google Sheets .xlsx")
    parser.add_argument("--new-season", action="store_true",
                        help="make the newest season's workbook (Seasons.SEASON_STARTS) from the last one, games left out")
    parser.add_argument("--unhide", action="store_true", help="show every hidden sheet in the workbook")
    parser.add_argument("--remove", nargs="+", metavar="MATCH", help="take matches (Captures folder names) back out")
    parser.add_argument("--rebuild-squad", action="store_true", help="start Squad Stats over from every captured match")
    parser.add_argument("--fill-in", action="store_true", help="fill Death Zone / POI / Contested on rows already written")
    parser.add_argument("--refresh", action="store_true", help="rewrite rows this script wrote with the latest readings")
    parser.add_argument("--update", nargs="+", metavar="MATCH",
                        help="rewrite these matches (Past Games row + Squad Stats rows) after a correction in fixes.json")
    args = parser.parse_args()
    if args.rebuild_squad or args.fill_in or args.refresh:
        check_closed(Seasons.workbooks().values())
    if args.convert:
        convert()
    elif args.new_season:
        new_season()
    elif args.rebuild_squad or args.fill_in or args.refresh:
        if args.refresh:
            refresh()
        if args.rebuild_squad:
            rebuild_squad()
        if args.fill_in:
            fill_in()
    elif args.remove:
        remove(args.remove)
    elif args.update:
        update_matches(args.update)
    elif args.unhide:
        book = Seasons.workbook()
        check_closed([book])
        result = run_job({"action": "unhide", "workbook": str(book)})
        print(f"Unhid: {', '.join(result['unhidden']) or 'nothing (no hidden sheets)'}")
        print(f"Sheets: {', '.join(result['sheets'])}")
    else:
        write_pending(load_all_stats())

if __name__ == "__main__":
    main()
