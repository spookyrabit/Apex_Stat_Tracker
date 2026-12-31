"""The window's Overview tab (Control_Panel.py): totals and averages, best games, a breakdown by legend / map / POI..."""
from collections import defaultdict
from tkinter import ttk

import Movement

from Panel_Common import FAINT, GROUPS, Table, fmt_km, fmt_m, fmt_num, fmt_pct, fmt_time, summary, text


# ---------------------------
# OVERVIEW TAB
# ---------------------------

class OverviewTab(ttk.Frame):
    TILES = [  # (name, value, note) from a summary()
        ("Games", lambda s: fmt_num(s["games"]), lambda s: f"{s['ranked']} ranked"),
        ("Wins", lambda s: fmt_num(s["wins"]), lambda s: f"{fmt_pct(s['win_rate'])} win rate"),
        ("Top 5", lambda s: fmt_pct(s["top5"]), lambda s: "of games"),
        ("Avg placement", lambda s: fmt_num(s["placement"], 1), lambda s: "lower is better"),
        ("Kills / game", lambda s: fmt_num(s["kills"], 2), lambda s: f"{fmt_num(s['total_kills'])} total"),
        ("Assists / game", lambda s: fmt_num(s["assists"], 2), lambda s: ""),
        ("Knocks / game", lambda s: fmt_num(s["knocks"], 2), lambda s: ""),
        ("Damage / game", lambda s: fmt_num(s["damage"]), lambda s: f"{fmt_num(s['total_damage'])} total"),
        ("Squad kills / game", lambda s: fmt_num(s["squad_kills"], 1), lambda s: "whole squad"),
        ("Survival", lambda s: fmt_time(s["survival"]), lambda s: "average per game"),
        ("Revives / game", lambda s: fmt_num(s["revives"], 2), lambda s: f"respawns {fmt_num(s['respawns'], 2)}"),
        ("Share of squad damage", lambda s: fmt_pct(s["damage_share"]), lambda s: "captured games"),
        ("Ranked RP", lambda s: f"{s['rp']:+,.0f}", lambda s: f"{fmt_num(s['rp_per_game'], 1)} per ranked game"),
        ("Hot drops", lambda s: fmt_pct(s["contested"]), lambda s: "landings contested"),
        ("Avg lobby skill", lambda s: fmt_num(s["skill"], 1),
         lambda s: f"your team's percentile {fmt_num(s['team_percentile'])}" if s["team_percentile"] is not None else "Trios / Duos"),
        ("Top 3", lambda s: fmt_pct(s["top3"]), lambda s: "of games"),
        ("Kill participation", lambda s: fmt_pct(s["kp"]), lambda s: "(kills + assists) / squad kills"),
        # movement: captured games with map positions (Movement.py)
        ("On foot / game", lambda s: fmt_km(s["walked"]),
         lambda s: f"{fmt_num(s['pace'])} m a minute moving" if s["pace"] is not None else "captured games"),
        ("Squad spread", lambda s: fmt_m(s["spread"]), lambda s: "to your nearest teammate (median)"),
        ("Near a teammate", lambda s: fmt_pct(s["together"]),
         lambda s: f"of the time, within {Movement.TOGETHER_M} m" + (f" · alone {fmt_pct(s['alone'])}" if s["alone"] else "")),
        ("Your last fight", lambda s: fmt_m(s["death_gap"]),
         lambda s: f"nearest teammate · last up {fmt_pct(s['last_up'])}" if s["last_up"] is not None else "nearest teammate"),
        ("Glide", lambda s: fmt_m(s["glide"]), lambda s: "jump to landing, average"),
    ]
    BEST = [("Best damage", "damage"), ("Most kills", "kills")]    # single-game bests: the game's value
    BEST_AT = 16                # where they go among the tiles: the end of the third row, movement under them

    def __init__(self, master):
        super().__init__(master, padding=10)
        tiles = ttk.Frame(self)
        tiles.pack(fill="x")
        self.tiles, self.best_tiles = [], []
        names = [t[0] for t in self.TILES]
        names[self.BEST_AT:self.BEST_AT] = [name for name, _ in self.BEST]
        for i, name in enumerate(names):
            box = ttk.Frame(tiles, style="Tile.TFrame", padding=(10, 6))
            box.grid(row=i // 6, column=i % 6, sticky="nsew", padx=3, pady=3)
            ttk.Label(box, text=name, style="TileName.TLabel").pack(anchor="w")
            value = ttk.Label(box, text="–", style="TileValue.TLabel")
            value.pack(anchor="w")
            note = ttk.Label(box, text="", style="TileNote.TLabel")
            note.pack(anchor="w")
            best = self.BEST_AT <= i < self.BEST_AT + len(self.BEST)
            (self.best_tiles if best else self.tiles).append((value, note))
        for c in range(6):
            tiles.columnconfigure(c, weight=1, uniform="tile")

        breakdown = ttk.LabelFrame(self, text="Breakdown", padding=6)
        breakdown.pack(fill="both", expand=True, pady=(10, 0))
        top = ttk.Frame(breakdown)
        top.pack(fill="x", pady=(0, 6))
        ttk.Label(top, text="Group by:").pack(side="left")
        self.group = ttk.Combobox(top, values=list(GROUPS), state="readonly", width=26)
        self.group.set("Legend")
        self.group.pack(side="left", padx=6)
        self.group.bind("<<ComboboxSelected>>", lambda e: self.show_breakdown())
        ttk.Label(top, text="click a heading to sort", foreground=FAINT).pack(side="right")
        self.table = Table(breakdown, [
            ("name", "Group", 200, text, "w"), ("games", "Games", 70, fmt_num, "e"),
            ("wins", "Wins", 60, fmt_num, "e"), ("win_rate", "Win %", 65, fmt_pct, "e"),
            ("top5", "Top 5 %", 70, fmt_pct, "e"), ("placement", "Avg place", 80, lambda v: fmt_num(v, 1), "e"),
            ("kills", "Kills", 60, lambda v: fmt_num(v, 2), "e"), ("knocks", "Knocks", 65, lambda v: fmt_num(v, 2), "e"),
            ("damage", "Damage", 75, fmt_num, "e"), ("kp", "Kill part.", 75, fmt_pct, "e"),
            ("survival", "Survival", 75, fmt_time, "e"),
            ("spread", "Spread", 65, lambda v: fmt_num(v), "e"), ("together", "Near squad", 85, fmt_pct, "e"),
            ("rp_per_game", "RP / ranked", 90, lambda v: fmt_num(v, 1), "e")])
        self.table.pack(fill="both", expand=True)
        self.games = []

    def show(self, games):
        self.games = games
        s = summary(games)
        for (value, note), (_, get_value, get_note) in zip(self.tiles, self.TILES):
            value.configure(text=get_value(s) if games else "–")
            note.configure(text=get_note(s) if games else "")
        for (value, note), (_, key) in zip(self.best_tiles, self.BEST):
            best = max(games, key=lambda g: g[key] or 0, default=None)
            value.configure(text=fmt_num(best[key]) if best else "–")
            note.configure(text=f"{best['legend']} · {best['map']} · {best['time']:%d %b}" if best else "")
        self.show_breakdown()

    def show_breakdown(self):
        groups = defaultdict(list)
        for g in self.games:
            for name in GROUPS[self.group.get()](g):
                groups[name or "(blank)"].append(g)
        rows = [dict(name=name, **summary(games)) for name, games in groups.items()]
        self.table.show(rows, sort_key=self.table.sort_key or "games", reverse=self.table.reverse or not self.table.sort_key)


