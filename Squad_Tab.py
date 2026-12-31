"""The window's Squad tab (Control_Panel.py): the Overview for every player in your squads (Squad Stats)."""
import tkinter as tk
from collections import defaultdict
from tkinter import ttk

import Movement

from Panel_Common import FAINT, Table, band, fmt_km, fmt_m, fmt_num, fmt_pct, fmt_time, mean, middle, text
from Overview_Tab import OverviewTab


# ---------------------------
# SQUAD TAB
# ---------------------------

def squad_summary(rows):
    """Per player-game averages for Squad Stats rows (placement / wins counted once per match)."""
    n = len(rows)
    matches = list({p["Match"]: p for p in rows}.values())
    m = len(matches)
    known_contest = [p for p in matches if p["Contested"] in ("Yes", "No")]
    return dict(
        games=n, matches=m,
        win_rate=sum(p["Placement"] == 1 for p in matches) / m if m else None,
        top5=sum((p["Placement"] or 99) <= 5 for p in matches) / m if m else None,
        placement=mean(p["Placement"] for p in matches),
        kills=mean(p["Kills"] for p in rows), total_kills=sum(p["Kills"] or 0 for p in rows),
        assists=mean(p["Assists"] for p in rows), knocks=mean(p["Knocks"] for p in rows),
        damage=mean(p["Damage"] for p in rows), total_damage=sum(p["Damage"] or 0 for p in rows),
        damage_share=mean(p["Damage %"] for p in rows),
        top=sum(p["top"] for p in rows) / n if n else None,
        survival=mean(p["Survival Time"] for p in rows),
        revives=mean(p["Revives"] for p in rows), respawns=mean(p["Respawns"] for p in rows),
        contested=sum(p["Contested"] == "Yes" for p in known_contest) / len(known_contest) if known_contest else None,
        kp=mean(p.get("kp") for p in rows),
        # movement (captured games with map positions, Movement.py)
        walked=mean(p.get("walked") for p in rows), pace=mean(p.get("pace") for p in rows),
        spread=middle(p.get("spread") for p in rows), together=mean(p.get("together") for p in rows),
        gap_me=middle(p.get("gap_me") for p in rows), near_me=mean(p.get("near_me") for p in rows),
    )


# what the Squad tab's breakdown can group players by (one Squad Stats row can fall in several groups)
SQUAD_GROUPS = {
    "Player": lambda p: [p["who"]],
    "You / friends / randoms": lambda p: ["You" if p["who"] == "You" else p["who"] if p["friend"] else "(randoms)"],
    "Played with": lambda p: p["with"] or ["(solo)"],
    "Legend": lambda p: [p["Legend"]],
    "Squad (all 3 legends)": lambda p: [" + ".join(l for l in (p["Squad"] or "").split("-") if l) or None],
    "Map": lambda p: [p["Map"]],
    "Game mode": lambda p: [p["Game Mode"]],
    "Landing (POI)": lambda p: [p["POI"]],
    "Own death zone": lambda p: [p["Death Zone"]],
    "Hot drop": lambda p: [p["Contested"]],
    "Distance from you (10s of m)": lambda p: [band(p.get("gap_me"), 10, 100, " m") if p["who"] != "You" else "You"],
    "Slot": lambda p: [fmt_num(p["Slot"]) if p["Slot"] else None],
    "Weekday": lambda p: [p["Time"].strftime("%A")],
    "Hour of day": lambda p: [p["Time"].strftime("%H:00")],
}
WHO = ["Everyone", "You", "Teammates", "Friends", "Randoms"]


class SquadTab(OverviewTab):
    """The Overview again, for every player in the squad (the workbook's Squad Stats: captured games only)."""
    TILES = [  # (name, value, note) from a squad_summary()
        ("Player-games", lambda s: fmt_num(s["games"]), lambda s: f"{s['matches']} matches"),
        ("Kills / game", lambda s: fmt_num(s["kills"], 2), lambda s: f"{fmt_num(s['total_kills'])} total"),
        ("Assists / game", lambda s: fmt_num(s["assists"], 2), lambda s: ""),
        ("Knocks / game", lambda s: fmt_num(s["knocks"], 2), lambda s: ""),
        ("Damage / game", lambda s: fmt_num(s["damage"]), lambda s: f"{fmt_num(s['total_damage'])} total"),
        ("Share of squad damage", lambda s: fmt_pct(s["damage_share"]), lambda s: "average"),
        ("Top damage in squad", lambda s: fmt_pct(s["top"]), lambda s: "of their games"),
        ("Survival", lambda s: fmt_time(s["survival"]), lambda s: "average per game"),
        ("Revives / game", lambda s: fmt_num(s["revives"], 2), lambda s: f"respawns {fmt_num(s['respawns'], 2)}"),
        ("Avg placement", lambda s: fmt_num(s["placement"], 1), lambda s: f"{fmt_pct(s['win_rate'])} wins"),
        ("Top 5", lambda s: fmt_pct(s["top5"]), lambda s: "of matches"),
        ("Hot drops", lambda s: fmt_pct(s["contested"]), lambda s: "landings contested"),
    ]
    # filled in by show(): squad totals, teammates, single-game bests
    EXTRA = ["Squad damage / match", "Squad kills / match", "Most played with", "Best teammate",
             "Best damage", "Most kills"]
    NAME_TILES = {"Most played with", "Best teammate"}
    # a fourth row, from a squad_summary() like TILES: movement (captured games with map positions, Movement.py)
    MOVE_TILES = [
        ("Kill participation", lambda s: fmt_pct(s["kp"]), lambda s: "(kills + assists) / squad kills"),
        ("On foot / game", lambda s: fmt_km(s["walked"]), lambda s: "after landing"),
        ("Pace", lambda s: f"{fmt_num(s['pace'])} m/min" if s["pace"] is not None else "–", lambda s: "while seen on foot"),
        ("Squad spread", lambda s: fmt_m(s["spread"]), lambda s: "to their nearest squadmate (median)"),
        ("Distance from you", lambda s: fmt_m(s["gap_me"]), lambda s: "teammates: median, while both seen"),
        ("Near you", lambda s: fmt_pct(s["near_me"]), lambda s: f"teammates: of the time, within {Movement.TOGETHER_M} m"),
    ]

    def __init__(self, master):
        ttk.Frame.__init__(self, master, padding=10)
        top = ttk.Frame(self)
        top.pack(fill="x", pady=(0, 6))
        ttk.Label(top, text="Players:").pack(side="left")
        self.who = tk.StringVar(value=WHO[0])
        for name in WHO:
            ttk.Radiobutton(top, text=name, value=name, variable=self.who, style="Toolbutton",
                            command=self.show_rows).pack(side="left", padx=(4, 0))
        ttk.Label(top, text="Squad Stats: one row per player per captured match", foreground=FAINT).pack(side="right")

        tiles = ttk.Frame(self)
        tiles.pack(fill="x")
        self.tiles = []
        for i, name in enumerate([t[0] for t in self.TILES] + self.EXTRA + [t[0] for t in self.MOVE_TILES]):
            box = ttk.Frame(tiles, style="Tile.TFrame", padding=(10, 6))
            box.grid(row=i // 6, column=i % 6, sticky="nsew", padx=3, pady=3)
            ttk.Label(box, text=name, style="TileName.TLabel").pack(anchor="w")
            # a player's name is longer than a number: smaller, so it fits the tile
            value = ttk.Label(box, text="–", style="TileText.TLabel" if name in self.NAME_TILES else "TileValue.TLabel")
            value.pack(anchor="w", fill="y", expand=True)
            note = ttk.Label(box, text="", style="TileNote.TLabel")
            note.pack(anchor="w")
            self.tiles.append((value, note))
        for c in range(6):
            tiles.columnconfigure(c, weight=1, uniform="tile")

        breakdown = ttk.LabelFrame(self, text="Breakdown", padding=6)
        breakdown.pack(fill="both", expand=True, pady=(10, 0))
        top = ttk.Frame(breakdown)
        top.pack(fill="x", pady=(0, 6))
        ttk.Label(top, text="Group by:").pack(side="left")
        self.group = ttk.Combobox(top, values=list(SQUAD_GROUPS), state="readonly", width=24)
        self.group.set("Player")
        self.group.pack(side="left", padx=6)
        self.group.bind("<<ComboboxSelected>>", lambda e: self.show_breakdown())
        ttk.Label(top, text="at least").pack(side="left", padx=(12, 4))
        self.min_games = tk.IntVar(value=2)
        ttk.Spinbox(top, from_=1, to=100, width=4, textvariable=self.min_games, state="readonly",
                    command=self.show_breakdown).pack(side="left")
        ttk.Label(top, text="games").pack(side="left", padx=4)
        ttk.Label(top, text="click a heading to sort", foreground=FAINT).pack(side="right")
        self.table = Table(breakdown, [
            ("name", "Group", 190, text, "w"), ("games", "Games", 60, fmt_num, "e"),
            ("win_rate", "Win %", 60, fmt_pct, "e"), ("placement", "Avg place", 75, lambda v: fmt_num(v, 1), "e"),
            ("kills", "Kills", 55, lambda v: fmt_num(v, 2), "e"), ("assists", "Assists", 60, lambda v: fmt_num(v, 2), "e"),
            ("knocks", "Knocks", 60, lambda v: fmt_num(v, 2), "e"), ("damage", "Damage", 70, fmt_num, "e"),
            ("damage_share", "Dmg %", 60, fmt_pct, "e"), ("top", "Top dmg", 65, fmt_pct, "e"),
            ("survival", "Survival", 70, fmt_time, "e"), ("revives", "Revives", 65, lambda v: fmt_num(v, 2), "e"),
            ("respawns", "Respawns", 70, lambda v: fmt_num(v, 2), "e"), ("kp", "Kill part.", 70, fmt_pct, "e"),
            ("walked", "On foot", 65, fmt_num, "e"), ("gap_me", "From you", 70, fmt_num, "e"),
            ("near_me", "Near you", 70, fmt_pct, "e")])
        self.table.pack(fill="both", expand=True)
        self.games, self.rows = [], []

    def show(self, games):
        self.games = games
        self.show_rows()

    def chosen_rows(self):
        rows = [p for g in self.games for p in g["squad"]]
        who = self.who.get()
        if who == "You":
            return [p for p in rows if p["who"] == "You"]
        if who == "Teammates":
            return [p for p in rows if p["who"] != "You"]
        if who == "Friends":
            return [p for p in rows if p["friend"]]
        if who == "Randoms":
            return [p for p in rows if p["who"] != "You" and not p["friend"]]
        return rows

    def show_rows(self):
        self.rows = rows = self.chosen_rows()
        s = squad_summary(rows)
        moving = self.tiles[len(self.TILES) + len(self.EXTRA):]
        for (value, note), (_, get_value, get_note) in zip(self.tiles[:len(self.TILES)] + moving, self.TILES + self.MOVE_TILES):
            value.configure(text=get_value(s) if rows else "–")
            note.configure(text=get_note(s) if rows else "")
        extra = dict(zip(self.EXTRA, self.tiles[len(self.TILES):]))

        def tile(name, value="–", note=""):
            extra[name][0].configure(text=value)
            extra[name][1].configure(text=note)

        # Whole squads of the matches these players were in
        squads = [g["squad"] for g in self.games if any(p in rows for p in g["squad"])] if rows else []
        tile("Squad damage / match", fmt_num(mean(sum(p["Damage"] or 0 for p in q) for q in squads)) if squads else "–",
             f"{len(squads)} matches" if squads else "")
        tile("Squad kills / match", fmt_num(mean(q[0]["Squad Kills"] for q in squads), 1) if squads else "–",
             "from the stats screen" if squads else "")
        mates = defaultdict(list)       # just you: the teammates you had in those matches
        for p in [p for q in squads for p in q] if self.who.get() == "You" else rows:
            if p["who"] not in ("You", "(no name)"):
                mates[p["who"]].append(p)
        if mates:
            name, games = max(mates.items(), key=lambda m: len(m[1]))
            tile("Most played with", name, f"{len(games)} games")
            regulars = {n: g for n, g in mates.items() if len(g) >= 3} or mates
            name, games = max(regulars.items(), key=lambda m: mean(p["Damage"] for p in m[1]) or 0)
            tile("Best teammate", name, f"{fmt_num(mean(p['Damage'] for p in games))} damage / game · {len(games)} games")
        else:
            tile("Most played with"), tile("Best teammate")
        for name, key in (("Best damage", "Damage"), ("Most kills", "Kills")):
            best = max(rows, key=lambda p: p[key] or 0, default=None)
            if best:
                tile(name, fmt_num(best[key]), f"{best['who']} · {best['Legend'] or '?'} · {best['Time']:%d %b}")
            else:
                tile(name)
        self.show_breakdown()

    def show_breakdown(self):
        groups = defaultdict(list)
        for p in self.rows:
            for name in SQUAD_GROUPS[self.group.get()](p):
                groups[name or "(blank)"].append(p)
        least = self.min_games.get()
        rows = [dict(name=name, **squad_summary(rows)) for name, rows in groups.items() if len(rows) >= least]
        self.table.show(rows, sort_key=self.table.sort_key or "games", reverse=self.table.reverse or not self.table.sort_key)


