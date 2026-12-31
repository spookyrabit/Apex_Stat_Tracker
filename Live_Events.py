"""
What happens to you in a match, seen while it's being played, for the webhooks (Webhooks.py).

Read from the full-size frame, once a second:
  - the counter row under "squads left": kills, assists, damage (each icon found, the digits right of it read)
  - the squads left number, left of its "SQUADS LEFT" (only while a webhook wants it)
  - the red cross beside your squad panel: knocked
  - "Show Player Banner" along the bottom (death camera / watching a teammate): dead
plus, from Stat_Capture: the match starting, the stats screen (match over) and the place on its banner.

What has fired is kept in the match folder (live_events.json), so a kill seen on many frames, or a restart of the
capture mid-match, never fires twice (and live_info.json keeps the legend / mode read). Does nothing at all while no webhook is switched on
(and no multi-kill clip is wanted: Stat_Capture.STREAK_CLIPS).
"""
import json
import os
import threading
from pathlib import Path

import cv2

from Screen_Detection import REFERENCES_FOLDER, crop
from Webhooks import MIXTAPE_MODES

STATE_FILE = "live_events.json"
INFO_FILE = "live_info.json"      # {legend} {mode} {map} as read off legend select, kept for a restart mid-match
QUICK_STATS = "stats_quick.json"  # (Extract_Stats.QUICK_STATS) the match's first read, with its mode, once it's over
# The legend select read (on the side, one at a time): at the match's start, again every INFO_RETRY_SECONDS while the
# mode is still unknown (the shots not saved yet, an OCR miss), at most INFO_TRIES times; on the stats screen the mode
# is taken from QUICK_STATS when it's there. A place / win waits up to INFO_WAIT_SECONDS for a read still running
INFO_TRIES = 3
INFO_RETRY_SECONDS = 20
INFO_WAIT_SECONDS = 10
SAMPLE_SECONDS = 1.0
# Boxes are [x1, y1, x2, y2] in 1920x1080 pixels
COUNTER_ROW = (1440, 90, 1860, 126)
KNOCKED_BOX = (420, 930, 480, 1010)
DEATH_BOX = (100, 1025, 520, 1080)
# icon -> (match score it needs, where its digits start / end, from the icon's left edge). The damage icon's template
# stops short of its burst, so its digits start a little further on
COUNTERS = {"kills": (0.75, 24, 54), "assists": (0.75, 31, 67), "damage": (0.75, 29, 92)}
TEXT_MATCH = 0.8
# "SQUADS LEFT" (Screen_Detection's in_game anchor, a 960-wide picture: doubled), looked for in SQUADS_BOX; its number
# is the digits from SQUADS_DIGITS[0] px left of the text's box to SQUADS_DIGITS[1] px into it. 1 to SQUADS_MOST only
SQUADS_BOX = (1560, 36, 1760, 100)
SQUADS_MATCH = 0.6
SQUADS_DIGITS = (42, 2)
SQUADS_MOST = 30
SAME_DIGITS = 3              # this few pixels of the digits' black-and-white picture changed: same number, not read again
# More than this in one go never fires: a misread (an assist "1" and the edge left of it read "21", "71"), or a counter
# that was out of sight for a while. Held for RESYNC_READS reads running, it's taken as the number, quietly
MAX_STEP = {"kills": 3, "assists": 3, "damage": 1000, "squads_left": 5}      # (squads left: this many fewer)
RESYNC_READS = 10
ALIVE_AGAIN_SECONDS = 5        # in game with no death prompt this long: respawned
UP_AGAIN_SECONDS = 3           # no red cross this long: picked up (the next knock is a new one)

# ---------------------------
# READING THE FRAME
# ---------------------------

class HudReader:
    def __init__(self, read_line=None):
        self.templates = {name: cv2.imread(str(REFERENCES_FOLDER / f"live__{name}.png"), cv2.IMREAD_GRAYSCALE)
                          for name in (*COUNTERS, "knocked", "death")}
        squads = cv2.imread(str(REFERENCES_FOLDER / "in_game__squads_left.png"), cv2.IMREAD_GRAYSCALE)
        self.templates["squads_left"] = None if squads is None else cv2.resize(squads, None, fx=2, fy=2)
        self._read_line = read_line
        self.last = {}               # counter -> (its digits in black and white, what they read)

    def read_line(self, image):
        if self._read_line is None:
            from Extract_Stats import read_line
            self._read_line = read_line
        return self._read_line(image)

    @staticmethod
    def full_hd(frame):
        if frame.shape[1] != 1920:
            frame = cv2.resize(frame, (1920, round(1920 * frame.shape[0] / frame.shape[1])))
        return frame

    def find(self, frame, name, box):
        """(score, x, y) of the best spot for a template inside a box."""
        region = cv2.cvtColor(crop(frame, box), cv2.COLOR_BGR2GRAY)
        ref = self.templates[name]
        if ref is None or region.std() < 4:
            return 0.0, 0, 0
        _, score, _, spot = cv2.minMaxLoc(cv2.matchTemplate(region, ref, cv2.TM_CCOEFF_NORMED))
        return score, box[0] + spot[0], box[1] + spot[1]

    def knocked(self, frame):
        return self.find(self.full_hd(frame), "knocked", KNOCKED_BOX)[0] >= TEXT_MATCH

    def dead(self, frame):
        return self.find(self.full_hd(frame), "death", DEATH_BOX)[0] >= TEXT_MATCH

    def counters(self, frame, anew=()):
        """{"kills": n, ...} for the counters on screen (none before your first damage). `anew`: the ones to read again
        even if their digits look the same (a second opinion, not the first one repeated)."""
        frame = self.full_hd(frame)
        out = {}
        for name, (need, start, end) in COUNTERS.items():
            score, x, y = self.find(frame, name, COUNTER_ROW)
            if score < need:
                continue
            h = self.templates[name].shape[0]
            digits = crop(frame, (x + start, y - 2, x + end, y + h + 2))
            if name in anew:
                self.last.pop(name, None)
            value = self.value(name, digits)
            if value is not None:
                out[name] = value
        return out

    def squads_left(self, frame, anew=False):
        """The squads left number, or None (not on screen, not read). `anew`: read again even if it looks the same."""
        frame = self.full_hd(frame)
        score, x, y = self.find(frame, "squads_left", SQUADS_BOX)
        if score < SQUADS_MATCH:
            return None
        h = self.templates["squads_left"].shape[0]
        digits = crop(frame, (x - SQUADS_DIGITS[0], y, x + SQUADS_DIGITS[1], y + h))
        if anew:
            self.last.pop("squads_left", None)
        value = self.value("squads_left", digits)
        return value if value is not None and 1 <= value <= SQUADS_MOST else None

    def value(self, name, digits):
        """The number in a counter's digit crop; OCR only when the digits have changed (it's most of the work)."""
        white = cv2.cvtColor(digits, cv2.COLOR_BGR2GRAY) > 190
        seen = self.last.get(name)
        if seen and seen[0].shape == white.shape and (seen[0] != white).sum() <= SAME_DIGITS:
            return seen[1]
        text = self.read_line(digits)
        value = self.number(text)
        if value is not None or not text:         # (not a number, "#1" or "V": looked at again next time)
            self.last[name] = (white, value)
        return value

    @staticmethod
    def number(text):
        from Extract_Stats import DIGIT_FIXES
        text = text.translate(DIGIT_FIXES).strip("/\\|-_.,")
        digits = ""
        for c in text:                       # leading digits only: the box's slanted edge can read as a stroke
            if not c.isdigit():
                break
            digits += c
        return int(digits) if digits and len(digits) <= 5 else None

# ---------------------------
# EVENTS
# ---------------------------

class LiveEvents:
    """Stat_Capture calls these; `dispatcher` (Webhooks.Dispatcher) gets the events."""

    def __init__(self, dispatcher, reader=None, live=None):
        self.dispatcher = dispatcher
        self.reader = reader or HudReader()
        self.live = live              # Match_Map.LiveMap, for {map}
        self.folder = None
        self.state = None
        self.info = {}
        self.reading = None           # the legend select read's thread (one at a time, also across matches)
        self.held = None              # (events, when): a place waiting for the mode read (release)
        self.broken = set()
        self.on_kill = None           # Stat_Capture's multi-kill clips (STREAK_CLIPS): told (kills, when) each time

    def active(self):
        return self.dispatcher.active() or self.on_kill is not None

    # --- state ---

    def open(self, match, when):
        """The match's state (read back after a restart)."""
        if match.folder == self.folder:
            return
        if self.folder is not None:
            self.release(None)                 # (a place still waiting for the last match's mode: sent as it is)
        self.folder = match.folder
        try:
            self.info = json.loads((match.folder / INFO_FILE).read_text())
        except (OSError, ValueError):
            self.info = {}
        self.asked = "mode" in self.info      # no more legend select reads: the mode is known (or tries ran out)
        self.tries, self.last_try, self.held = 0, None, None
        self.candidate, self.confirm, self.last_sample = {}, False, None
        self.far = {}                # counter -> (a value too far on to fire, reads running)
        self.knock_seen = self.alive_since = None
        try:
            self.state = json.loads((match.folder / STATE_FILE).read_text())
        except (OSError, ValueError):
            # Nothing kept: a match only just under way counts from zero; one joined half way (webhooks switched on
            # mid-match) takes what's on screen as already said
            fresh = match.jumped_at is None or (when - match.jumped_at).total_seconds() < 10
            self.state = {"kills": 0 if fresh else None, "assists": 0 if fresh else None,
                          "damage": 0 if fresh else None, "squads_left": None, "knocked": False, "dead": False,
                          "fired": [] if fresh else ["match_start"], "adopt": not fresh}

    def write(self):
        tmp = self.folder / (STATE_FILE + ".tmp")
        tmp.write_text(json.dumps(self.state))
        os.replace(tmp, self.folder / STATE_FILE)

    def emit(self, events):
        if not events:
            return
        info = dict(self.info, match=self.folder.name)
        if self.live and self.live.last_map:
            info.setdefault("map", self.live.last_map)
        for e in events:
            for name in ("kills", "assists", "damage", "squads_left"):
                if name not in e and self.state.get(name) is not None:
                    e[name] = self.state[name]
        self.dispatcher.emit(events, info)

    def once(self, key):
        if key in self.state["fired"]:
            return False
        self.state["fired"].append(key)
        self.write()
        return True

    # --- from the capture ---

    def look(self, grab, when, screen, match):
        """Every poll. `grab()` gives the full-size frame (only asked for once a second)."""
        if self.held:
            self.release(when)                 # (also once the stats screen is gone)
        if match is None or match.finished or not self.active():
            return
        self.open(match, when)
        if screen in ("dropship", "in_game") and self.once("match_start"):
            self.emit([{"event": "match_start"}])
        # (also after a restart that came before the read was done, or a webhook that wants it added mid-match)
        if not self.asked and "match_start" in self.state["fired"]:
            self.read_info(match, when)
        if match.jumped_at is None and screen != "in_game":
            return
        # (the last death is often on screen for one poll only before the stats screen: looked at straight away)
        just_died = screen == "spectate" and not self.state["dead"]
        if not self.confirm and not just_died and self.last_sample and when.second == self.last_sample.second \
                and (when - self.last_sample).total_seconds() < SAMPLE_SECONDS:
            return
        self.last_sample, self.confirm = when, False       # (on the second, so the minimap's grab is shared)
        frame = grab()
        events = []
        dead = screen == "spectate" or self.reader.dead(frame)
        knocked = not dead and self.reader.knocked(frame)
        before = json.dumps(self.state)
        if self.state.pop("adopt", False):
            self.state["dead"], self.state["knocked"] = dead, knocked
        if dead:
            self.alive_since = None
            if not self.state["dead"]:
                self.state.update(dead=True, knocked=False)
                events.append({"event": "death"})
        elif self.state["dead"]:
            if screen != "in_game":
                self.alive_since = None
            else:
                self.alive_since = self.alive_since or when
                if (when - self.alive_since).total_seconds() >= ALIVE_AGAIN_SECONDS:
                    self.state["dead"] = False
        if knocked:
            self.knock_seen = when
            if not self.state["knocked"] and not self.state["dead"]:
                self.state["knocked"] = True
                events.append({"event": "knocked"})
        elif self.state["knocked"] and screen == "in_game":
            self.knock_seen = self.knock_seen or when
            if (when - self.knock_seen).total_seconds() >= UP_AGAIN_SECONDS:
                self.state["knocked"] = False
        if screen == "in_game" and not dead and not self.state["dead"]:       # (not a teammate's numbers)
            anew = {*self.candidate, *self.far}
            read = self.reader.counters(frame, anew=anew)
            if self.wants_squads():
                squads = self.reader.squads_left(frame, anew="squads_left" in anew)
                if squads is not None:
                    read["squads_left"] = squads
            events += self.count(read)
        if json.dumps(self.state) != before:
            self.write()
        self.emit(events)
        kills = sum(e["event"] == "kill" for e in events)
        if kills and self.on_kill:
            self.on_kill(kills, when)

    def wants_squads(self):
        """Squads left is read only for a webhook that wants it, and not in Mixtape (it has no squads left)."""
        return (self.dispatcher.wants("squads_left") or self.dispatcher.uses("squads_left")) \
            and self.info.get("mode") not in MIXTAPE_MODES

    def count(self, read):
        """A counter's new value counts once two frames running read it (the second is grabbed straight away).
        Squads left counts down: one "squads_left" event each time it drops."""
        events = []
        for name, value in read.items():
            old = self.state.get(name)
            down = -1 if name == "squads_left" else 1
            if old is not None and (value - old) * down > MAX_STEP[name]:
                self.candidate.pop(name, None)
                before, reads = self.far.get(name, (value, 0))
                reads = reads + 1 if 0 <= (value - before) * down <= MAX_STEP[name] else 1
                self.far[name] = (value, reads)
                if reads >= RESYNC_READS:
                    del self.far[name]
                    self.state[name] = value
                continue
            self.far.pop(name, None)
            if old is not None and (value - old) * down <= 0:
                self.candidate.pop(name, None)
                continue
            if self.candidate.get(name) != value:
                self.candidate[name] = value
                self.confirm = True
                continue
            del self.candidate[name]
            self.state[name] = value
            if old is None:
                continue
            if name == "squads_left":
                events.append({"event": "squads_left", "squads_left": value, "old": old})
            elif name == "damage":
                events.append({"event": "damage", "damage": value, "old": old})
            else:
                event = name[:-1]             # "kills" -> "kill": one each, so none is skipped
                events += [{"event": event, name: n, "old": n - 1} for n in range(old + 1, value + 1)]
        return events

    # (a match whose battle royale HUD was never seen is a Mixtape game: "#2" there can be the last place, 2026-12-27
    # 05:23's Gun Run would have got the top 3 Crown)

    def match_over(self, match, when):
        """The stats screen is up."""
        if match.jumped_at is None or not self.active():
            return
        self.open(match, when)
        if not self.asked:
            self.quick_mode(match)
            self.read_info(match)              # (a try left: once more, straight away)
        if self.once("match_end"):
            self.emit([{"event": "match_end"}])
        self.release(when)

    def placement(self, match, place, when):
        if place is None or match.jumped_at is None or not self.active():
            return
        self.open(match, when)
        if self.once("placement"):
            events = [{"event": "placement", "placement": place}]
            if place == 1:
                events.append({"event": "win", "placement": 1})
            if self.busy() and "mode" not in self.info:
                self.held = (events, when)     # (a "win · Ranked" needs the mode: sent once the read is done)
            else:
                self.emit(events)

    def release(self, when):
        """The place held for a read: sent once the read is done, or after INFO_WAIT_SECONDS (`when` None: now)."""
        if not self.held or (when is not None and self.busy()
                             and (when - self.held[1]).total_seconds() < INFO_WAIT_SECONDS):
            return
        events, self.held = self.held[0], None
        self.emit(events)

    def busy(self):
        return self.reading is not None and self.reading.is_alive()

    def quick_mode(self, match):
        """The mode from the match's first read (QUICK_STATS), if it's there yet."""
        try:
            mode = json.loads((match.folder / QUICK_STATS).read_text()).get("mode")
        except (OSError, ValueError, AttributeError):
            return
        if mode and not self.busy():           # (a read still running writes the file too)
            self.info["mode"] = mode
            (match.folder / INFO_FILE).write_text(json.dumps(self.info))
            self.asked = True

    def read_info(self, match, when=None):
        """{legend} and {mode} from the legend select shots, read on the side (OCR, a second or two), one read at a
        time, again until the mode reads (INFO_TRIES). Until then the mode is unknown: Ranked webhooks don't fire,
        "Not Ranked" ones do (Webhooks.fits_mode). `when` None: no wait since the last try."""
        if "mode" in self.info or self.tries >= INFO_TRIES:
            self.asked = not self.busy()       # (the last read's answer is still to come)
            return
        if self.busy() or not (self.dispatcher.uses("legend", "mode", "map") or self.dispatcher.mode_rules()):
            return
        if when is not None and self.last_try is not None \
                and (when - self.last_try).total_seconds() < INFO_RETRY_SECONDS:
            return
        self.tries, self.last_try = self.tries + 1, when
        info, folder, events = self.info, match.folder, list(match.events)

        def read():
            try:
                from Extract_Stats import is_me, read_legend_select
                picks = read_legend_select(folder, events) or {}
                mine = next((p for p in picks.get("squad", []) if is_me(p.get("name", ""))), {})
                info.update({k: v for k, v in (("legend", mine.get("legend")), ("mode", picks.get("mode")),
                                               ("map", picks.get("map"))) if v})
                if info:
                    (folder / INFO_FILE).write_text(json.dumps(info))
            except Exception as e:
                print(f"Webhooks: legend / mode not read ({e.__class__.__name__}: {e})")

        self.reading = threading.Thread(target=read, daemon=True, name="webhook-info")
        self.reading.start()
