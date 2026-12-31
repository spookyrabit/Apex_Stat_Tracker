"""The window's Latest Match tab (Control_Panel.py): the newest match, its live map, squad and stats."""
import json
import shutil
import subprocess
import time
import zlib
import tkinter as tk
from datetime import datetime, timedelta
from tkinter import ttk

import Extract_Stats
import Movement
import Screen_Notes
import Seasons

from Panel_Common import (
    ACCENT, ALERT_AMBER, BG, CAPTURES, FAINT, HERE, LATEST_MAP, LATEST_ZOOM, LIVE_RINGS, MATCH_FOLDER, MUTED, PYTHON,
    FittedImage, Table, fmt_num, fmt_pct, fmt_time, is_ranked, lobby_position, lobby_standing, seconds, summary, text)
from Capture_Tab import capture_problem, match_folders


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


