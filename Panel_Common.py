"""What the window's tabs share (Control_Panel.py): settings, reading the workbooks, numbers, widgets."""
import csv
import math
import re
import subprocess
import time
import tkinter as tk
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from tkinter import messagebox, ttk

from PIL import Image, ImageTk

import Extract_Stats
import Map_View
import Movement
import Seasons


# ---------------------------
# CONFIGURATION
# ---------------------------

HERE = Path(__file__).parent
PYTHON = HERE / ".venv" / "bin" / "python"
CAPTURES = HERE / "Captures"
LOG = CAPTURES / "capture.log"
LATEST_MAP = HERE / "Latest Match Map.png"
LATEST_ZOOM = HERE / "Latest Match Map Zoomed.png"
LIVE_RINGS = CAPTURES / "live_rings.json"     # the live map's rings (Match_Map.LiveMap), for the endgame guess
MAPS = HERE / "Maps"
SERVICE = "apex-stat-capture"
RESTART_LATER = "apex-restart-later"     # the unit the README uses for ./restart_capture.sh --after-match
OBS_LOST = ("Waiting for OBS", "Lost OBS")   # capture.log lines (Stat_Capture.connect_obs / main): OBS isn't answering...
OBS_BACK = "Connected to OBS"                # ...and this one when it does
LOG_TAIL_BYTES = 256 * 1024                  # how much of capture.log's end is looked at for those
ALERT_RED, ALERT_AMBER = "#b3261e", "#8a6100"    # the Latest Match tab's capture banner
LOG_LINES = 600                          # capture.log lines kept in the window
MATCH_FOLDER = re.compile(r"\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}$")

# Past Games columns (letters as in the README) -> field names used here
GAME_COLUMNS = {"A": "placement", "B": "squad_kills", "C": "kills", "D": "assists", "E": "knocks", "F": "survival",
                "G": "revives", "H": "respawns", "I": "damage", "J": "legend", "K": "time", "L": "damage_share",
                "M": "death_zone", "O": "mode", "P": "map", "Q": "friends", "R": "mate_1", "S": "mate_2",
                "T": "entry", "U": "poi", "V": "contested", "W": "rank_distribution", "X": "lobby_position", "AA": "percentile", "AB": "skill",
                "AH": "rp", "AI": "rp_real"}
# Layers on the Maps tab, bottom to top, stacked over the map: file in Maps/<Map>/ (transparent, Heatmap.Layer), button,
# what it shows, on at first. A new layer: draw it with Heatmap.Layer, add it here. POI names go on top of them all.
# A layer file is a picture (what's smooth) and marks (shapes: Map_View); each can be its own button. Bottom to top:
# (file in Maps/<Map>/, part: "picture" / "marks" / "both", group (buttons side by side under one name) or None,
# button, what it shows, on at first). A new layer: draw it with Heatmap.Layer, add it here. POI names go on top.
MAP_LAYERS = [("layer_land.png", "picture", "Ring land", "Areas",
               "Ring land areas: where players can go (the endgame guess's land). White = where your squads and the "
               "players you spectated after them walked (skydives, jump towers and balloons left out). Green = playable: "
               "where 8+ games walked nearby, only right next to a path, so mountains and walls your squads go round are "
               "out; dim green = quiet (fewer games nearby), counted playable. Red = the map's thick walls / tall buildings "
               "(E-District's purple): not playable unless a path is on them. Blue = gaps the route may cross.", False),
              ("layer_land.png", "marks", "Ring land", "Line",
               "Ring land line: yellow = the last ring's centre can be inside it (70%+ of the ring on playable ground, not "
               "on a wall).", False),
              ("layer_heatmap.png", "picture", "Heatmap", "Heat",
               "Heat: how many player-trips passed each spot (your whole squad and the players you spectated after it "
               "was out, on foot): blue = sometimes, red = most often.", True),
              ("layer_heatmap.png", "marks", "Heatmap", "Landings",
               "Landings: a green dot where your squad landed, every game.", True),
              ("layer_rings.png", "both", None, "Endgame rings",
               "Endgame rings: where endgames ended up (the last 3 ring sizes, one colour per round). Thin line = one "
               "game's ring; a filled blob + number = that many games' rings in the same spot.", False),
              ("layer_deaths.png", "picture", "Deaths", "Heat",
               "Deaths heat: where you went down for good (red; wins left out).", False),
              ("layer_deaths.png", "marks", "Deaths", "Spots",
               "Death spots: a red dot where you died, a small orange dot where you were downed and came back.", False),
              ("layer_ring_sizes.png", "marks", None, "Ring sizes",
               "Ring sizes: one of your endgames at a time (a new one every 4 s): its rings at their round's set size, "
               "each with its round and metres; the map's sizes top left.", False)]
# Item layers (Heatmap.item_heatmaps): their own buttons on the Maps tab, each showing the item's icon (Match_Map.draw_item)
ITEM_LAYERS = [("layer_care_package.png", "care_package", "Care Packages",
                "Care Packages: where they turned up in your games (off the map and minimaps, read from 2026-11-05 on: "
                "S31's marker and the orange circle). White heat = more games there, a dot on each one."),
               ("layer_stronghold.png", "stronghold", "Strongholds",
                "Strongholds: where they were in your games (read from 2026-11-05 on). Pink-red heat = more games there, "
                "a dot on each one."),
               ("layer_evo_harvester.png", "evo_harvester", "Evo Harvesters",
                "Evo Harvesters: where they were in your games (off the minimaps). Yellow heat = more games there, a dot "
                "on each one.")]
MAP_DIM = 0.45                     # the map under the layers is darkened this much, so they stand out
LAYER_VIEWS = CAPTURES / ".notes" / "maps"     # the stacked map as an SVG (Open in browser)
PERIODS = ["All time", "Today", "Last 7 days", "Last 30 days", "Last 50 games", "Last 200 games"]
ALL = "All"

# Dark theme
BG = "#16181d"            # window
SURFACE = "#1d2027"       # tables, inputs, the log
RAISED = "#272b34"        # tiles, buttons, headings
HOVER = "#323743"
BORDER = "#3a3f4b"
TEXT_COLOUR = "#e4e7ed"
MUTED = "#a3aab7"         # secondary text
FAINT = "#727a88"         # hints
ACCENT = "#5b9cf0"
SELECTED = "#2d5288"
ROW_ALT = "#22262e"       # every other table row


# ---------------------------
# READING THE WORKBOOK
# ---------------------------

TABLE = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"
OFFICE = "{urn:oasis:names:tc:opendocument:xmlns:office:1.0}"
TEXT = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"


def cell_value(cell):
    """A cell as Python: number, datetime, seconds (durations), or text."""
    kind = cell.get(OFFICE + "value-type")
    if kind in ("float", "percentage", "currency"):
        return float(cell.get(OFFICE + "value"))
    if kind == "date":
        return datetime.fromisoformat(cell.get(OFFICE + "date-value"))
    if kind == "time":
        h, m, s = re.match(r"-?PT(\d+)H(\d+)M([\d.]+)S", cell.get(OFFICE + "time-value")).groups()
        return int(h) * 3600 + int(m) * 60 + float(s)
    text = "\n".join("".join(p.itertext()) for p in cell.findall(TEXT + "p"))
    return text or None


WORKBOOK_CACHE = CAPTURES / ".notes" / "workbooks"   # each workbook's cells, parsed (~1.3 s a workbook to read)


def read_workbook(path):
    """{tab name: [row values]} from the .ods, kept parsed in WORKBOOK_CACHE until the file changes (only this
    season's workbook changes, after each match)."""
    import pickle
    path = Path(path)
    stamp = (path.stat().st_size, path.stat().st_mtime_ns)
    cache = WORKBOOK_CACHE / f"{path.stem}.pickle"
    try:
        saved_stamp, tabs = pickle.loads(cache.read_bytes())
        if saved_stamp == stamp:
            return tabs
    except (OSError, EOFError, pickle.UnpicklingError, ValueError):
        pass
    tabs = parse_workbook(path)
    try:
        WORKBOOK_CACHE.mkdir(parents=True, exist_ok=True)
        tmp = cache.with_name(f".{cache.name}.tmp")
        tmp.write_bytes(pickle.dumps((stamp, tabs)))
        tmp.replace(cache)
    except OSError:
        pass
    return tabs


def parse_workbook(path):
    """{tab name: [row values]} from the .ods (it's a zip with the cells in content.xml)."""
    tabs = {}
    with zipfile.ZipFile(path) as z, z.open("content.xml") as f:
        for _, el in ET.iterparse(f):
            if el.tag != TABLE + "table":
                continue
            rows = []
            for row in el.iter(TABLE + "table-row"):
                values = []
                for cell in row:
                    if cell.tag in (TABLE + "table-cell", TABLE + "covered-table-cell"):
                        values += [cell_value(cell)] * min(int(cell.get(TABLE + "number-columns-repeated", 1)), 64)
                while values and values[-1] is None:
                    values.pop()
                rows += [values] * (min(int(row.get(TABLE + "number-rows-repeated", 1)), 2) if values else 1)
            tabs[el.get(TABLE + "name")] = rows
            el.clear()
    return tabs


def column_index(letters):
    index = 0
    for ch in letters:
        index = index * 26 + ord(ch) - 64
    return index - 1


def sources():
    """Every file the games come from: each season's workbook, and the past seasons' table."""
    return list(Seasons.workbooks().values()) + ([Seasons.PAST_GAMES] if Seasons.PAST_GAMES.exists() else [])


def sources_saved():
    """When the files were last saved (to notice a change)."""
    return tuple(path.stat().st_mtime for path in sources())


def load_stats():
    """Every game of every season as a dict (newest first): the season workbooks' Past Games, each with its squad
    from Squad Stats when the match was captured, and the past seasons from your Google Sheets."""
    games = []
    for season, path in Seasons.workbooks().items():
        games += load_workbook(path, season)
    games += load_past_seasons()
    games.sort(key=lambda g: g["time"], reverse=True)
    name_players(games)
    add_measures(games)
    add_movement(games)
    return games


MOVEMENT = ("glide", "ship_m", "ship_s", "walked", "pace", "spread", "together", "alone", "death_gap", "last_up")


def add_movement(games):
    """From each captured match's trails.json (Movement.py, cached): "glide" (m from your jump to where you landed;
    None in Ranked - Dropzone), "ship_m" / "ship_s" (how far the dropship had flown over the map when you jumped /
    s from the dropship screen to the jump), "walked" (m on foot after landing), "pace" (m a minute of that), "spread" (m to your
    nearest teammate, the game's median), "together" / "alone" (share of the game within Movement.TOGETHER_M of one
    / further than Movement.ALONE_M from all), "death_gap" (m to your nearest teammate in your last fight) and
    "last_up" (no teammate seen in it). A win has no last fight: its trails.json "death" is just where you were."""
    found = Movement.for_matches([g["match"] for g in games if g["match"]])
    for g in games:
        m = found.get(g["match"]) or {}
        g.update({key: m.get(key) for key in MOVEMENT})
        if g["placement"] == 1:
            g["death_gap"] = g["last_up"] = None
        g["together_pct"] = g["together"] * 100 if g["together"] is not None else None     # 0-100, for grouping
        squad_movement(g["squad"], m.get("players") or [])


PLAYER_MOVEMENT = ("walked", "pace", "spread", "together", "gap_me", "near_me")
TRAIL_NAME_MATCH = 0.6          # name_similarity a squad panel name (trails.json) needs to an end card name


def squad_movement(squad, tracked):
    """Each Squad Stats row gets its player's movement (Movement.py "players"): you by Is Me, a teammate by the
    squad panel name closest to the end card's (each trail used once) - or, when the panel's name wasn't read
    ("Teammate (green)"), the one trail left for the one teammate left - and "kp", their kill participation."""
    left = [t for t in tracked if not t.get("is_me")]
    found = {}
    for i, p in enumerate(squad):
        if p.get("Is Me") == "Yes":
            found[i] = next((t for t in tracked if t.get("is_me")), {})
            continue
        scored = [(Extract_Stats.name_similarity(p.get("Player"), t.get("name")), t) for t in left]
        score, numbers = max(scored, key=lambda st: st[0], default=(0, {}))
        if score >= TRAIL_NAME_MATCH:
            left.remove(numbers)
            found[i] = numbers
    unmatched = [i for i, p in enumerate(squad) if i not in found]
    if len(unmatched) == 1 and len(left) == 1:
        found[unmatched[0]] = left[0]
    for i, p in enumerate(squad):
        p.update({key: found.get(i, {}).get(key) for key in PLAYER_MOVEMENT})
        parts = [p.get(k) for k in ("Kills", "Assists", "Squad Kills")]
        p["kp"] = (min((parts[0] + parts[1]) / parts[2], 1.0)
                   if all(isinstance(v, (int, float)) for v in parts) and parts[2] > 0 else None)


def load_past_seasons():
    """The past seasons from Past_Seasons/past_games.csv (made by Past_Seasons.py), in the same shape as the
    workbook's games (no squads: they weren't captured)."""
    if not Seasons.PAST_GAMES.exists():
        return []
    games = []
    with open(Seasons.PAST_GAMES, newline="") as f:
        for row in csv.DictReader(f):
            g = {field: None for field in GAME_COLUMNS.values()}
            for field, value in row.items():
                if field in g:
                    g[field] = value or None
            for field in ("placement", "squad_kills", "kills", "assists", "knocks", "survival", "revives",
                          "respawns", "damage", "entry", "rp", "rp_real", "skill"):
                g[field] = float(g[field]) if g[field] else None
            g.update(time=datetime.fromisoformat(row["time"]), season=int(row["season"]),
                     date_only=row["date_only"] == "1", squad=[], match=None)
            g["mates"] = [m for m in (g["mate_1"], g["mate_2"]) if m and m != "Empty"]
            games.append(g)
    return games


def load_workbook(path, season):
    tabs = read_workbook(path)
    squads = defaultdict(list)
    squad_rows = tabs.get("Squad Stats", [])
    header = squad_rows[0] if squad_rows else []
    for row in squad_rows[1:]:
        player = dict(zip(header, row + [None] * (len(header) - len(row))))     # blank cells at the end aren't read
        if isinstance(player.get("Time"), datetime):
            squads[player["Time"].replace(microsecond=0)].append(player)
    games = []
    for row in tabs.get("Past Games", [])[1:]:
        if not row or not isinstance(row[0], float):
            continue
        g = {field: row[column_index(col)] if column_index(col) < len(row) else None
             for col, field in GAME_COLUMNS.items()}
        if not isinstance(g["time"], datetime):
            continue
        g["mates"] = [m for m in (g["mate_1"], g["mate_2"]) if isinstance(m, str) and m != "Empty"]
        g["squad"] = sorted(squads.get(g["time"].replace(microsecond=0), []), key=lambda p: p.get("Slot") or 0)
        g["match"] = g["squad"][0]["Match"] if g["squad"] else None
        g["season"], g["date_only"] = season, False
        if not g["match"]:              # hand-typed rows used L for a 0 / 1 / 2 mark, not a share of damage
            g["damage_share"] = None
        games.append(g)
    return games


def name_players(games):
    """Give every Squad Stats row a steady player name ("who": "You", or the commonest spelling of that tag;
    the end card cuts names off and OCR slips letters, so "nutzenhar" is "nutzenhammer"), who else was in
    the squad ("with"), whether they're a friend, and whether they did the most damage in the squad ("top")."""
    spellings = Counter(p["Player"] for g in games for p in g["squad"] if p.get("Is Me") != "Yes" and p.get("Player"))
    groups = []                     # spellings of one tag, commonest first
    for name, _ in spellings.most_common():
        group = next((g for g in groups if any(Extract_Stats.names_alike(name, n) for n in g)), None)
        group.append(name) if group else groups.append([name])
    steady = {name: g[0] for g in groups for name in g}
    friends = list(Extract_Stats.FRIENDS)
    for g in games:
        top = max((p.get("Damage") or 0 for p in g["squad"]), default=0)
        for p in g["squad"]:
            p["who"] = "You" if p.get("Is Me") == "Yes" else steady.get(p.get("Player"), "(no name)")
            p["friend"] = p["who"] != "You" and any(Extract_Stats.names_alike(p["who"], f) for f in friends)
            p["top"] = bool(top) and (p.get("Damage") or 0) == top
        for p in g["squad"]:
            p["with"] = [q["who"] for q in g["squad"] if q is not p]


TIERS = Extract_Stats.RANKS              # Rookie ... Apex Predator: tier 0-7
DIVISIONS = ["IV", "III", "II", "I"]     # a quarter of a tier each


def rank_value(rank):
    """A rank as a number: "Silver III" -> 2.25 (the tier, plus a quarter per division above IV)."""
    if not isinstance(rank, str):
        return None
    if rank in TIERS:                    # Master, Apex Predator: no divisions
        return float(TIERS.index(rank))
    tier, _, division = rank.rpartition(" ")
    if tier not in TIERS or division not in DIVISIONS:
        return None
    return TIERS.index(tier) + DIVISIONS.index(division) / 4


def rank_name(value):
    """2.25 -> "Silver III" (rank_value backwards)."""
    tier = min(int(value + 1e-9), len(TIERS) - 1)
    if TIERS[tier] in ("Master", "Apex Predator"):
        return TIERS[tier]
    return f"{TIERS[tier]} {DIVISIONS[min(int((value - tier) * 4 + 1e-9), 3)]}"


def lobby_counts(distribution):
    """"Bronze 3, Silver 17" -> [(1, 3), (2, 17)]: (tier index, squads) off the Rank Distribution cell."""
    return [(TIERS.index(t.strip()), int(n)) for t, n in re.findall(r"([A-Za-z ]+?)\s+(\d+)", distribution or "")
            if t.strip() in TIERS]


def lobby_rank(distribution):
    """"Bronze 3, Silver 17" -> 2.35 (about Silver III): the Ranked lobby's average rank, each squad counted once.
    The bar only has tiers, so each counts as the middle of its tier (Silver = 2.5, rank_value's Silver II)."""
    counts = lobby_counts(distribution)
    total = sum(n for _, n in counts)
    return sum((t + 0.5) * n for t, n in counts) / total if total else None


def lobby_standing(rank, distribution):
    """Where a player's rank sits among the Ranked lobby's squads: ("Gold IV", "Silver 3, Gold 17") ->
    "3 below · 17 Gold · 0 above". The bar only has tiers, so it's squads in lower tiers, the player's, higher ones."""
    value, counts = rank_value(rank), lobby_counts(distribution)
    if value is None or not counts:
        return ""
    tier = int(value + 1e-9)
    below = sum(n for t, n in counts if t < tier)
    same = sum(n for t, n in counts if t == tier)
    above = sum(n for t, n in counts if t > tier)
    return f"{below} below · {same} {TIERS[tier]} · {above} above"


def percentile_parts(value):
    """The skill graph as the Percentile column has it: "75-80-95" (band start, your team, band end; S28 on), or
    just your team's (S27)."""
    if isinstance(value, (int, float)):
        return [float(value)]
    return [float(p) for p in re.findall(r"\d+(?:\.\d+)?", value or "")]


def add_measures(games):
    """What the Charts tab can sort games by, worked out once per game: your team's percentile and the lobby's
    Skill (the workbook's; else from the percentile, as its formula does; Ranked: its Lobby Position), the Ranked
    lobby's average tier, your rank and your squad's average rank (S31 on)."""
    for g in games:
        # Ranked RP: the real number off the EXPERIENCE tab (AI Real RP) when it was shown, else the workbook's
        # estimate (AH, from placement and kills); rp_est keeps the estimate
        g.setdefault("rp_est", g["rp"])
        g["rp_real"] = g["rp_real"] if isinstance(g.get("rp_real"), (int, float)) else None
        if g["rp_real"] is not None:
            g["rp"] = g["rp_real"]
        parts = percentile_parts(g["percentile"])
        g["team_percentile"] = parts[1] if len(parts) == 3 else parts[0] if len(parts) == 1 else None
        if not isinstance(g["skill"], (int, float)):
            g["skill"] = (2 * parts[0] + parts[1] + 4 * parts[2]) / 7 if len(parts) == 3 else None
        if g["skill"] is None and is_ranked(g):
            # Ranked has no skill graph: where your squad's marker sat on the lobby tier bar (0-100, the workbook's
            # Lobby Position) is its Lobby skill, so the skill charts take Ranked games too
            try:
                g["skill"] = float(g["lobby_position"])
            except (TypeError, ValueError):
                pass
        g["lobby_rank"] = lobby_rank(g["rank_distribution"]) if is_ranked(g) else None
        ranks = {p["who"]: rank_value(p.get("Rank")) for p in g["squad"]}
        g["my_rank"] = ranks.get("You")
        known = [r for r in ranks.values() if r is not None]
        g["squad_rank"] = sum(known) / len(known) if known else None
        scans = g["squad"][0].get("Survey Scans") if g["squad"] else None
        g["scans"] = scans if isinstance(scans, (int, float)) else None     # survey beacon scans seen on the map
        # Kill participation: the squad's kills you had a hand in, (kills + assists) / squad kills (an assist is
        # damage on someone your squad then killed, so it rarely goes over 1; capped there)
        parts = [g.get(k) for k in ("kills", "assists", "squad_kills")]
        g["kp"] = (min((parts[0] + parts[1]) / parts[2], 1.0)
                   if all(isinstance(v, (int, float)) for v in parts) and parts[2] > 0 else None)
        g["kp_pct"] = g["kp"] * 100 if g["kp"] is not None else None      # 0-100, for grouping


# ---------------------------
# NUMBERS
# ---------------------------

def mean(values):
    values = [v for v in values if isinstance(v, (int, float))]
    return sum(values) / len(values) if values else None


def middle(values):
    """The median of the numbers in values (None if there are none): for distances, where one game with a teammate
    across the map would drag a mean off."""
    return Movement.median([v for v in values if isinstance(v, (int, float))])


def fmt_num(value, digits=0):
    return "–" if value is None else f"{value:,.{digits}f}"


def fmt_pct(value):
    return "–" if value is None else f"{value:.0%}"


def fmt_time(seconds):
    return "–" if seconds is None else f"{int(seconds) // 60}:{int(seconds) % 60:02d}"


def fmt_m(metres):
    return "–" if metres is None else f"{metres:,.0f} m"


def fmt_km(metres):
    return "–" if metres is None else f"{metres / 1000:.2f} km"


def fmt_when(when):
    return when.strftime("%a %d %b %H:%M") if when else ""


def is_ranked(g):
    return (g["mode"] or "").lower() == "ranked"


def summary(games):
    """Totals and per-game averages for a list of games."""
    n = len(games)
    ranked = [g for g in games if is_ranked(g)]
    known_contest = [g for g in games if g["contested"] in ("Yes", "No")]
    deaths = [g for g in games if g.get("last_up") is not None]      # a last fight in trails.json (not a win)
    return dict(
        games=n,
        wins=sum(g["placement"] == 1 for g in games),
        win_rate=sum(g["placement"] == 1 for g in games) / n if n else None,
        top5=sum(g["placement"] <= 5 for g in games) / n if n else None,
        top3=sum(g["placement"] <= 3 for g in games) / n if n else None,
        placement=mean(g["placement"] for g in games),
        kills=mean(g["kills"] for g in games), total_kills=sum(g["kills"] or 0 for g in games),
        assists=mean(g["assists"] for g in games), knocks=mean(g["knocks"] for g in games),
        damage=mean(g["damage"] for g in games), total_damage=sum(g["damage"] or 0 for g in games),
        squad_kills=mean(g["squad_kills"] for g in games),
        survival=mean(g["survival"] for g in games),
        revives=mean(g["revives"] for g in games), respawns=mean(g["respawns"] for g in games),
        damage_share=mean(g["damage_share"] for g in games),
        rp=sum(g["rp"] or 0 for g in ranked), rp_per_game=mean(g["rp"] for g in ranked), ranked=len(ranked),
        contested=sum(g["contested"] == "Yes" for g in known_contest) / len(known_contest) if known_contest else None,
        skill=mean(g.get("skill") for g in games), team_percentile=mean(g.get("team_percentile") for g in games),
        kp=mean(g.get("kp") for g in games),
        # movement (captured games with map positions, Movement.py)
        glide=mean(g.get("glide") for g in games), walked=mean(g.get("walked") for g in games),
        pace=mean(g.get("pace") for g in games), spread=middle(g.get("spread") for g in games),
        together=mean(g.get("together") for g in games), alone=mean(g.get("alone") for g in games),
        death_gap=middle(g.get("death_gap") for g in deaths),
        last_up=sum(bool(g["last_up"]) for g in deaths) / len(deaths) if deaths else None,
        moved=sum(g.get("walked") is not None for g in games),
    )


def band(value, size, top, unit):
    """A number as its group of `size` for the breakdowns: 37 -> "30-40 m"; from `top` up one group, "100+ m"
    (None stays None)."""
    if value is None:
        return None
    low = int(value // size * size)
    if low >= top:
        return f"{top}+{unit}"
    return f"{low}-{low + size}{unit}"


LAST_FIGHT_BANDS = [(15, "within 15 m"), (30, "15-30 m"), (50, "30-50 m"), (100, "50-100 m")]


def last_fight_group(g):
    """How far your nearest teammate was in your last fight, as a band (Breakdown / Compare groups)."""
    if g["placement"] == 1:
        return "(won)"
    if g.get("last_up"):
        return "last of the squad up"
    gap = g.get("death_gap")
    if gap is None:
        return None
    return next((name for top, name in LAST_FIGHT_BANDS if gap < top), "100 m+")


# what the Overview's breakdown can group games by
GROUPS = {
    "Season": lambda g: [f"S{g['season']}"],
    "Legend": lambda g: [g["legend"]],
    "Map": lambda g: [g["map"]],
    "Game mode": lambda g: [g["mode"]],
    "Landing (POI)": lambda g: [g["poi"]],
    "Death zone": lambda g: [g["death_zone"]],
    "Teammate legend": lambda g: g["mates"] or ["(solo)"],
    "Squad (all 3 legends)": lambda g: [" + ".join(sorted([g["legend"] or "?"] + g["mates"]))],
    "Friends": lambda g: [f.strip() for f in g["friends"].split(",")] if g["friends"] else ["(randoms)"],
    "Survey scans": lambda g: [f"{g['scans']:.0f} scans" if g.get("scans") is not None else None],
    "Glide distance (100s of m)": lambda g: [f"{int(g['glide'] // 100 * 100)}-{int(g['glide'] // 100 * 100) + 100} m"
                                             if g.get("glide") is not None else None],
    "Dropship distance (250s of m)": lambda g: [band(g.get("ship_m"), 250, 2000, " m")],
    "Time in dropship (5s of s)": lambda g: [band(g.get("ship_s"), 5, 40, " s")],
    "Squad spread (10s of m)": lambda g: [band(g.get("spread"), 10, 100, " m")],
    "Teammate in your last fight": lambda g: [last_fight_group(g)],
    "Kill participation (10s of %)": lambda g: [band(g["kp"] * 100 if g.get("kp") is not None else None, 10, 90, "%")],
    "Hot drop (contested landing)": lambda g: [{"Yes": "Hot drop", "No": "Quiet landing"}.get(g["contested"])],
    "Lobby skill (bands of 10)": lambda g: [f"{int(min(g['skill'], 99.9) // 10 * 10)}-{int(min(g['skill'], 99.9) // 10 * 10) + 10}"
                                            if isinstance(g.get("skill"), (int, float)) else None],
    "Your rank (Ranked)": lambda g: [rank_name(g["my_rank"]) if g.get("my_rank") is not None else None],
    "Squad rank (Ranked)": lambda g: [rank_name(g["squad_rank"] // 0.25 * 0.25) if g.get("squad_rank") is not None else None],
    "Weekday": lambda g: [g["time"].strftime("%A")],
    "Hour of day": lambda g: ["(no time typed)" if g["date_only"] else g["time"].strftime("%H:00")],
    "Month": lambda g: [g["time"].strftime("%Y-%m %B")],
}


def group_label(low, size, kind):
    if kind == "rank":
        first, last = rank_name(low), rank_name(low + (size or 0.25) - 0.25)
        return TIERS[min(int(low), len(TIERS) - 1)] if size == 1 else first if first == last else f"{first} – {last}"
    if size is None:
        return fmt_num(low)
    return f"{low:g}–{low + size:g}"


def distribution(games, field, size, kind):
    """The games grouped by one measure, in order: [(label, games)]. Groups of a size run unbroken from the
    lowest to the highest (an empty group is a gap in the chart, not left out)."""
    groups = defaultdict(list)
    for g in games:
        value = g.get(field)
        if not isinstance(value, (int, float)):
            continue
        if kind == "pct":
            value = min(max(value, 0), 99.999)          # 100 goes with 95-100
        groups[math.floor(value / size + 1e-9) * size if size else value].append(g)
    if not groups:
        return []
    lows = sorted(groups)
    if size:
        lows = [lows[0] + i * size for i in range(round((lows[-1] - lows[0]) / size) + 1)]
    return [(group_label(low, size, kind), groups.get(low, [])) for low in lows]


def seconds(value):
    """"13:07" (the stats screen's survival time) -> 787."""
    if isinstance(value, str) and re.fullmatch(r"\d+:\d\d", value):
        m, s = value.split(":")
        return int(m) * 60 + int(s)
    return None


def open_path(path):
    path = Path(path)
    if path.exists():
        subprocess.Popen(["xdg-open", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
    else:
        messagebox.showinfo("Not found", f"{path.name} doesn't exist (yet).")


# ---------------------------
# WIDGETS
# ---------------------------

def natural(value):
    """Sort key: numbers as they are, text with the numbers in it as numbers ("100+ m" after "20-30 m",
    "S9" before "S10"); text and numbers are alternated the same way for every text, so any two compare."""
    if not isinstance(value, str):
        return value
    return [int(part) if i % 2 else part.lower() for i, part in enumerate(re.split(r"(\d+)", value))]


class Table(ttk.Frame):
    """A sortable table. columns: (key, heading, width, format, anchor); rows: dicts of raw values, so
    clicking a heading sorts by the real number, not the text."""

    def __init__(self, master, columns, height=12, on_select=None):
        super().__init__(master)
        self.columns = columns
        self.tree = ttk.Treeview(self, columns=[c[0] for c in columns], show="headings", height=height,
                                 selectmode="browse")
        for key, heading, width, _, anchor in columns:
            self.tree.heading(key, text=heading, command=lambda k=key: self.sort(k))
            self.tree.column(key, width=width, minwidth=40, anchor=anchor, stretch=anchor == "w")
        self.tree.tag_configure("odd", background=ROW_ALT)
        down = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        across = ttk.Scrollbar(self, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=down.set, xscrollcommand=across.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        down.grid(row=0, column=1, sticky="ns")
        across.grid(row=1, column=0, sticky="ew")
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)
        self.rows, self.shown, self.sort_key, self.reverse = [], [], None, False
        if on_select:
            self.tree.bind("<<TreeviewSelect>>", lambda e: on_select(self.selected()))

    def show(self, rows, sort_key=None, reverse=False):
        self.rows = rows
        if sort_key:
            self.sort_key, self.reverse = sort_key, reverse
        self.refresh()

    def sort(self, key):
        self.reverse = not self.reverse if key == self.sort_key else key not in (c[0] for c in self.columns[:1])
        self.sort_key = key
        self.refresh()

    def refresh(self):
        rows = self.rows
        if self.sort_key:
            known = [r for r in rows if r.get(self.sort_key) is not None]
            rows = sorted(known, key=lambda r: natural(r[self.sort_key]), reverse=self.reverse) + \
                [r for r in rows if r.get(self.sort_key) is None]                     # blanks always last
        for key, heading, *_ in self.columns:
            arrow = (" ▼" if self.reverse else " ▲") if key == self.sort_key else ""
            self.tree.heading(key, text=heading + arrow)
        self.tree.delete(*self.tree.get_children())
        for i, row in enumerate(rows):
            self.tree.insert("", "end", iid=str(i), tags=("odd",) if i % 2 else (),
                             values=[fmt(row.get(key)) for key, _, _, fmt, _ in self.columns])
        self.shown = rows

    def selected(self):
        chosen = self.tree.selection()
        return self.shown[int(chosen[0])] if chosen else None


def text(value):
    return "" if value is None else str(value)


def lobby_position(value):
    """Ranked's Lobby Position (your squad's marker along the lobby tier bar, 0-100), shown as its Lobby skill."""
    return f"{value:.0f}" if isinstance(value, (int, float)) else text(value)


class Tooltip:
    """A small label next to a widget while the mouse is over it (for buttons that only show an icon)."""

    def __init__(self, widget, text):
        self.widget, self.text, self.tip = widget, text, None
        widget.bind("<Enter>", self.show)
        widget.bind("<Leave>", self.hide)

    def show(self, _=None):
        self.hide()
        self.tip = tk.Toplevel(self.widget, background=BORDER)
        self.tip.wm_overrideredirect(True)
        self.tip.wm_geometry(f"+{self.widget.winfo_rootx()}+{self.widget.winfo_rooty() + self.widget.winfo_height() + 4}")
        tk.Label(self.tip, text=self.text, background=RAISED, foreground=TEXT_COLOUR, padx=6, pady=2, wraplength=420,
                 justify="left").pack(padx=1, pady=1)

    def hide(self, _=None):
        if self.tip:
            self.tip.destroy()
            self.tip = None


class MapView(ttk.Label):
    """A map with layers you can zoom into: mouse wheel = zoom where the mouse is, drag = move, double-click = the
    whole map again. Each view is drawn fresh (Map_View.render): the layers' pictures scaled, their marks sharp."""

    def __init__(self, master, dim=1.0):
        super().__init__(master, anchor="center", cursor="fleur", text="No map picture yet")
        self.scene, self.dim, self.photo, self.pending, self.drag = None, dim, None, None, None
        self.zoom = self.centre = None                 # None: the whole map, fitted
        self.frame = None                              # which frame of a cycling layer (Ring sizes) is shown
        self.ticking = False
        self.bind("<Configure>", lambda e: self.redraw())
        self.bind("<Button-4>", lambda e: self.wheel(e, 1.25))            # (X11's wheel)
        self.bind("<Button-5>", lambda e: self.wheel(e, 0.8))
        self.bind("<MouseWheel>", lambda e: self.wheel(e, 1.25 if e.delta > 0 else 0.8))
        self.bind("<ButtonPress-1>", lambda e: setattr(self, "drag", (e.x, e.y, self.view()[0])))
        self.bind("<B1-Motion>", self.move)
        self.bind("<Double-Button-1>", lambda e: self.reset())

    def set(self, scene, keep_view=False, missing="No map picture yet"):
        """scene: (base picture, [layer pictures], marks, map size), or None."""
        self.scene = scene
        if not keep_view:
            self.zoom = self.centre = None
        if not scene:
            self.photo = None
            self.configure(image="", text=missing)
            return
        self.redraw()
        if Map_View.cycles(scene[2]) and not self.ticking:
            self.ticking = True
            self.tick()

    def tick(self):
        """While a layer cycles (Ring sizes: a new endgame every few seconds), redraw when its frame changes."""
        every = Map_View.cycles(self.scene[2]) if self.scene else None
        if not every:
            self.ticking = False
            return
        frame = int(time.time() // every)
        if frame != self.frame and self.winfo_ismapped():
            self.frame = frame
            self.redraw()
        self.after(250, self.tick)

    def size(self):
        return max(self.winfo_width() - 4, 20), max(self.winfo_height() - 4, 20)

    def fitted(self):
        w, h = self.size()
        mw, mh = self.scene[3]
        return min(w / mw, h / mh)

    def view(self):
        """(centre, zoom) shown now."""
        mw, mh = self.scene[3]
        return (self.centre or (mw / 2, mh / 2)), (self.zoom or self.fitted())

    def wheel(self, event, factor):
        if not self.scene:
            return
        (cx, cy), zoom = self.view()
        new = min(max(zoom * factor, self.fitted()), Map_View.MAX_ZOOM)
        w, h = self.size()
        # Keep the map spot under the mouse where it is
        mx, my = cx + (event.x - w / 2) / zoom, cy + (event.y - h / 2) / zoom
        self.zoom = None if new <= self.fitted() * 1.001 else new
        self.centre = None if self.zoom is None else (mx - (event.x - w / 2) / new, my - (event.y - h / 2) / new)
        self.redraw()

    def move(self, event):
        if not self.scene or not self.drag or self.zoom is None:
            return
        x0, y0, (cx, cy) = self.drag
        self.centre = (cx - (event.x - x0) / self.zoom, cy - (event.y - y0) / self.zoom)
        self.redraw()

    def reset(self):
        self.zoom = self.centre = None
        self.redraw()

    def redraw(self):
        if not self.pending:
            self.pending = self.after(15, self._draw)

    def _draw(self):
        self.pending = None
        if not self.scene or self.winfo_width() < 30:
            return
        base, layers, marks, ref_size = self.scene
        (cx, cy), zoom = self.view()
        w, h = self.size()
        if self.zoom is not None:                      # don't let the map slide out of view
            cx = min(max(cx, w / 2 / zoom), ref_size[0] - w / 2 / zoom) if ref_size[0] * zoom > w else ref_size[0] / 2
            cy = min(max(cy, h / 2 / zoom), ref_size[1] - h / 2 / zoom) if ref_size[1] * zoom > h else ref_size[1] / 2
            self.centre = (cx, cy)
        picture = Map_View.render(base, layers, marks, ref_size, (cx, cy), zoom, (w, h), self.dim)
        self.photo = ImageTk.PhotoImage(picture)
        self.configure(image=self.photo, text="")


class FittedImage(ttk.Label):
    """Shows a picture scaled to fit whatever space the label has; click to open it full size."""

    def __init__(self, master, **kw):
        super().__init__(master, anchor="center", cursor="hand2", **kw)
        self.path, self.source, self.photo, self.pending = None, None, None, None
        self.bind("<Configure>", lambda e: self.refit())
        self.bind("<Button-1>", lambda e: self.path and open_path(self.path))

    def set(self, path, missing="No picture yet"):
        self.path = path if path and Path(path).exists() else None
        try:
            self.source = Image.open(self.path).convert("RGB") if self.path else None
        except OSError:                       # half-written: try again on the next refresh
            self.source = self.path = None
        if not self.source:
            self.photo = None
            self.configure(text=missing, image="")
            return
        self.configure(text="")               # the old picture stays up until the new one is fitted (no flash)
        self.refit()

    def refit(self):
        if self.pending:
            self.after_cancel(self.pending)
        self.pending = self.after(120, self._fit)

    def _fit(self):
        self.pending = None
        if not self.source:
            return
        w, h = self.winfo_width() - 4, self.winfo_height() - 4
        if w < 20 or h < 20:
            return
        image = self.source.copy()
        image.thumbnail((w, h), Image.LANCZOS)
        self.photo = ImageTk.PhotoImage(image)
        self.configure(image=self.photo)


