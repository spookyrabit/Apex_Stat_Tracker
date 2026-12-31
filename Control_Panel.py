"""
The tracker's window: your stats and the capture controls in one place.

Filters along the top (season, mode, map, legend, time) apply to every tab but the first:
    Latest    the newest match: the live map big, and underneath who's playing what, then their stats
    Overview  totals and averages, best games, and a breakdown by legend / map / POI / squad / friends...
    Squad     the same for every player in your squads (Squad Stats): you vs teammates, friends, randoms
    Charts    graphs: your averages by lobby skill / rank (Skill distribution), by legend / map... (Compare
              groups), a stat's running average (Over time), ranked RP through each season
    Matches   every game in the workbook; pick one to see its squad, match picture and stats screen
    Maps      each map's heatmap (everyone / just you) and where the endgame rings ended up
    Capture   is the capture running, restart / stop it, the workbook commands and the live capture.log

Stats are read straight from every season's workbook (read-only, fine while it's open in Calc) plus the past
seasons from your Google Sheets (Past_Seasons/past_games.csv, see Past_Seasons.py), and re-read whenever one
changes, so a match shows up a minute or so after it's written.

Usage:
    .venv/bin/python Control_Panel.py
"""
import json
import queue
import re
import shutil
import subprocess
import threading
import time
import zlib
import tkinter as tk
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter
from datetime import datetime, timedelta
from tkinter import messagebox, ttk

from PIL import Image, ImageTk

import Extract_Stats
import Movement
import Screen_Notes
import Seasons
import Webhooks_Tab

from Panel_Common import (
    ACCENT, ALERT_AMBER, ALERT_RED, ALL, BG, BORDER, CAPTURES, FAINT, HERE, HOVER, LATEST_MAP, LATEST_ZOOM, LIVE_RINGS,
    LOG, LOG_LINES, LOG_TAIL_BYTES, MATCH_FOLDER, MUTED, OBS_BACK, OBS_LOST, PERIODS, PYTHON, RAISED, RESTART_LATER,
    SELECTED, SERVICE, SURFACE, TEXT_COLOUR, FittedImage, Table, fmt_num, fmt_pct, fmt_time, is_ranked, load_stats,
    lobby_position, lobby_standing, open_path, seconds, sources_saved, summary, text)
from Overview_Tab import OverviewTab
from Squad_Tab import SquadTab
from Matches_Tab import MatchesTab
from Maps_Tab import MapsTab
from Charts_Tab import ChartsTab


# ---------------------------
# LATEST MATCH TAB
# ---------------------------

# The newest screen in match.json, for the status line
SCREEN_NAMES = {"waiting": "in the lobby", "legend_select": "legend select", "your_squad": "squad intro",
                "dropship": "in the dropship", "in_game": "in game", "map": "in game (map open)",
                "spectate": "spectating a teammate", "after_squad": "squad out", "post_game": "stats screen"}
LIVE_FOR = 90                       # s since the last screenshot that still counts as live
FULL_SHOTS = Screen_Notes.FULL_SHOTS    # match.json events that are whole frames
# What the Latest Match tab can show: the live map, or a screen with what was read on it drawn over it
VIEWS = [("live", "Live map"), ("zoom", "Zoomed"), ("guess", "Endgame guess"), ("lobby", "Lobby"), ("legend_select", "Legend select"),
         ("dropship", "Dropship"), ("map", "Map shot"), ("summary", "Stats screen"), ("experience", "RP"),
         ("newest", "Newest screenshot")]
NOTES_FOLDER = CAPTURES / ".notes"      # those pictures, for the newest match only
# "Follow match": the view for the newest screen of the match (the map shot and newest screenshot are only by hand)
STAGE_VIEWS = {"waiting": "lobby", "legend_select": "legend_select", "your_squad": "legend_select",
               "dropship": "dropship", "in_game": "live", "map": "live", "spectate": "live", "after_squad": "live",
               "post_game": "summary"}
PICKS_SETTLE = 10                   # s to wait after the last legend select screenshot before reading it
SESSION_GAP = 90                    # min between games that ends a session (the Latest Match tab's session line)
GUESS_SHOW = 8                      # s Follow match shows the new endgame guess for when a ring is found, then the live map
# Mid-match, legend select is read in its own low-priority process: OCR shouldn't slow the game or the window
READ_PICKS = ("import json, sys; from pathlib import Path; import Extract_Stats; folder = Path(sys.argv[1]); "
              "events = json.loads((folder / 'match.json').read_text())['events']; "
              "print(json.dumps(Extract_Stats.read_picks_live(folder, events)))")
# The stats screen as the capture keeps it (post_game_last.jpg, rewritten every few seconds while it's up), read straight
# away for the squad table - the match's own read comes after its map positions, often minutes later
READ_SUMMARY = ("import json, sys, cv2; import Extract_Stats; image = cv2.imread(sys.argv[1]); "
                "print(json.dumps(Extract_Stats.parse_summary(image) if image is not None else None))")


def file_mtime(path):
    if path is None:
        return None
    try:
        return path.stat().st_mtime
    except OSError:
        return None


class LatestTab(ttk.Frame):
    """The newest match, always (the filters don't apply): "Latest Match Map.png" big (redrawn every 5 s
    mid-match, the final picture once it's read), and underneath who's playing what from legend select, then
    everyone's stats once the match has been read."""

    def __init__(self, master, watch):
        super().__init__(master, padding=10)
        self.watch = watch
        # Capture stopped / waiting for OBS: a coloured bar above everything, only while that's so
        self.alert = tk.Label(self, font=("TkDefaultFont", 11, "bold"), foreground="white", anchor="w", padx=10, pady=6)
        self.alert_shown = None
        top = self.top_row = ttk.Frame(self)
        top.pack(fill="x")
        self.dot = tk.Canvas(top, width=18, height=18, highlightthickness=0, background=BG)
        self.dot.pack(side="left")
        self.dot_item = self.dot.create_oval(3, 3, 15, 15, fill="grey", outline="")
        self.status = ttk.Label(top, text="Looking for the latest match...", font=("TkDefaultFont", 11, "bold"))
        self.status.pack(side="left", padx=(6, 0))
        self.hint = ttk.Label(top, text="", foreground=FAINT)
        self.hint.pack(side="right", padx=(12, 0))
        self.session = ttk.Label(self, text="", foreground=MUTED)
        self.session.pack(fill="x", pady=(4, 0))
        views = ttk.Frame(self)
        views.pack(fill="x", pady=(8, 0))
        self.view = tk.StringVar(value="live")
        self.follow = tk.BooleanVar(value=True)
        ttk.Checkbutton(views, text="Follow match", variable=self.follow, style="Toolbutton",
                        command=lambda: self.refresh_map(force=True)).pack(side="left", padx=(0, 12))
        self.view_buttons = {}
        for view, label in VIEWS:
            self.view_buttons[view] = ttk.Radiobutton(views, text=label, value=view, variable=self.view, style="Toolbutton",
                                                      command=self.picked_view)
            self.view_buttons[view].pack(side="left", padx=(0, 4))

        info = ttk.Frame(self, padding=(0, 8, 0, 0))
        info.pack(side="bottom", fill="x")
        self.heading = ttk.Label(info, text="", font=("TkDefaultFont", 11, "bold"))
        self.heading.pack(anchor="w")
        self.subheading = ttk.Label(info, text="", foreground=MUTED)
        self.subheading.pack(anchor="w", pady=(0, 6))
        self.squad = Table(info, [
            ("Player", "Player", 160, text, "w"), ("Legend", "Legend", 100, text, "w"),
            ("Rank", "Rank", 85, text, "w"), ("in_lobby", "In lobby", 165, text, "w"),
            ("Kills", "Kills", 50, fmt_num, "e"), ("Assists", "Assists", 60, fmt_num, "e"),
            ("Knocks", "Knocks", 60, fmt_num, "e"), ("Damage", "Damage", 70, fmt_num, "e"),
            ("Damage %", "Dmg %", 60, fmt_pct, "e"), ("Survival Time", "Survival", 70, fmt_time, "e"),
            ("Revives", "Revives", 60, fmt_num, "e"), ("Respawns", "Respawns", 70, fmt_num, "e"),
            ("Death Zone", "Died at", 130, text, "w")], height=3)
        self.squad.pack(fill="x")
        self.picture = FittedImage(self)
        self.picture.pack(fill="both", expand=True, pady=(8, 0))

        self.match, self.games, self.map_mtime = None, [], None
        self.moved = (None, {})               # ((match, trails.json time), Movement numbers) for movement_line
        self.noting = None                      # (notes picture being made, its process): one at a time
        self.notes_failed = set()
        self.new_match(None)
        self.poll()

    def new_match(self, name):
        self.match = name
        self.log_mtime = self.stats_mtime = None
        self.events, self.over, self.started, self.stats = [], False, None, None
        self.clips = []                          # replay clips saved for it (match.json "replay" / "clips")
        self.picks, self.picks_read, self.reading = None, None, None   # legend select read mid-match
        self.screen_stats, self.screen_read, self.summing = None, None, None   # the stats screen, read straight away
        # Follow match's endgame guess on a new ring: rings in LIVE_RINGS last time, the guess being made for the
        # newest ones, and until when it's shown
        self.rings_seen, self.guess_due, self.guess_until = None, None, None
        if NOTES_FOLDER.is_dir():                # notes of older matches aren't looked at again
            for old in NOTES_FOLDER.iterdir():
                if old.name != name and MATCH_FOLDER.match(old.name):
                    shutil.rmtree(old, ignore_errors=True)

    def show(self, games):
        """All games (unfiltered): the workbook row gives the ranked RP once the match is in."""
        self.games = games
        self.show_session()
        self.show_match()

    def show_session(self):
        """This session at a glance: the games up to the newest with gaps under SESSION_GAP minutes."""
        session = []
        for g in self.games:                              # newest first
            if session and (session[-1]["time"] - g["time"]).total_seconds() > SESSION_GAP * 60:
                break
            session.append(g)
        if not session:
            self.session.configure(text="")
            return
        s = summary(session)
        recent = (datetime.now() - session[0]["time"]).total_seconds() < 3 * 3600
        bits = [f"{s['games']} game{'s' if s['games'] != 1 else ''}", f"{s['wins']} win{'s' if s['wins'] != 1 else ''}",
                f"{sum(g['placement'] <= 5 for g in session if g['placement'])} top 5",
                f"{fmt_num(s['damage'])} damage / game", f"{fmt_num(s['kills'], 1)} kills / game"]
        if s["ranked"]:
            bits.append(f"{s['rp']:+,.0f} RP")
        when = "This session" if recent else f"Last session ({session[-1]['time']:%a %d %b})"
        self.session.configure(text=f"{when}: " + " · ".join(bits))

    def poll(self):
        self.show_capture_problem()
        self.refresh_match()
        self.refresh_map()
        self.after(2000, self.poll)

    def show_capture_problem(self):
        """The bar above the match when the capture isn't recording (the tab is left open while playing), or the
        season warning (Seasons.start_warning) while it is."""
        problem = capture_problem(self.watch.state, self.watch.obs_waiting)
        if problem is None and (warning := Seasons.start_warning()):
            problem = (warning, ALERT_AMBER)
        if problem == self.alert_shown:
            return
        self.alert_shown = problem
        if problem is None:
            self.alert.pack_forget()
            return
        self.alert.configure(text=problem[0], background=problem[1])
        self.alert.pack(fill="x", pady=(0, 8), before=self.top_row)

    def newest_shot(self):
        """The match's newest whole screenshot (after the lobby) and what it is, or (None, "")."""
        for e in reversed(self.events):
            if e["event"] in FULL_SHOTS and e.get("file") and e["screen"] != "waiting":
                shot = CAPTURES / self.match / e["file"]
                if shot.exists():
                    return shot, f"{SCREEN_NAMES.get(e['screen'], e['screen'])} {e['time'][11:19]}"
        return None, ""

    def picture_now(self):
        """(picture, hint) for the chosen view. Live map: until it has drawn this match (it needs the dropship's
        minimaps), the newest screenshot instead. A screen: its screenshot with what was read drawn on it
        (Screen_Notes, made in the background the first time; the plain screenshot meanwhile)."""
        view = self.view.get()
        if view in ("live", "zoom"):
            path = LATEST_MAP if view == "live" else LATEST_ZOOM
            first_minimap = next((e["time"] for e in self.events if e["event"] == "minimap"), None)
            if first_minimap and (file_mtime(path) or 0) >= datetime.fromisoformat(first_minimap).timestamp():
                return path, "click the picture to open it full size"
            shot, what = self.newest_shot()
            if shot:
                return shot, f"newest screenshot ({what}) until the live map starts"
            return path, "click the picture to open it full size"     # still in the lobby: the last match's picture
        if view == "newest":
            shot, what = self.newest_shot()
            return shot, f"newest screenshot: {what}" if shot else "no screenshots kept for this match"
        if view == "guess":
            return self.guess_picture()
        source = self.screens().get(view) if self.match else None
        if not source:
            if view == "summary" and self.match and "summary" in Screen_Notes.sources(CAPTURES / self.match, self.events):
                return None, "waiting for the stats screen's placement and squad kills to come in"
            return None, "not kept for this match (screenshots go 20 min after the match is read)"
        # (named for the screenshot's time too: post_game_last.jpg is rewritten with later frames while it's up)
        notes = NOTES_FOLDER / self.match / f"{view}-{source.stem}-{int(file_mtime(source) or 0)}.jpg"
        if notes.exists():
            return notes, f"what was read on {source.name} · click to open full size"
        if notes in self.notes_failed:
            return source, f"couldn't work out what was read on {source.name} (plain screenshot)"
        map_name = (self.stats or {}).get("map") or (self.picks or {}).get("map") or ""
        self.make_notes(notes, ["Screen_Notes.py", str(CAPTURES / self.match), view, str(notes), str(source)]
                        + ([map_name] if map_name else []))
        # The capture rewrites the stats screen every few seconds, quicker than its notes are made: the last ones
        # finished stay up meanwhile, rather than the plain screenshot
        done = max((NOTES_FOLDER / self.match).glob(f"{view}-*.jpg"), key=lambda p: p.stat().st_mtime, default=None)
        if done:
            return done, f"what was read on an earlier {source.name} · updating with the newest..."
        return source, f"working out what was read on {source.name}..."

    def live_guess_source(self):
        """LIVE_RINGS if it's this match's (the live map writes it once it knows the map), else None."""
        try:
            live = json.loads(LIVE_RINGS.read_text())
            if self.started and datetime.fromisoformat(live["time"]) >= self.started:
                return live
        except (OSError, ValueError, KeyError):
            pass
        return None

    def follow_guess(self):
        """Follow match mid-match: a ring the live map hasn't had before (usually the next ring, once it's shown)
        -> make the endgame guess with it, show it GUESS_SHOW s once it's ready, then back to the live map.
        True while the guess should be up."""
        now = time.monotonic()
        if self.guess_until:
            if now < self.guess_until:
                return True
            self.guess_until = None
        live = self.live_guess_source()
        count = len(live["rings"]) if live else 0
        if self.rings_seen is None:
            self.rings_seen = count            # the window opened mid-match: only rings found from now on
        elif count > self.rings_seen:
            self.rings_seen = count
            self.guess_due = NOTES_FOLDER / self.match / f"guess-{zlib.crc32(LIVE_RINGS.read_bytes()):08x}.jpg"
        if self.guess_due:
            if self.guess_due.exists():
                self.guess_due, self.guess_until = None, now + GUESS_SHOW
                return True
            if self.guess_due in self.notes_failed:
                self.guess_due = None
            else:
                self.make_notes(self.guess_due, ["Ring_Predict.py", str(LIVE_RINGS), str(self.guess_due)])
        return False

    def guess_picture(self):
        """Ring_Predict's endgame guess for this match: from the live map's rings mid-match (LIVE_RINGS), from
        trails.json once the match is read. Remade when the rings change; the last one stays up meanwhile."""
        folder = CAPTURES / self.match
        source = folder / "trails.json" if (folder / "trails.json").exists() else None
        if not source and self.live_guess_source():
            source = LIVE_RINGS
        if not source:
            return None, "no guess yet: it starts once the live map knows which map this is"
        out = NOTES_FOLDER / self.match / f"guess-{zlib.crc32(source.read_bytes()):08x}.jpg"
        if self.guess_until:                      # Follow match's few seconds on the guess for a new ring
            newest = max((NOTES_FOLDER / self.match).glob("guess-*.jpg"), key=lambda p: p.stat().st_mtime, default=None)
            return newest, f"new ring: the endgame guess for {GUESS_SHOW} s, then back to the live map"
        if out.exists():
            return out, "endgame guess from the rings seen so far · click to open full size"
        older = sorted((NOTES_FOLDER / self.match).glob("guess-*.jpg"), key=lambda p: p.stat().st_mtime)
        if out not in self.notes_failed:
            self.make_notes(out, ["Ring_Predict.py", str(source), str(out)])
        return (older[-1] if older else None), "updating the endgame guess with the newest rings..."

    def make_notes(self, out, args):
        """Make one picture (Screen_Notes / Ring_Predict, `args` after the python) in a low-priority process."""
        if self.noting:
            done, process = self.noting
            if process.poll() is None:
                return                            # one at a time: the next refresh starts this one
            if not done.exists():
                self.notes_failed.add(done)       # don't keep trying a screenshot it can't read
            self.noting = None
            if out in self.notes_failed:
                return
        out.parent.mkdir(parents=True, exist_ok=True)
        self.noting = (out, subprocess.Popen(["nice", "-n", "15", str(PYTHON)] + args, cwd=HERE,
                                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))

    def screens(self):
        """Screen_Notes.sources for this match, but the stats screen only once it's all there: the capture writes
        post_game_last.jpg as soon as the screen is made out, before its placement and squad kills have come in
        (2026-11-06 15:32:59), then again with later frames. Shown once the read straight off it has both (squad kills
        from their own box, not added up from the cards), once the screen has gone (a win has no "#n"; no later frame
        is coming), or once the match's own read has picked its screenshot."""
        have = Screen_Notes.sources(CAPTURES / self.match, self.events, self.stats)
        read = self.screen_stats or {}
        if "summary" in have and not ((self.stats or {}).get("summary") or {}).get("file") \
                and not ("placement" in read and "squad_kills" in read and not read.get("squad_kills_from_cards")) \
                and self.events and self.events[-1]["screen"] == "post_game" and self.events[-1]["event"] != "leave":
            del have["summary"]
        return have

    def picked_view(self):
        """A view picked by hand: stop following the match until Follow match is clicked again."""
        self.follow.set(False)
        self.refresh_map(force=True)

    def refresh_map(self, force=False):
        if self.match:
            have = self.screens()
            for view, button in self.view_buttons.items():
                button.configure(state="normal" if view in ("live", "zoom", "guess", "newest") or view in have else "disabled")
            stage = STAGE_VIEWS.get(self.events[-1]["screen"]) if self.events else None
            if self.follow.get() and stage == "live" and self.follow_guess():
                stage = "guess"
            if self.follow.get() and stage and (stage in ("live", "guess") or stage in have) and stage != self.view.get():
                self.view.set(stage)
                force = True
        path, hint = self.picture_now()
        key = (path, file_mtime(path))
        self.hint.configure(text=hint)
        if force or key != self.map_mtime:
            self.picture.set(path, missing="No match map yet: it's drawn once a match is under way."
                             if self.view.get() in ("live", "zoom") else "Nothing to show for this screen")
            self.map_mtime = key if self.picture.source or key[1] is None else None   # unreadable: try again

    def refresh_match(self):
        folders = match_folders()
        if not folders:
            return
        if folders[0] != self.match:
            self.new_match(folders[0])
        folder = CAPTURES / self.match
        mtime = file_mtime(folder / "match.json")
        if mtime != self.log_mtime:
            try:
                log = json.loads((folder / "match.json").read_text())
                self.events, self.over = log["events"], log["finished"]
                clips, won = log.get("clips") or [], log.get("replay")
                self.clips = [f"{c.get('kills')} kills {str(c.get('time', ''))[11:16]}" for c in clips
                              if isinstance(c, dict) and c.get("clip")]
                if isinstance(won, dict) and won.get("clip"):
                    self.clips.append(f"#{won.get('placement')}")
                self.started = datetime.fromisoformat(log["started"])
                self.log_mtime = mtime
            except (OSError, ValueError, KeyError):
                pass
        # The stats read so far while the map positions are still being worked out (Extract_Stats.QUICK_STATS),
        # until the full stats.json is written (newer)
        name = max(("stats.json", Extract_Stats.QUICK_STATS), key=lambda n: file_mtime(folder / n) or 0)
        mtime = file_mtime(folder / name)
        if mtime != self.stats_mtime:
            try:
                self.stats = json.loads((folder / name).read_text())
                self.stats_mtime = mtime
            except (OSError, ValueError):
                pass
        self.read_picks(folder)
        self.read_summary(folder)
        self.show_match()

    def read_summary(self, folder):
        """The stats screen read as soon as the capture has kept it (and again each time it's rewritten with a later
        frame), until the match's own read has its stats: the squad table shows them meanwhile."""
        if self.summing:
            match, process, stamp = self.summing
            if process.poll() is None:
                return
            self.summing = None
            try:
                read = json.loads(process.communicate()[0])
                if match == self.match and read and read.get("players"):
                    self.screen_stats = read
            except ValueError:
                pass
        if self.stats and (self.stats.get("finished") or self.stats.get("quick")):
            return
        shot = folder / "post_game_last.jpg"
        stamp = file_mtime(shot)
        if stamp is None or stamp == self.screen_read:
            return
        self.screen_read = stamp
        self.summing = (self.match, subprocess.Popen(
            ["nice", "-n", "15", str(PYTHON), "-c", READ_SUMMARY, str(shot)], cwd=HERE,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True), stamp)

    def read_picks(self, folder):
        """Before the match is read: who picked what, from the legend select screenshots so far (read again
        if a late pick reveal comes in)."""
        if self.reading:
            match, process = self.reading
            if process.poll() is None:
                return
            self.reading = None
            try:
                if match == self.match:
                    self.picks = json.loads(process.communicate()[0]) or self.picks
            except ValueError:
                pass
        if self.stats and "legend_select" in self.stats:
            return
        shots = [e for e in self.events if e.get("file")
                 and (e["screen"] == "legend_select" or e["event"] == "pick_reveal")]
        files = [e["file"] for e in shots]
        if not shots or files == self.picks_read:
            return
        if datetime.now() - max(datetime.fromisoformat(e["time"]) for e in shots) < timedelta(seconds=PICKS_SETTLE):
            return
        self.picks_read = files
        self.reading = (self.match, subprocess.Popen(
            ["nice", "-n", "15", str(PYTHON), "-c", READ_PICKS, str(folder)], cwd=HERE,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True))

    def movement_line(self, won=False):
        """How you moved this match (Movement.describe), once its read has made trails.json; worked out again only
        when trails.json changes. A win has no last fight (trails.json's death is just where you were)."""
        trails = CAPTURES / self.match / "trails.json"
        stamp = file_mtime(trails)
        if not stamp:
            return ""
        if self.moved[0] != (self.match, stamp):
            try:
                self.moved = ((self.match, stamp), Movement.match_movement(json.loads(trails.read_text())))
            except (OSError, ValueError, KeyError, TypeError):
                self.moved = ((self.match, stamp), {})
        m = dict(self.moved[1])
        if won:
            m["death_gap"] = m["last_up"] = None
        return Movement.describe(m)

    def show_match(self):
        if not self.match:
            self.status.configure(text="No matches captured yet")
            return
        stats = self.stats or {}
        picks = stats.get("legend_select") or self.picks or {}
        mode, map_name = stats.get("mode") or picks.get("mode"), stats.get("map") or picks.get("map")
        now = datetime.now()
        last = datetime.fromisoformat(self.events[-1]["time"]) if self.events else None
        jumped = next((datetime.fromisoformat(e["time"]) for e in self.events if e["screen"] == "in_game"), None)
        screen = SCREEN_NAMES.get(self.events[-1]["screen"], self.events[-1]["screen"]) if self.events else ""
        seen = f"{last or self.started:%H:%M}" if last or self.started else "?"
        if stats.get("quick"):
            state, colour = "Stats read · working out the map positions...", "#ffb000"
        elif self.screen_stats and not stats.get("finished"):
            state, colour = "Stats screen read · the match is read after it (map positions, workbook)...", "#ffb000"
        elif stats.get("finished"):
            state, colour = f"Finished {seen}", ACCENT
        elif self.over or (self.events and self.events[-1]["screen"] == "post_game"):
            state, colour = "Match over · reading the stats...", "#ffb000"
        elif last and now - last < timedelta(seconds=LIVE_FOR):
            since = f" · {fmt_time((now - jumped).total_seconds())} since the jump" if jumped else ""
            state, colour = f"Live · {screen}{since}", "#3cb44b"
        else:
            state, colour = f"Last seen {seen} ({screen or 'nothing saved'})", "grey"
        self.dot.itemconfigure(self.dot_item, fill=colour)
        self.status.configure(text=state)

        bits = []
        lobby = picks.get("rank_distribution", "")    # Ranked, mid-match (read_picks_live); the read's row wins
        # Before the match's own read: the stats screen as read straight off it, with the legend select picks
        early = self.screen_stats and not stats.get("finished") and not stats.get("quick")
        if early:
            stats = dict(stats, match=self.match, summary=self.screen_stats, finished=True,
                         **({"legend_select": picks} if picks else {}))
        if stats.get("finished"):
            try:
                row, squad = Extract_Stats.build_rows(stats)       # with fixes.json, like the workbook
            except (OSError, ValueError, KeyError):
                row, squad = None, []
            game = next((g for g in self.games if g["match"] == self.match), None)
            placement = row[0] if row else ""
            self.heading.configure(text=" · ".join(str(b) for b in (
                f"#{placement}" if placement else "", mode, map_name,
                f"{self.started:%A %d %B, %H:%M}" if self.started else "") if b))
            if row:
                lobby = row[22] or lobby
                bits = [f"squad kills {row[1]}" if row[1] != "" else "", f"landed {row[20]}" if row[20] else "",
                        "hot drop" if row[21] == "Yes" else "", f"died at {row[12]}" if row[12] else "",
                        f"lobby: {row[22]}" if row[22] else "",
                        f"lobby skill {lobby_position(row[23])}/100" if row[23] != "" else ""]
            if game and is_ranked(game) and game["rp"] is not None:
                bits.append(f"{game['rp']:+,.0f} RP" + ("" if game.get("rp_real") is not None else " (estimate)"))
            elif row and isinstance(row[34], (int, float)):     # the read's real RP, before the workbook has it
                bits.append(f"{row[34]:+,.0f} RP")
            bits.append("in the workbook" if game else "read off the stats screen - landing, death zone and the workbook "
                        "once the match is read" if early else "landing, death zone and the workbook once the map's worked out"
                        if stats.get("quick") else "not in the workbook yet")
            bits.append(self.movement_line(won=bool(row) and str(row[0]) == "1"))
            players = [dict({k: (None if v == "" else v) for k, v in p.items()},
                            **{"Survival Time": seconds(p["Survival Time"])}) for p in squad]
        else:
            self.heading.configure(text=" · ".join(b for b in (
                mode, map_name, f"started {self.started:%H:%M}" if self.started else "") if b))
            if self.reading:
                bits.append("reading legend select...")
            elif not picks:
                bits.append("legend select not seen yet" if not self.picks_read else "legend select couldn't be read")
            else:
                bits.append("stats come in once the match has been read")
            if lobby:
                bits.insert(0, f"lobby: {lobby}")
            players = [{"Player": p.get("name"), "Legend": p.get("legend"), "Rank": p.get("rank")}
                       for p in picks.get("squad", [])]
        if self.clips:
            bits.append("replay clips: " + ", ".join(self.clips))
        self.subheading.configure(text="  ·  ".join(b for b in bits if b))
        # Squad rows without a Rank (the stats screen read early): the legend select badges by name
        ranks = {p.get("name"): p.get("rank") for p in picks.get("squad", []) if p.get("rank")}
        for p in players:
            if not p.get("Rank"):
                p["Rank"] = next((r for n, r in ranks.items()
                                  if Extract_Stats.name_similarity(n, p.get("Player")) >= 0.6), None)
        self.squad.show([dict(p, Player=(p.get("Player") or "?") + ("  (you)" if Extract_Stats.is_me(p.get("Player")) else ""),
                              in_lobby=lobby_standing(p.get("Rank"), lobby))
                         for p in players])


# ---------------------------
# CAPTURE TAB
# ---------------------------

def unit_state(unit):
    r = subprocess.run(["systemctl", "--user", "is-active", unit], capture_output=True, text=True)
    return r.stdout.strip() or "unknown"


def log_tail(path=None, size=LOG_TAIL_BYTES):
    """The last lines of capture.log (its last `size` bytes), oldest first; [] when it can't be read."""
    try:
        with open(path or LOG, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - size))
            return f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return []


def waiting_for_obs(lines):
    """Is the capture waiting for OBS? Whichever of OBS_LOST / OBS_BACK was logged last says (the capture prints "Waiting
    for OBS" once and retries quietly every 10 s, and finished matches still get read meanwhile, so it needn't be the
    newest line)."""
    for line in reversed(lines):
        if line.startswith(OBS_BACK):
            return False
        if line.startswith(OBS_LOST):
            return True
    return False


def capture_problem(state, obs_waiting):
    """(text, colour) for the Latest Match tab's bar, or None while the capture is recording. `state`: the service's
    `systemctl is-active`, or "checking" before the first look."""
    if state == "active":
        return ("Capture is waiting for OBS: nothing is recorded until OBS is open with the Capture Card source.",
                ALERT_RED) if obs_waiting else None
    if state == "checking":
        return None
    if state == "activating":
        return "Capture is starting...", ALERT_AMBER
    how = {"inactive": "stopped", "failed": "crashed"}.get(state, f"not running ({state})")
    return f"Capture is {how}: games aren't being recorded. Capture tab > Restart now.", ALERT_RED


class CaptureWatch:
    """What the capture is doing, looked up every few seconds on its own thread (systemctl and reading the log would
    stall the window on the Tk thread): `state` (`systemctl is-active` of the service; "checking" until the first look),
    `restart_queued` (a restart after the match is waiting) and `obs_waiting` (see waiting_for_obs)."""

    def __init__(self, seconds=3, start=True):
        self.state, self.restart_queued, self.obs_waiting = "checking", False, False
        if start:
            threading.Thread(target=self.run, args=(seconds,), daemon=True).start()

    def look(self):
        try:
            state = unit_state(SERVICE)
            self.restart_queued = unit_state(RESTART_LATER) == "active"
        except (OSError, subprocess.SubprocessError):      # no systemctl / user session bus
            state, self.restart_queued = "unknown", False
        self.obs_waiting = state == "active" and waiting_for_obs(log_tail())
        self.state = state

    def run(self, seconds):
        while True:
            self.look()
            time.sleep(seconds)


def match_folders():
    if not CAPTURES.is_dir():
        return []
    return sorted((p.name for p in CAPTURES.iterdir() if p.is_dir() and MATCH_FOLDER.match(p.name)),
                  reverse=True)


class CaptureTab(ttk.Frame):
    def __init__(self, master, watch):
        super().__init__(master, padding=10)
        self.watch = watch
        self.output = queue.Queue()       # lines from background commands, shown in the log
        self.job = None
        self.log_pos = None
        self.map_mtime = None
        self.map_photo = None

        top = ttk.Frame(self)
        top.pack(fill="x")
        self.dot = tk.Canvas(top, width=18, height=18, highlightthickness=0, background=BG)
        self.dot.pack(side="left")
        self.dot_item = self.dot.create_oval(3, 3, 15, 15, fill="grey", outline="")
        self.status = ttk.Label(top, text="Capture: checking...", font=("TkDefaultFont", 11, "bold"))
        self.status.pack(side="left", padx=(6, 20))
        ttk.Button(top, text="Restart now", command=self.restart_now).pack(side="left", padx=2)
        ttk.Button(top, text="Restart after match", command=self.restart_after_match).pack(side="left", padx=2)
        ttk.Button(top, text="Stop", command=self.stop).pack(side="left", padx=2)

        middle = ttk.Frame(self)
        middle.pack(fill="x", pady=10)

        book = ttk.LabelFrame(middle, text="Workbook", padding=8)
        book.pack(side="left", fill="both", expand=True)
        buttons = [("Add new matches", []), ("Refresh rows", ["--refresh"]), ("Fill in blanks", ["--fill-in"]),
                   ("Rebuild Squad Stats", ["--rebuild-squad"]), ("Unhide tabs", ["--unhide"])]
        for i, (label, args) in enumerate(buttons):
            ttk.Button(book, text=label, command=lambda a=args, l=label: self.sheet_write(a, l)).grid(
                row=i // 3, column=i % 3, sticky="ew", padx=2, pady=2)
        ttk.Button(book, text="Open workbook", command=lambda: open_path(Seasons.workbook())).grid(
            row=1, column=2, sticky="ew", padx=2, pady=2)
        ttk.Separator(book).grid(row=2, column=0, columnspan=3, sticky="ew", pady=6)
        ttk.Label(book, text="Match:").grid(row=3, column=0, sticky="w")
        self.match = ttk.Combobox(book, values=match_folders(), state="readonly", width=22,
                                  postcommand=lambda: self.match.configure(values=match_folders()))
        self.match.grid(row=3, column=1, sticky="ew", padx=2)
        match_buttons = ttk.Frame(book)
        match_buttons.grid(row=3, column=2, sticky="ew")
        ttk.Button(match_buttons, text="Open", width=6, command=self.open_match).pack(side="left", padx=2)
        ttk.Button(match_buttons, text="Remove", width=8, command=self.remove_match).pack(side="left", padx=2)
        for c in range(3):
            book.columnconfigure(c, weight=1)

        preview = ttk.LabelFrame(middle, text="Latest match map", padding=4)
        preview.pack(side="left", padx=(10, 0))
        self.map_label = ttk.Label(preview, text="(no picture yet)", anchor="center", cursor="hand2")
        self.map_label.pack()
        self.map_label.bind("<Button-1>", lambda e: open_path(LATEST_MAP))

        logs = ttk.LabelFrame(self, text="capture.log", padding=4)
        logs.pack(fill="both", expand=True)
        self.log = tk.Text(logs, height=16, wrap="none", font=("TkFixedFont", 9), state="disabled",
                           background=SURFACE, foreground="#d4d4d4", insertbackground=TEXT_COLOUR,
                           relief="flat", highlightthickness=0)
        scroll = ttk.Scrollbar(logs, command=self.log.yview)
        self.log.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.log.pack(fill="both", expand=True)
        self.log.tag_configure("cmd", foreground="#7fb8ff")
        self.log.tag_configure("problem", foreground="#ff8a80")
        # Always at the newest line - also when the tab comes back into view (scrolling while it's hidden doesn't take)
        self.log.bind("<Map>", lambda e: self.log.see("end"))
        self.log.bind("<Configure>", lambda e: self.log.see("end"))

        self.poll_status()
        self.poll_log()
        self.poll_map()

    # --- service ---

    def poll_status(self):
        state = self.watch.state
        colour = {"active": "#3cb44b", "activating": "#ffb000", "failed": "#e6194b"}.get(state, "grey")
        text = {"active": "running", "inactive": "stopped"}.get(state, state)
        if self.watch.obs_waiting:
            text, colour = "running, waiting for OBS", "#ffb000"
        if self.watch.restart_queued:
            text += "  (restart queued: once this match is in the workbook, at the next lobby)"
        self.dot.itemconfigure(self.dot_item, fill=colour)
        self.status.configure(text=f"Capture: {text}")
        self.after(1000, self.poll_status)

    def restart_now(self):
        if self.watch.state == "active" and not messagebox.askyesno(
                "Restart now?", "Restarting now cuts a match that's in progress.\n"
                "Mid-match, use \"Restart after match\" instead.\n\nRestart now?"):
            return
        self.run(["./restart_capture.sh"], "Restart capture")

    def restart_after_match(self):
        self.run(["systemd-run", "--user", f"--unit={RESTART_LATER}", f"--working-directory={HERE}",
                  str(HERE / "restart_capture.sh"), "--after-match"], "Restart after match")

    def stop(self):
        if messagebox.askyesno("Stop capture?", "Stop recording stats until you restart it (or log in again)?"):
            self.run(["systemctl", "--user", "stop", SERVICE], "Stop capture")

    # --- workbook ---

    def sheet_write(self, args, label):
        if args == ["--rebuild-squad"] and not messagebox.askyesno(
                "Rebuild Squad Stats?", "Start the Squad Stats tab over from every captured match?"):
            return
        self.run([str(PYTHON), "Sheet_Write.py"] + args, label)

    def remove_match(self):
        name = self.match.get()
        if not name:
            messagebox.showinfo("Remove match", "Pick a match first.")
            return
        if messagebox.askyesno("Remove match?", f"Take {name} back out of the workbook?"):
            self.run([str(PYTHON), "Sheet_Write.py", "--remove", name], f"Remove {name}")

    def open_match(self):
        if self.match.get():
            folder = CAPTURES / self.match.get()
            picture = folder / "match_map.jpg"
            open_path(picture if picture.exists() else folder)

    # --- running commands ---

    def run(self, cmd, label):
        if self.job and self.job.is_alive():
            messagebox.showinfo("Busy", "Another command is still running, wait for it to finish.")
            return

        def work():
            self.output.put(("cmd", f"▶ {label}"))
            try:
                p = subprocess.Popen(cmd, cwd=HERE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
                for line in p.stdout:
                    self.output.put(("cmd", "  " + line.rstrip()))
                code = p.wait()
                self.output.put(("cmd" if code == 0 else "problem",
                                 f"■ {label}: " + ("done" if code == 0 else f"failed (exit {code})")))
            except OSError as e:
                self.output.put(("problem", f"■ {label}: {e}"))

        self.job = threading.Thread(target=work, daemon=True)
        self.job.start()

    # --- log + picture ---

    def poll_log(self):
        lines = []
        try:
            size = LOG.stat().st_size
            if self.log_pos is None or size < self.log_pos:      # first look, or the log was started over
                self.log_pos = max(0, size - 64 * 1024)
            if size > self.log_pos:
                with open(LOG, "rb") as f:
                    f.seek(self.log_pos)
                    data = f.read()
                self.log_pos += len(data)
                lines = [(None, l) for l in data.decode("utf-8", "replace").splitlines()]
        except OSError:
            pass
        while not self.output.empty():
            lines.append(self.output.get())
        if lines:
            self.log.configure(state="normal")
            for tag, line in lines:
                if tag is None and re.search(r"Traceback|Error|error|failed", line):
                    tag = "problem"
                self.log.insert("end", line + "\n", tag or ())
            extra = int(self.log.index("end-1c").split(".")[0]) - LOG_LINES
            if extra > 0:
                self.log.delete("1.0", f"{extra + 1}.0")
            self.log.configure(state="disabled")
            self.log.see("end")
        self.after(1000, self.poll_log)

    def poll_map(self):
        try:
            mtime = LATEST_MAP.stat().st_mtime
            if mtime != self.map_mtime:
                image = Image.open(LATEST_MAP)
                image.thumbnail((260, 260))
                self.map_photo = ImageTk.PhotoImage(image)
                self.map_label.configure(image=self.map_photo, text="")
                self.map_mtime = mtime
        except (OSError, SyntaxError):       # missing, or caught half-written
            pass
        self.after(5000, self.poll_map)


# ---------------------------
# MAIN WINDOW
# ---------------------------

class App(ttk.Frame):
    """The filters bar, the tabs, and keeping the stats in step with the workbook."""

    def __init__(self, root):
        super().__init__(root)
        self.pack(fill="both", expand=True)
        bar = ttk.Frame(self, padding=(10, 8, 10, 4))
        bar.pack(fill="x")
        self.filters = {}
        for label, width in (("Season", 7), ("Mode", 10), ("Map", 14), ("Legend", 13), ("Period", 14)):
            ttk.Label(bar, text=label + ":").pack(side="left")
            box = ttk.Combobox(bar, state="readonly", width=width, values=PERIODS if label == "Period" else [ALL])
            box.set(PERIODS[0] if label == "Period" else ALL)
            box.pack(side="left", padx=(4, 12))
            box.bind("<<ComboboxSelected>>", lambda e: self.show())
            self.filters[label] = box
        ttk.Button(bar, text="Clear filters", command=self.clear_filters).pack(side="left")
        ttk.Button(bar, text="Reload", command=self.reload).pack(side="right")
        self.status = ttk.Label(self, text="Reading the workbooks...", foreground=MUTED, padding=(10, 2, 10, 4))
        self.status.pack(side="bottom", fill="x")

        tabs = ttk.Notebook(self)
        tabs.pack(fill="both", expand=True)
        self.watch = CaptureWatch()
        self.latest, self.overview, self.squad = LatestTab(tabs, self.watch), OverviewTab(tabs), SquadTab(tabs)
        self.charts, self.matches, self.maps = ChartsTab(tabs), MatchesTab(tabs), MapsTab(tabs)
        tabs.add(self.latest, text="  Latest Match  ")
        tabs.add(self.overview, text="  Overview  ")
        tabs.add(self.squad, text="  Squad  ")
        tabs.add(self.charts, text="  Charts  ")
        tabs.add(self.matches, text="  Matches  ")
        tabs.add(self.maps, text="  Maps  ")
        tabs.add(CaptureTab(tabs, self.watch), text="  Capture  ")
        tabs.add(Webhooks_Tab.WebhooksTab(tabs, {"background": SURFACE, "foreground": TEXT_COLOUR,
                                                 "insertbackground": TEXT_COLOUR, "relief": "flat",
                                                 "highlightthickness": 0}), text="  Webhooks  ")

        self.games, self.loaded_mtime, self.loading = [], None, False
        self.results = queue.Queue()
        self.reload()
        self.poll()

    def reload(self):
        if self.loading:
            return
        self.loading = True
        self.status.configure(text="Reading the workbooks...")

        def work():
            try:
                mtime = sources_saved()
                self.results.put((mtime, load_stats()))
            except (OSError, zipfile.BadZipFile, ET.ParseError, KeyError, ValueError) as e:   # e.g. mid-save
                self.results.put((None, e))

        threading.Thread(target=work, daemon=True).start()

    def poll(self):
        """Every couple of seconds: take a finished read, and re-read when the workbook changed."""
        while not self.results.empty():
            mtime, result = self.results.get()
            self.loading = False
            if mtime is None:
                self.status.configure(text=f"Couldn't read the workbooks ({result.__class__.__name__}), retrying...")
            else:
                self.loaded_mtime, self.games = mtime, result
                self.fill_filters()
                self.show()
        try:
            if not self.loading and sources_saved() != self.loaded_mtime:
                self.reload()
        except OSError:
            pass
        self.maps.poll()
        self.after(3000, self.poll)

    def fill_filters(self):
        self.filters["Season"].configure(values=[ALL] + [f"S{s}" for s in sorted({g["season"] for g in self.games},
                                                                                  reverse=True)])
        for label, field in (("Mode", "mode"), ("Map", "map"), ("Legend", "legend")):
            counts = Counter(g[field] for g in self.games if g[field])
            self.filters[label].configure(values=[ALL] + [name for name, _ in counts.most_common()])

    def clear_filters(self):
        for label, box in self.filters.items():
            box.set(PERIODS[0] if label == "Period" else ALL)
        self.show()

    def filtered(self, ignore_map=False):
        games = self.games
        if self.filters["Season"].get() != ALL:
            games = [g for g in games if f"S{g['season']}" == self.filters["Season"].get()]
        for label, field in (("Mode", "mode"), ("Map", "map"), ("Legend", "legend")):
            wanted = self.filters[label].get()
            if wanted != ALL and not (ignore_map and field == "map"):
                games = [g for g in games if g[field] == wanted]
        period, now = self.filters["Period"].get(), datetime.now()
        if period == "Today":
            games = [g for g in games if g["time"].date() == now.date()]
        elif period.startswith("Last") and period.endswith("days"):
            since = now - timedelta(days=int(period.split()[1]))
            games = [g for g in games if g["time"] >= since]
        elif period.startswith("Last"):
            games = games[:int(period.split()[1])]                   # newest first
        return games

    def show(self):
        games = self.filtered()
        self.latest.show(self.games)
        self.overview.show(games)
        self.squad.show(games)
        self.charts.show(games)
        self.matches.show(games)
        self.maps.show(self.filtered(ignore_map=True))
        shown = f"{len(games)} of {len(self.games)} games" if len(games) != len(self.games) else f"{len(games)} games"
        when = datetime.fromtimestamp(max(self.loaded_mtime)).strftime("%d %b %H:%M") if self.loaded_mtime else "?"
        self.status.configure(text=f"{shown} · workbook saved {when}")


def dark_theme(root):
    """Dark colours for every widget: ttk through the "clam" theme, plain Tk ones (the combobox drop-downs,
    message boxes) through the option database."""
    root.configure(background=BG)
    for pattern, value in (("*Background", BG), ("*Foreground", TEXT_COLOUR), ("*selectBackground", SELECTED),
                           ("*selectForeground", TEXT_COLOUR), ("*activeBackground", HOVER),
                           ("*activeForeground", TEXT_COLOUR), ("*highlightBackground", BG),
                           ("*TCombobox*Listbox.background", SURFACE), ("*TCombobox*Listbox.foreground", TEXT_COLOUR),
                           ("*TCombobox*Listbox.selectBackground", SELECTED)):
        root.option_add(pattern, value)
    style = ttk.Style()
    style.theme_use("clam")
    style.configure(".", background=BG, foreground=TEXT_COLOUR, fieldbackground=SURFACE, bordercolor=BORDER,
                    lightcolor=RAISED, darkcolor=BG, troughcolor=SURFACE, selectbackground=SELECTED,
                    selectforeground=TEXT_COLOUR, insertcolor=TEXT_COLOUR, arrowcolor=MUTED, focuscolor=BORDER)
    style.map(".", foreground=[("disabled", FAINT)])
    style.configure("TButton", background=RAISED, padding=(10, 4))
    style.map("TButton", background=[("disabled", BG), ("pressed", SELECTED), ("active", HOVER)])
    style.configure("Toolbutton", background=RAISED, padding=(10, 4))
    style.map("Toolbutton", background=[("selected", SELECTED), ("active", HOVER)])
    style.configure("TCombobox", background=RAISED, arrowcolor=TEXT_COLOUR)
    style.map("TCombobox", fieldbackground=[("readonly", SURFACE)], background=[("active", HOVER)],
              selectbackground=[("readonly", SURFACE)], selectforeground=[("readonly", TEXT_COLOUR)])
    style.configure("TSpinbox", background=RAISED, arrowcolor=TEXT_COLOUR)
    style.configure("TCheckbutton", indicatorbackground=SURFACE, indicatorforeground=TEXT_COLOUR)
    style.configure("TNotebook", background=BG, bordercolor=BORDER, tabmargins=(10, 4, 10, 0))
    style.configure("TNotebook.Tab", background=SURFACE, foreground=MUTED, bordercolor=BORDER, padding=(8, 4))
    style.map("TNotebook.Tab", background=[("selected", RAISED), ("active", HOVER)],
              foreground=[("selected", TEXT_COLOUR)], lightcolor=[("selected", ACCENT)])
    style.configure("TLabelframe", background=BG, bordercolor=BORDER)
    style.configure("TLabelframe.Label", background=BG, foreground=MUTED)
    style.configure("Treeview", background=SURFACE, fieldbackground=SURFACE, foreground=TEXT_COLOUR,
                    bordercolor=BORDER, rowheight=22)
    style.map("Treeview", background=[("selected", SELECTED)], foreground=[("selected", TEXT_COLOUR)])
    style.configure("Treeview.Heading", background=RAISED, foreground=TEXT_COLOUR, bordercolor=BORDER,
                    font=("TkDefaultFont", 9, "bold"))
    style.map("Treeview.Heading", background=[("active", HOVER)])
    style.configure("TScrollbar", background=RAISED, bordercolor=BG, troughcolor=BG, arrowcolor=MUTED)
    style.map("TScrollbar", background=[("active", HOVER)])
    style.configure("Sash", background=BORDER, bordercolor=BG, lightcolor=BORDER, darkcolor=BORDER)
    style.configure("TSeparator", background=BORDER)
    style.configure("Tile.TFrame", background=RAISED, relief="flat", borderwidth=0)
    style.configure("TileName.TLabel", background=RAISED, foreground=MUTED, font=("TkDefaultFont", 9))
    style.configure("TileValue.TLabel", background=RAISED, foreground=TEXT_COLOUR, font=("TkDefaultFont", 17, "bold"))
    style.configure("TileText.TLabel", background=RAISED, foreground=TEXT_COLOUR, font=("TkDefaultFont", 12, "bold"))
    style.configure("TileNote.TLabel", background=RAISED, foreground=FAINT, font=("TkDefaultFont", 8))


def main():
    root = tk.Tk()
    root.title("Apex Stat Tracker")
    root.geometry("1180x820")
    root.minsize(980, 680)
    dark_theme(root)
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
