"""The window's Maps tab (Control_Panel.py): each map's heatmap and item layers, where the endgame rings ended up."""
import json
import tkinter as tk
from collections import Counter
from tkinter import ttk

import cv2
import numpy as np
from PIL import Image, ImageTk

import Map_View
import Match_Map

from Panel_Common import (
    BORDER, ITEM_LAYERS, LAYER_VIEWS, MAP_DIM, MAP_LAYERS, MAPS, MUTED, RAISED, SELECTED, SURFACE, TEXT_COLOUR, MapView,
    Tooltip, fmt_num, fmt_pct, open_path, summary)


# ---------------------------
# MAPS TAB
# ---------------------------

class MapsTab(ttk.Frame):
    def __init__(self, master):
        super().__init__(master, padding=10)
        left = ttk.Frame(self)
        left.pack(side="left", fill="y")
        ttk.Label(left, text="Map", font=("TkDefaultFont", 10, "bold")).pack(anchor="w")
        self.maps = tk.Listbox(left, width=22, height=12, exportselection=False, activestyle="none",
                               font=("TkDefaultFont", 11), background=SURFACE, foreground=TEXT_COLOUR,
                               selectbackground=SELECTED, selectforeground=TEXT_COLOUR, relief="flat",
                               highlightthickness=1, highlightcolor=BORDER, highlightbackground=BORDER)
        self.maps.pack(fill="y", expand=True, pady=(4, 0))
        self.maps.bind("<<ListboxSelect>>", lambda e: self.refresh())
        # The item layers: a button with each item's icon, apart from the map layers
        ttk.Label(left, text="Items", font=("TkDefaultFont", 10, "bold")).pack(anchor="w", pady=(10, 4))
        items = ttk.Frame(left)
        items.pack(anchor="w")
        self.layers, self.icons = {}, []          # (file, part) -> on?
        for file, kind, label, about in ITEM_LAYERS:
            self.layers[file, "both"] = tk.BooleanVar(value=False)
            icon = np.full((30, 30, 3), [int(RAISED[i:i + 2], 16) for i in (5, 3, 1)], np.uint8)    # (BGR)
            Match_Map.draw_item(icon, (15, 15), kind, 12)
            self.icons.append(ImageTk.PhotoImage(Image.fromarray(icon[..., ::-1].copy())))
            button = ttk.Checkbutton(items, image=self.icons[-1], variable=self.layers[file, "both"], style="Toolbutton",
                                     command=self.refresh)
            button.pack(side="left", padx=(0, 4))
            Tooltip(button, about)

        right = ttk.Frame(self, padding=(12, 0, 0, 0))
        right.pack(side="left", fill="both", expand=True)
        # Two rows: the layers split into parts (a group's name before its buttons: "Heatmap: Heat Landings"), then the
        # whole layers - one row didn't fit the window's default width
        grouped, single = ttk.Frame(right), ttk.Frame(right)
        grouped.pack(fill="x")
        single.pack(fill="x", pady=(4, 0))
        ttk.Label(grouped, text="Show:", foreground=MUTED).pack(side="left", padx=(0, 6))
        group = None
        for file, part, in_group, label, about, on in MAP_LAYERS:
            self.layers[file, part] = tk.BooleanVar(value=on)
            row = grouped if in_group else single
            if in_group and in_group != group:
                ttk.Label(row, text=f"{in_group}:", foreground=MUTED).pack(side="left", padx=(8, 3))
            group = in_group
            button = ttk.Checkbutton(row, text=label, variable=self.layers[file, part], style="Toolbutton",
                                     command=self.refresh)
            button.pack(side="left", padx=(0, 3))
            Tooltip(button, about)                 # (what it shows: on hover, so the map keeps its room)
        self.poi_names = tk.BooleanVar(value=True)
        ttk.Checkbutton(single, text="POI names", variable=self.poi_names, style="Toolbutton",
                        command=self.refresh).pack(side="left", padx=(0, 4))
        ttk.Button(single, text="Open in browser", command=self.open_svg).pack(side="right")
        self.about = ttk.Label(right, text="", foreground=MUTED, wraplength=700, justify="left")
        self.about.pack(fill="x", pady=(6, 0))
        self.stats = ttk.Label(right, text="", font=("TkDefaultFont", 10, "bold"), wraplength=700, justify="left")
        self.stats.pack(fill="x", pady=(2, 6))
        self.picture = MapView(right, dim=MAP_DIM)
        self.picture.pack(fill="both", expand=True)
        self.games, self.shown, self.scene_map = [], None, None

    def show(self, games):
        """games: filtered by everything except the map (this tab picks the map itself)."""
        self.games = games
        names = sorted(p.name for p in MAPS.iterdir() if p.is_dir()) if MAPS.is_dir() else []
        counts = Counter(g["map"] for g in games)
        chosen = self.chosen()
        self.map_names = names
        self.maps.delete(0, "end")
        for name in names:
            self.maps.insert("end", f"{name}  ({counts.get(name, 0)})")
        if names:
            index = names.index(chosen) if chosen in names else max(range(len(names)), key=lambda i: counts.get(names[i], 0))
            self.maps.selection_set(index)
        self.refresh()

    def chosen(self):
        picked = self.maps.curselection()
        return self.map_names[picked[0]] if picked and getattr(self, "map_names", None) else None

    def refresh(self, force=True):
        name = self.chosen()
        if not name:
            return
        layers = [((file, part), f"{group} {label.lower()}" if group else label, about)
                  for file, part, group, label, about, _ in MAP_LAYERS] + \
            [((file, "both"), label, about) for file, _, label, about in ITEM_LAYERS]
        on = [choice for choice, *_ in layers if self.layers[choice].get()]
        games = [g for g in self.games if g["map"] == name]
        if games:
            s = summary(games)
            landings = Counter(g["poi"] for g in games if g["poi"]).most_common(3)
            self.stats.configure(text=f"{name}: {s['games']} games · {s['wins']} wins ({fmt_pct(s['win_rate'])}) · "
                                      f"avg place {fmt_num(s['placement'], 1)} · {fmt_num(s['damage'])} damage / game · "
                                      f"{fmt_num(s['kills'], 2)} kills / game"
                                      + (" · most landed: " + ", ".join(f"{p} ({n})" for p, n in landings) if landings else ""))
        else:
            self.stats.configure(text=f"{name}: no games with these filters")
        folder = MAPS / name
        # Remade when the map, the layers picked or any of their files change (heatmaps are redrawn after every match)
        key = (name, tuple(on), self.poi_names.get(),
               tuple((folder / f).stat().st_mtime if (folder / f).exists() else None for f, _ in on))
        if not force and key == self.shown:
            return
        self.shown = key
        missing = [label for (file, part), label, _ in layers if (file, part) in on and not (folder / file).exists()]
        try:
            scene = self.scene(folder, on)
        except OSError:                    # a layer half-written: the next poll tries again
            self.shown = None
            return
        note = f"No {', '.join(missing)} for {name} yet: drawn after a captured match on this map." if missing else None
        self.about.configure(text="Just the map: pick layers to show on it (items: the icons under the map list)." if not on
                             else "Hover over a button for what it shows.")
        # The same map again (a layer turned on, or redrawn after a match): stay where you'd zoomed to
        self.picture.set(scene, keep_view=name == self.scene_map, missing=f"No map picture for {name}.")
        self.scene_map = name
        self.about.configure(text=self.about.cget("text") + "  Wheel: zoom · drag: move · double-click: whole map." +
                             ("\n" + note if note else ""))

    def scene(self, folder, on):
        """(map picture, layer pictures, marks, map size) for the MapView; None if there's no map picture."""
        base = next((folder / f for f in ("reference_clean.png", "reference.png") if (folder / f).exists()), None)
        if not base:
            return None
        picture = cv2.imread(str(base))
        pictures, marks, loaded = [], [], {}
        for f, part in on:                 # (file, "picture" / "marks" / "both"), bottom to top
            if not (folder / f).exists():
                continue
            if f not in loaded:
                loaded[f] = Map_View.load_layer(folder / f)
            layer, layer_marks = loaded[f]
            if part in ("picture", "both"):
                pictures.append(layer)
            if part in ("marks", "both"):
                marks += layer_marks
        if self.poi_names.get() and (folder / "pois.json").exists():
            marks += Map_View.poi_marks(json.loads((folder / "pois.json").read_text())["pois"])
        return picture, pictures, marks, picture.shape[1::-1]

    def open_svg(self):
        """The map as shown (layers picked, POI names) as one SVG, opened in the browser to zoom into."""
        name = self.chosen()
        scene = self.picture.scene
        if not name or not scene:
            return
        folder = MAPS / name
        base = next(folder / f for f in ("reference_clean.png", "reference.png") if (folder / f).exists())
        order = [(f, part) for f, part, *_ in MAP_LAYERS] + [(f, "both") for f, *_ in ITEM_LAYERS]   # bottom to top
        layers = [(folder / f, 1.0) for f, part in order
                  if self.layers[f, part].get() and part in ("picture", "both") and (folder / f).exists()]
        LAYER_VIEWS.mkdir(parents=True, exist_ok=True)
        out = Map_View.write_svg(LAYER_VIEWS / f"{name}.svg", scene[3], [(base, 1.0)] + layers, scene[2], name,
                                 dim=MAP_DIM, embed=True)
        open_path(out)

    def poll(self):
        """Layers are redrawn after every match: pick up a new one."""
        self.refresh(force=False)


