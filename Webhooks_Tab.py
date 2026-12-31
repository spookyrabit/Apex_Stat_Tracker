"""The window's Webhooks tab (Control_Panel.py): set up what Webhooks.py calls when something happens in a match."""
import queue
import threading
import tkinter as tk
from tkinter import ttk, messagebox

import Webhooks

HIDDEN = "********"
SECRET_HEADERS = ("authorization", "x-api-token", "x-api-key", "cookie")

def is_secret(name):
    return name.lower() in SECRET_HEADERS or any(w in name.lower() for w in ("token", "secret", "key"))

def shown_headers(headers):
    """Header lines for the editor: secret values hidden (the Gaze Director mark isn't one)."""
    return "\n".join(f"{k}: {HIDDEN if is_secret(k) and Webhooks.TOKEN_MARK not in v else v}"
                     for k, v in headers.items())

def read_headers(text, old):
    """The editor's lines back into headers; a value still hidden keeps what was there. ValueError for a bad line."""
    headers = {}
    for line in filter(str.strip, text.splitlines()):
        name, colon, value = line.partition(":")
        if not colon or not name.strip():
            raise ValueError(f'headers are "Name: value" lines, not {line!r}')
        name, value = name.strip(), value.strip()
        if value == HIDDEN:
            value = old.get(name, "")
        headers[name] = value
    return headers

class HookDialog(tk.Toplevel):
    def __init__(self, master, hook, names, on_save, style):
        super().__init__(master, padx=10, pady=10)
        self.title("Webhook")
        self.hook, self.names, self.on_save = hook, names, on_save
        self.columnconfigure(1, weight=1)

        def row(i, label, widget):
            ttk.Label(self, text=label).grid(row=i, column=0, sticky="nw", padx=(0, 8), pady=2)
            widget.grid(row=i, column=1, sticky="ew", pady=2)
            return widget

        def entry(i, label, value):
            box = row(i, label, ttk.Entry(self, width=64))
            box.insert(0, value)
            return box

        def box(i, label, value, height):
            text = row(i, label, tk.Text(self, width=64, height=height, font=("TkFixedFont", 9), **style))
            text.insert("1.0", value)
            return text

        self.name = entry(0, "Name", hook["name"])
        self.enabled = tk.BooleanVar(value=hook["enabled"])
        row(1, "", ttk.Checkbutton(self, text="On", variable=self.enabled))
        self.event = row(2, "Event", ttk.Combobox(self, state="readonly", values=list(Webhooks.EVENTS)))
        self.event.set(hook["event"])
        self.event.bind("<<ComboboxSelected>>", lambda e: self.describe())
        self.what = ttk.Label(self, foreground="#9a9a9a")
        self.what.grid(row=3, column=1, sticky="w")
        self.condition = entry(4, "Condition", hook.get("condition", ""))
        ttk.Label(self, text='blank, "every 3", "over 1000", "at least 5", "top 3", "at most 3" (squads left)',
                  foreground="#9a9a9a").grid(row=5, column=1, sticky="w")
        modes = ttk.Frame(self)
        self.mode_picks = {m: tk.BooleanVar(value=m in (hook.get("modes") or [])) for m in Webhooks.MODE_CHOICES}
        self.mode_boxes = [ttk.Checkbutton(modes, text=mode, variable=var) for mode, var in self.mode_picks.items()]
        for i, tick in enumerate(self.mode_boxes):
            tick.grid(row=0, column=i, padx=(0, 10))
        row(6, "Game mode", modes)
        self.mode_note = ttk.Label(self, foreground="#9a9a9a")
        self.mode_note.grid(row=7, column=1, sticky="w")
        self.method = row(8, "Method", ttk.Combobox(self, state="readonly", values=Webhooks.METHODS))
        self.method.set(hook["method"])
        self.url = entry(9, "URL", hook["url"])
        self.headers = box(10, "Headers", shown_headers(hook.get("headers", {})), 3)
        self.body = box(11, "Body", hook.get("body", ""), 5)
        ttk.Label(self, text="Placeholders: {kills} {assists} {damage} {placement} {squads_left} {legend} {map} {mode} "
                             "{event} {time}", foreground="#9a9a9a").grid(row=12, column=1, sticky="w")
        self.cooldown = entry(13, "Cooldown (s)", str(hook.get("cooldown", 0)))

        buttons = ttk.Frame(self)
        buttons.grid(row=14, column=1, sticky="e", pady=(8, 0))
        ttk.Button(buttons, text="Save", command=self.save).pack(side="left", padx=2)
        ttk.Button(buttons, text="Cancel", command=self.destroy).pack(side="left", padx=2)
        self.describe()

    def describe(self):
        what, when = Webhooks.EVENTS.get(self.event.get(), ("", ""))
        self.what.configure(text=f"{what} ({when})" if what else "")
        early = self.event.get() in Webhooks.NO_MODE_EVENTS
        for tick in self.mode_boxes:
            tick.state(["disabled" if early else "!disabled"])
        self.mode_note.configure(text="no game mode for this event: the mode isn't read yet" if early else
                                      "none ticked = any game; Not Ranked = every other mode, also one not read")

    def save(self):
        try:
            hook = Webhooks.new_hook(
                self.name.get().strip(), self.event.get(), self.url.get().strip(),
                self.body.get("1.0", "end-1c"), self.condition.get().strip(), self.method.get(),
                read_headers(self.headers.get("1.0", "end-1c"), self.hook.get("headers", {})),
                float(self.cooldown.get() or 0), self.enabled.get(),
                modes=[] if self.event.get() in Webhooks.NO_MODE_EVENTS else
                [m for m, var in self.mode_picks.items() if var.get()])
            why = Webhooks.check(hook)
            if not why and hook["name"] != self.hook["name"] and hook["name"] in self.names:
                why = "there's already a webhook of that name"
        except ValueError as e:
            why = str(e)
        if why:
            messagebox.showerror("Webhook", why[0].upper() + why[1:], parent=self)
            return
        self.on_save(self.hook["name"], hook)
        self.destroy()

class WebhooksTab(ttk.Frame):
    def __init__(self, master, text_style=None):
        super().__init__(master, padding=10)
        self.text_style = text_style or {}
        self.results = queue.Queue()
        self.data = {"gaze_url": Webhooks.GAZE_URL, "gaze_token": "", "webhooks": []}

        gaze = ttk.LabelFrame(self, text="Gaze Director", padding=8)
        gaze.pack(fill="x")
        ttk.Label(gaze, text="Address:").grid(row=0, column=0, sticky="w")
        self.url = ttk.Entry(gaze, width=34)
        self.url.grid(row=0, column=1, padx=4, sticky="w")
        ttk.Label(gaze, text="Token:").grid(row=0, column=2, padx=(10, 0))
        self.token = ttk.Entry(gaze, width=30, show="*")
        self.token.grid(row=0, column=3, padx=4)
        ttk.Button(gaze, text="Save", command=self.save_gaze).grid(row=0, column=4, padx=2)
        self.token_state = ttk.Label(gaze)
        self.token_state.grid(row=0, column=5, padx=8)
        ttk.Label(gaze, text="Preset:").grid(row=1, column=0, sticky="w", pady=(6, 0))
        self.presets = {what: key for key, (what, _) in Webhooks.presets().items()}
        self.preset = ttk.Combobox(gaze, state="readonly", width=62, values=list(self.presets))
        self.preset.grid(row=1, column=1, columnspan=3, padx=4, pady=(6, 0), sticky="w")
        ttk.Button(gaze, text="Add", command=self.add_preset).grid(row=1, column=4, padx=2, pady=(6, 0))
        ttk.Label(gaze, text="Text box:").grid(row=2, column=0, sticky="w", pady=(6, 0))
        self.box = ttk.Entry(gaze, width=20)
        self.box.insert(0, "Stats")
        self.box.grid(row=2, column=1, padx=4, pady=(6, 0), sticky="w")

        columns = {"on": ("On", 40), "name": ("Name", 200), "event": ("Event", 300), "condition": ("Condition", 90),
                   "method": ("Method", 60), "to": ("To", 200), "body": ("Body", 300)}
        self.table = ttk.Treeview(self, columns=list(columns), show="headings", height=12, selectmode="browse")
        for key, (title, width) in columns.items():
            self.table.heading(key, text=title)
            self.table.column(key, width=width, stretch=key == "body")
        self.table.pack(fill="both", expand=True, pady=8)
        self.table.bind("<Double-1>", lambda e: self.edit())

        buttons = ttk.Frame(self)
        buttons.pack(fill="x")
        for label, command in (("New", self.new), ("Edit", self.edit), ("On / off", self.toggle),
                               ("Test", self.test), ("Delete", self.delete)):
            ttk.Button(buttons, text=label, command=command).pack(side="left", padx=2)
        self.said = ttk.Label(self, wraplength=1100, justify="left")
        self.said.pack(fill="x", pady=(8, 0))

        self.bind("<Map>", lambda e: self.reload())
        self.reload(fill=True)
        self.poll()

    def reload(self, fill=False):
        try:
            self.data = Webhooks.load()
        except (ValueError, OSError) as e:
            self.say(f"{Webhooks.CONFIG_FILE.name} doesn't read: {e}")
            return
        if fill:
            self.url.delete(0, "end")
            self.url.insert(0, self.data["gaze_url"])
        self.token_state.configure(text="token set" if self.data["gaze_token"] else "no token yet")
        chosen = self.table.selection()
        self.table.delete(*self.table.get_children())
        for h in self.data["webhooks"]:
            self.table.insert("", "end", iid=h["name"], values=(
                "yes" if h.get("enabled") else "", h["name"], Webhooks.rule(h), h.get("condition", ""), h["method"],
                Webhooks.origin(h["url"]), h.get("body", "")))
        self.table.selection_set([c for c in chosen if self.table.exists(c)])

    def say(self, text):
        self.said.configure(text=text)

    def save(self):
        """Written? (Not over a file that doesn't read.)"""
        try:
            Webhooks.save(self.data)
        except (ValueError, OSError) as e:
            self.say(f"Not saved: {Webhooks.CONFIG_FILE.name}: {e}")
            return False
        self.reload()
        return True

    def save_gaze(self):
        url = self.url.get().strip().rstrip("/")
        if not url.startswith(("http://", "https://")):
            self.say("The address must start with http:// or https://")
            return
        old = Webhooks.origin(self.data["gaze_url"])
        for h in self.data["webhooks"]:
            if Webhooks.origin(h["url"]) == old:
                h["url"] = url + h["url"][len(old):]
        self.data["gaze_url"] = url
        if self.token.get().strip():
            self.data["gaze_token"] = self.token.get().strip()
        self.token.delete(0, "end")
        if self.save():
            self.say("Saved.")

    def add_preset(self):
        key = self.presets.get(self.preset.get())
        if not key:
            self.say("Pick a preset first.")
            return
        added = Webhooks.add_preset(self.data, key, self.box.get().strip() or "Stats")
        if self.save():
            self.say(f"Added, switched off: {', '.join(added)}. Test them, then On / off." if added else "Already there.")

    def chosen(self):
        picked = self.table.selection()
        hook = Webhooks.find(self.data, picked[0]) if picked else None
        if not hook:
            self.say("Pick a webhook first.")
        return hook

    def dialog(self, hook):
        HookDialog(self, hook, {h["name"] for h in self.data["webhooks"]}, self.put, self.text_style)

    def put(self, old_name, hook):
        self.data = Webhooks.load()
        hooks = self.data["webhooks"]
        at = next((i for i, h in enumerate(hooks) if h["name"] == old_name), None)
        if at is None:
            hooks.append(hook)
        else:
            hooks[at] = hook
        self.save()

    def new(self):
        self.dialog(Webhooks.new_hook("", "kill", "http://", cooldown=0))

    def edit(self):
        hook = self.chosen()
        if hook:
            self.dialog(hook)

    def toggle(self):
        hook = self.chosen()
        if hook:
            hook["enabled"] = not hook.get("enabled")
            self.save()

    def delete(self):
        hook = self.chosen()
        if hook and messagebox.askyesno("Webhook", f"Delete '{hook['name']}'?", parent=self):
            self.data["webhooks"].remove(hook)
            self.save()

    def test(self):
        hook = self.chosen()
        if not hook:
            return
        self.say(f"Sending '{hook['name']}'...")
        data = self.data
        threading.Thread(target=lambda: self.results.put(f"{hook['name']}: {Webhooks.test_hook(hook, data)}"),
                         daemon=True).start()

    def poll(self):
        try:
            while True:
                self.say(self.results.get_nowait())
        except queue.Empty:
            pass
        self.after(200, self.poll)
