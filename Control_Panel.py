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
import queue
import threading
import tkinter as tk
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter
from datetime import datetime, timedelta
from tkinter import ttk

import Webhooks_Tab

from Panel_Common import (
    ACCENT, ALL, BG, BORDER, FAINT, HOVER, MUTED, PERIODS, RAISED, SELECTED, SURFACE, TEXT_COLOUR, load_stats,
    sources_saved)
from Overview_Tab import OverviewTab
from Squad_Tab import SquadTab
from Matches_Tab import MatchesTab
from Maps_Tab import MapsTab
from Charts_Tab import ChartsTab
from Capture_Tab import CaptureTab, CaptureWatch
from Latest_Tab import LatestTab
# still importable from here (tests/08_capture_banner.test.py)
from Panel_Common import ALERT_AMBER, ALERT_RED, LOG, OBS_BACK, OBS_LOST, RESTART_LATER, SERVICE  # noqa: F401
from Capture_Tab import capture_problem, log_tail, unit_state, waiting_for_obs  # noqa: F401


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
