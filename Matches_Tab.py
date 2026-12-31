"""The window's Matches tab (Control_Panel.py): every game; pick one for its squad, match picture and stats screen."""
import json
import queue
import subprocess
import threading
import tkinter as tk
from tkinter import messagebox, ttk

import Extract_Stats
import Movement
import Seasons
import Sheet_Write

from Panel_Common import (
    BG, CAPTURES, FAINT, HERE, MUTED, PYTHON, FittedImage, Table, fmt_num, fmt_pct, fmt_time, fmt_when, is_ranked,
    lobby_standing, open_path, text)


# ---------------------------
# MATCHES TAB
# ---------------------------

def missing_legends(g):
    """A captured game with a legend nobody could read (no legend select seen)."""
    return bool(g["match"]) and (not g["legend"] or any(not p.get("Legend") for p in g["squad"]))


class LegendDialog(tk.Toplevel):
    """Type in who played what, looking at the stats screen (for games where legend select wasn't seen).
    Saved to Captures/<match>/fixes.json ("legends": {name on the stats screen: legend}), then
    `Sheet_Write.py --update` rewrites the match in the workbook."""

    def __init__(self, master, match, screen, on_saved):
        super().__init__(master, background=BG)
        self.match, self.on_saved = match, on_saved
        self.folder = CAPTURES / match
        stats = json.loads((self.folder / "stats.json").read_text())
        squad = Extract_Stats.build_rows(stats)[1]           # current legends, fixes included
        self.title(f"Legends · {match}")
        self.geometry("1320x700")
        self.transient(master.winfo_toplevel())

        side = ttk.Frame(self, padding=14)
        side.pack(side="right", fill="y")
        ttk.Label(side, text="Who played what", font=("TkDefaultFont", 12, "bold")).pack(anchor="w")
        ttk.Label(side, text="Players as on the stats screen,\nleft to right.", foreground=MUTED,
                  justify="left").pack(anchor="w", pady=(2, 8))
        legends = [""] + sorted(Extract_Stats.LEGENDS)
        self.boxes = []
        for p in squad:
            name = p["Player"] or f"Player {p['Slot']} (name not read)"
            ttk.Label(side, text=name + ("  (you)" if p["Is Me"] == "Yes" else "")).pack(anchor="w", pady=(8, 2))
            box = ttk.Combobox(side, values=legends, state="readonly", width=22, height=len(legends))
            box.set(p["Legend"] or "")
            box.pack(anchor="w")
            self.boxes.append((p["Player"] or f"#{p['Slot']}", p["Legend"] or "", box))
        buttons = ttk.Frame(side)
        buttons.pack(side="bottom", fill="x")
        ttk.Button(buttons, text="Save", command=self.save).pack(side="left", expand=True, fill="x", padx=(0, 4))
        ttk.Button(buttons, text="Cancel", command=self.destroy).pack(side="left", expand=True, fill="x")

        picture = FittedImage(self)
        picture.pack(side="left", fill="both", expand=True, padx=(10, 0), pady=10)
        picture.set(screen, missing="No stats screen kept for this match")
        self.bind("<Escape>", lambda e: self.destroy())

    def save(self):
        chosen = {name: box.get() for name, read, box in self.boxes if name and box.get() and box.get() != read}
        path = self.folder / "fixes.json"
        fixes = json.loads(path.read_text()) if path.exists() else {}
        # Nothing changed, but legends were saved before: write the match again anyway. The boxes show the saved
        # legends, so a workbook write that didn't go through could never be redone (2026-10-31 18:07 stayed
        # "missing legends" with Fuse in its fixes.json)
        if not chosen and not fixes.get("legends"):
            self.destroy()
            return
        book = Seasons.workbook(Seasons.season_of_match(self.match))
        if Sheet_Write.open_in_calc(book):
            messagebox.showinfo("Workbook open", f"Close {book.name} in Calc first, then Save again.", parent=self)
            return
        if chosen:
            fixes["legends"] = {**fixes.get("legends", {}), **chosen}
            path.write_text(json.dumps(fixes, indent=2))
        self.destroy()
        self.on_saved(self.match)


class MatchesTab(ttk.Frame):
    def __init__(self, master):
        super().__init__(master, padding=10)
        top = ttk.Frame(self)
        top.pack(fill="x", pady=(0, 6))
        self.only_missing = tk.BooleanVar(value=False)
        self.missing_button = ttk.Checkbutton(top, text="Missing legends only", variable=self.only_missing,
                                              style="Toolbutton", command=lambda: self.show(self.games))
        self.missing_button.pack(side="left")
        self.job_note = ttk.Label(top, text="", foreground=MUTED)
        self.job_note.pack(side="left", padx=12)
        ttk.Label(top, text="pick a match to see its squad", foreground=FAINT).pack(side="right")
        panes = ttk.Panedwindow(self, orient="vertical")
        panes.pack(fill="both", expand=True)
        self.table = Table(panes, [
            ("season", "Season", 55, lambda v: f"S{v}", "w"), ("time", "When", 130, fmt_when, "w"),
            ("mode", "Mode", 70, text, "w"), ("map", "Map", 100, text, "w"),
            ("placement", "Place", 55, fmt_num, "e"), ("kills", "Kills", 50, fmt_num, "e"),
            ("assists", "Assists", 60, fmt_num, "e"), ("knocks", "Knocks", 60, fmt_num, "e"),
            ("damage", "Damage", 70, fmt_num, "e"), ("damage_share", "Dmg %", 60, fmt_pct, "e"),
            ("survival", "Survival", 65, fmt_time, "e"), ("legend", "Legend", 95, text, "w"),
            ("mates_text", "Teammates", 150, text, "w"), ("friends", "Friends", 90, text, "w"),
            ("poi", "Landed", 120, text, "w"), ("contested", "Hot drop", 70, text, "w"),
            ("death_zone", "Died at", 120, text, "w"), ("rp", "RP", 55, lambda v: fmt_num(v), "e"),
            ("skill", "Skill", 55, lambda v: fmt_num(v, 1), "e")],
            height=14, on_select=self.pick)
        panes.add(self.table, weight=3)

        detail = ttk.Frame(panes, padding=(0, 8, 0, 0))
        panes.add(detail, weight=2)
        holder = ttk.Frame(detail, width=340)
        holder.pack(side="left", fill="y")
        holder.pack_propagate(False)
        self.picture = FittedImage(holder)
        self.picture.pack(fill="both", expand=True)
        right = ttk.Frame(detail, padding=(10, 0, 0, 0))
        right.pack(side="left", fill="both", expand=True)
        self.heading = ttk.Label(right, text="Pick a match above to see its squad.", font=("TkDefaultFont", 11, "bold"))
        self.heading.pack(anchor="w")
        self.subheading = ttk.Label(right, text="", foreground=MUTED)
        self.subheading.pack(anchor="w", pady=(0, 6))
        self.squad = Table(right, [
            ("Player", "Player", 140, text, "w"), ("Legend", "Legend", 90, text, "w"),
            ("Rank", "Rank", 85, text, "w"), ("in_lobby", "In lobby", 165, text, "w"),
            ("Kills", "Kills", 50, fmt_num, "e"), ("Assists", "Assists", 60, fmt_num, "e"),
            ("Knocks", "Knocks", 60, fmt_num, "e"), ("Damage", "Damage", 70, fmt_num, "e"),
            ("Damage %", "Dmg %", 60, fmt_pct, "e"), ("Survival Time", "Survival", 70, fmt_time, "e"),
            ("Revives", "Revives", 60, fmt_num, "e"), ("Respawns", "Respawns", 70, fmt_num, "e"),
            ("kp", "Kill part.", 65, fmt_pct, "e"), ("walked", "On foot", 60, fmt_num, "e"),
            ("gap_me", "From you", 65, fmt_num, "e"), ("Death Zone", "Died at", 120, text, "w")], height=3)
        self.squad.pack(fill="both", expand=True)
        buttons = ttk.Frame(right)
        buttons.pack(fill="x", pady=(6, 0))
        self.buttons = [ttk.Button(buttons, text=label, state="disabled", command=lambda f=f: self.open(f))
                        for label, f in (("Match picture", "match_map.jpg"), ("Stats screen", "summary.jpg"),
                                         ("RP screen", "experience.jpg"), ("Match folder", ""))]
        for b in self.buttons:
            b.pack(side="left", padx=(0, 6))
        self.legend_button = ttk.Button(buttons, text="Set legends…", state="disabled", command=self.set_legends)
        self.legend_button.pack(side="left", padx=(12, 0))
        self.current, self.games = None, []
        self.job, self.job_output = None, queue.Queue()

    def show(self, games):
        self.games = games
        for g in games:
            g["mates_text"] = ", ".join(g["mates"])
        missing = sum(missing_legends(g) for g in games)
        self.missing_button.configure(text=f"Missing legends only ({missing})")
        self.table.show([g for g in games if missing_legends(g)] if self.only_missing.get() else games,
                        sort_key=self.table.sort_key or "time",
                        reverse=self.table.reverse if self.table.sort_key else True)

    def pick(self, game):
        self.current = game
        if not game:
            return
        self.heading.configure(text=f"#{fmt_num(game['placement'])} · {game['mode'] or ''} · {game['map'] or ''} · "
                                    f"{game['time']:%A %d %B %Y, %H:%M}")
        bits = [f"landed {game['poi']}" if game["poi"] else "", "hot drop" if game["contested"] == "Yes" else "",
                f"died at {game['death_zone']}" if game["death_zone"] else "",
                f"{fmt_num(game['rp'])} RP{'' if game.get('rp_real') is not None else ' (estimate)'}"
                if is_ranked(game) and game["rp"] is not None else "",
                f"lobby: {game['rank_distribution']}" if game["rank_distribution"] else "",
                f"lobby skill {fmt_num(game['skill'], 1)}" if game.get("skill") is not None else ""]
        bits.append(Movement.describe(game))       # (wins have no last fight: add_movement left it out)
        bits.append(self.rp_line())
        if not game["match"]:
            bits.append("typed in by hand: no capture for this match")
        elif game["match"] in Extract_Stats.full_games().values():
            bits.append(f"{game['map']}'s full game: every screenshot kept (Captures/full_games.json)")
        self.subheading.configure(text="  ·  ".join(b for b in bits if b))
        self.squad.show([dict(p, Player=(p.get("Player") or "?") + ("  (you)" if p.get("Is Me") == "Yes" else ""),
                              in_lobby=lobby_standing(p.get("Rank"), game["rank_distribution"]))
                         for p in game["squad"]])
        self.picture.set(self.match_file("match_map.jpg"),
                         missing="No match picture" if game["match"] else "Not captured")
        for b, name in zip(self.buttons, ("match_map.jpg", "summary.jpg", "experience.jpg", "")):
            b.configure(state="normal" if self.match_file(name) else "disabled")
        self.legend_button.configure(state="normal" if self.match_file("stats.json") else "disabled")

    def match_file(self, name):
        """A file of the picked match, also before its clean-up (when the picture is still a .png and
        the stats screen still has its screenshot name)."""
        if not (self.current and self.current["match"]):
            return None
        folder = CAPTURES / self.current["match"]
        candidates = [folder / name] if name else [folder]
        if name == "match_map.jpg":
            candidates.append(folder / "match_map.png")
        elif name in ("summary.jpg", "experience.jpg"):
            try:
                stats = json.loads((folder / "stats.json").read_text())
                screen = (stats.get("summary") or {}).get("file") if name == "summary.jpg" else stats.get("experience_page")
                candidates += [folder / screen] if screen else []
            except (OSError, ValueError):
                pass
        return next((path for path in candidates if path.exists()), None)

    def rp_line(self):
        """Ranked: what the EXPERIENCE tab's read came to - the three totals and whether they were used."""
        path = self.match_file("stats.json")
        try:
            stats = json.loads(path.read_text()) if path else {}
        except (OSError, ValueError):
            return ""
        page = next((r for r in stats.get("experience_reads", []) if r.get("page") == stats.get("experience_page")), None)
        if not page:
            return ""
        totals = " + ".join(f"{page.get(k, '?')}" for k in Extract_Stats.RP_TOTALS)
        if stats.get("ranked_rp") is not None:
            return f"RP screen: {totals} = {stats['ranked_rp']:+d} (used)"
        return f"RP screen: {totals} not used - {stats.get('ranked_rp_note', '')}"

    def open(self, name):
        path = self.match_file(name)
        if path:
            open_path(path)

    # --- legends typed in ---

    def set_legends(self):
        if self.current and self.current["match"]:
            LegendDialog(self, self.current["match"], self.match_file("summary.jpg"), self.write_match)

    def write_match(self, match):
        """Rewrite the corrected match in the workbook in the background; the window re-reads the workbook
        by itself once it's saved."""
        if self.job and self.job.is_alive():
            messagebox.showinfo("Busy", "Still writing the last correction, try again in a moment.")
            return
        self.job_note.configure(text=f"Writing {match} to the workbook…", foreground=MUTED)

        def work():
            p = subprocess.run([str(PYTHON), "Sheet_Write.py", "--update", match], cwd=HERE,
                               capture_output=True, text=True)
            self.job_output.put((p.returncode, (p.stdout + p.stderr).strip()))

        self.job = threading.Thread(target=work, daemon=True)
        self.job.start()
        self.after(500, self.poll_job)

    def poll_job(self):
        if self.job_output.empty():
            self.after(500, self.poll_job)
            return
        code, output = self.job_output.get()
        if code == 0:
            self.job_note.configure(text=output.splitlines()[-1].strip() if output else "Saved", foreground=MUTED)
        else:
            self.job_note.configure(text="Couldn't write to the workbook (fixes.json is saved)", foreground="#ff8a80")
            messagebox.showerror("Workbook not updated", output[-1500:] or f"exit {code}")


