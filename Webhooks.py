"""
Call webhooks when something happens in a match (a kill, being knocked, a win...).

Set them up in the window (Control_Panel.py, Webhooks tab) or here:
    python Webhooks.py list
    python Webhooks.py token                     # paste your Gaze Director token (not shown, not logged)
    python Webhooks.py presets                   # ready-made Gaze Director webhooks
    python Webhooks.py add kill-surprise         # add one (it starts off)
    python Webhooks.py test "Kill: Surprise !!"  # send it now with sample values
    python Webhooks.py on "Kill: Surprise !!"    # (off, remove)

They're kept in webhooks.json (not in git, readable by you only). The running capture picks changes up by itself.
Nothing is sent until a webhook is switched on. Which events exist: Live_Events.py.
"""
import argparse
import getpass
import json
import os
import queue
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qsl, quote, unquote, urlsplit

CONFIG_FILE = Path(__file__).parent / "webhooks.json"
# Gaze Director's default address (it listens on the docker0 address unless that fails, then 127.0.0.1)
GAZE_URL = "http://172.17.0.1:8931"
TOKEN_MARK = "{gaze_token}"      # filled in at send time, and only for calls to gaze_url's own address
TIMEOUT = 3.0                    # s per try
RETRY_WAIT = 1.1                 # s before the one retry (Gaze Director refuses the same filter again within 1 s)
RETRY_STATUS = (429, 502, 503, 504)
QUEUE_SIZE = 32
STALE_AFTER = 10.0               # s a call may wait behind a slow receiver: later it's not sent (too late on a stream)
METHODS = ("POST", "GET", "PUT", "PATCH", "DELETE")
# The game modes a webhook can be limited to (the names Extract_Stats.MODES reads off the legend select screen). Mixtape's
# Control / Gun Run / Team Deathmatch call nothing at all, so they're not offered
GAME_MODES = ("Ranked", "Trios", "Duos", "Wildcard", "Bot Royale")
NOT_RANKED = "Not Ranked"        # a rule for every other game, also a new or unread mode
MODE_CHOICES = GAME_MODES + (NOT_RANKED,)
MIXTAPE_MODES = ("Control", "Gun Run", "Team Deathmatch", "Mixtape")          # not even "Not Ranked" fires in these
NO_MODE_EVENTS = ("match_start",)    # they come before the mode is read, so they can't have a game mode rule

# event -> (what it is, when it's known)
EVENTS = {
    "match_start": ("A match starts (dropship / first moment in game)", "live"),
    "kill": ("You get a kill", "live"),
    "assist": ("You get an assist", "live"),
    "damage": ("Your damage goes up", "live"),
    "knocked": ("You're knocked down", "live"),
    "death": ("You die", "live"),
    "squads_left": ("Fewer squads are left (each drop of SQUADS LEFT)", "live"),
    "match_end": ("The match is over (its stats screen shows)", "on the stats screen"),
    "placement": ("Your squad's place is known", "on the stats screen"),
    "win": ("Your squad won", "on the stats screen"),
}
# which number a condition looks at ({kills} counts for "kill", and so on)
COUNTED = {"kill": "kills", "assist": "assists", "damage": "damage", "placement": "placement",
           "squads_left": "squads_left"}
SAMPLE = {"kills": 3, "assists": 1, "damage": 1250, "placement": 2, "legend": "Wraith", "map": "Storm Point",
          "mode": "Trios", "squads_left": 3}

# ---------------------------
# SETTINGS FILE
# ---------------------------

def load(path=None):
    """{"gaze_url", "gaze_token", "webhooks": [...]}. Raises ValueError for a file that doesn't read."""
    path = Path(path or CONFIG_FILE)
    data = {"gaze_url": GAZE_URL, "gaze_token": "", "webhooks": []}
    try:
        kept = json.loads(path.read_text())
    except FileNotFoundError:
        return data
    if not isinstance(kept, dict):
        raise ValueError("not a JSON object")
    return {**data, **kept}

def save(data, path=None):
    path = Path(path or CONFIG_FILE)
    load(path)                   # (ValueError: a file with a typo in it isn't overwritten, its token would be gone)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)     # (it holds tokens)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)

def find(data, name):
    return next((h for h in data["webhooks"] if h["name"] == name), None)

def new_hook(name, event, url, body="", condition="", method="POST", headers=None, cooldown=0, enabled=False,
             modes=()):
    """`modes`: game modes it's limited to (none = any game). Older webhooks.json files have no "modes": any game."""
    return {"name": name, "enabled": enabled, "event": event, "condition": condition, "method": method,
            "url": url, "headers": dict(headers or {}), "body": body, "cooldown": cooldown, "modes": list(modes or [])}

def rule(hook):
    """What sets the webhook off, as the Webhooks tab and `list` show it: "Win · Ranked", "Kill", ..."""
    text = hook["event"].replace("_", " ").capitalize()
    modes = hook.get("modes") or []
    if not isinstance(modes, list):          # (typed by hand: check() says what's wrong with it)
        modes = [modes]
    return f"{text} · {', '.join(map(str, modes))}" if modes else text

def fits_mode(hook, mode):
    """A webhook limited to some game modes fires only in a game whose mode is picked, so a mode not known ("") never
    sets off a Ranked one. "Not Ranked" is every game not read as Ranked (unknown ones too), Mixtape's aside."""
    modes = hook.get("modes") or []
    return not modes or mode in modes or (NOT_RANKED in modes and mode != "Ranked" and mode not in MIXTAPE_MODES)

def parse_condition(text):
    """"" / "every 3" / "over 1000" / "at least 3" / "at most 3" (also "top 3") -> (kind, number) or None.
    ValueError if it isn't one of those."""
    text = str(text or "").strip().lower()
    if not text:
        return None
    m = re.fullmatch(r"(every|over|at least|at most|top)\s*(\d+)", text)
    if not m or int(m.group(2)) < 1:
        raise ValueError(f'condition {text!r}: use "every N", "over N", "at least N", "at most N" or "top N"')
    return {"top": "at most"}.get(m.group(1), m.group(1)), int(m.group(2))

def check(hook):
    """Why this webhook can't be used, or None."""
    if not str(hook.get("name", "")).strip():
        return "it needs a name"
    if hook.get("event") not in EVENTS:
        return f"unknown event {hook.get('event')!r}"
    if hook.get("method") not in METHODS:
        return f"method must be one of {', '.join(METHODS)}"
    try:
        parts = urlsplit(str(hook.get("url", "")))
        parts.port
    except ValueError:
        return "the URL doesn't read"
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return "the URL must start with http:// or https://"
    if "@" in parts.netloc:
        return "no name:password@ in the URL (use an Authorization header)"
    if not isinstance(hook.get("headers") or {}, dict) or not isinstance(hook.get("body") or "", str):
        return 'the headers must be {"Name": "value"} and the body a text'
    try:
        condition = parse_condition(hook.get("condition"))
        if float(hook.get("cooldown") or 0) < 0:
            return "the cooldown can't be negative"
    except ValueError as e:
        return str(e)
    modes = hook.get("modes") or []
    if not isinstance(modes, list) or any(m not in MODE_CHOICES for m in modes):
        return f"game mode must be any or some of: {', '.join(MODE_CHOICES)}"
    if modes and hook["event"] in NO_MODE_EVENTS:
        return f"a {hook['event']} can't have a game mode rule (the mode isn't read yet)"
    if condition and hook["event"] not in COUNTED:
        return f"a {hook['event']} has no number for a condition"
    if condition and hook["event"] == "squads_left" and condition[0] != "at most":
        return 'a squads_left takes "at most N" (blank: every drop)'
    if condition and hook["event"] == "placement" and condition[0] == "every":
        return '"every" doesn\'t go with a placement'
    return None

def matches(hook, event):
    """Does this event ({"event", its number, "old" for a counter}) meet the webhook's condition?"""
    if hook["event"] != event["event"]:
        return False
    condition = parse_condition(hook.get("condition"))
    if not condition:
        return True
    kind, n = condition
    value = event.get(COUNTED[event["event"]])
    if value is None:
        return False
    if event["event"] == "placement":
        return {"at most": value <= n, "at least": value >= n, "over": value > n}.get(kind, False)
    if event["event"] == "squads_left":       # once, as it drops to n or fewer
        return kind == "at most" and value <= n < event.get("old", value + 1)
    old = event.get("old", value - 1)
    if kind == "every":
        return value // n > old // n
    if kind == "over":                       # once, as it crosses the line
        return old <= n < value
    if kind == "at least":
        return old < n <= value
    return value <= n

# ---------------------------
# BUILDING A CALL
# ---------------------------

def fill(text, values, encode=str):
    return re.sub(r"\{(\w+)\}", lambda m: encode(values[m.group(1)]) if m.group(1) in values else m.group(0), text)

def fill_json(item, values):
    if isinstance(item, str):
        return fill(item, values)
    if isinstance(item, list):
        return [fill_json(i, values) for i in item]
    if isinstance(item, dict):
        return {k: fill_json(v, values) for k, v in item.items()}
    return item

def origin(url):
    """scheme://host:port only (a path or query can hold a secret, so this is all that's ever logged)."""
    try:
        parts = urlsplit(url)
        return f"{parts.scheme}://{parts.hostname}" + (f":{parts.port}" if parts.port else "")
    except ValueError:
        return "?"

def url_secrets(url):
    """The parts of a URL that can be a secret (Discord's and n8n's webhook paths are), as a receiver may repeat them."""
    parts = urlsplit(url)
    whole = [parts.path.strip("/"), parts.query, *(v for _, v in parse_qsl(parts.query))]
    found = [s for s in whole if len(s) >= 6] + [s for s in parts.path.split("/") if len(s) >= 16]
    return found + [unquote(s) for s in found]

def build(hook, values, data):
    """The call to make: {"name", "method", "url", "headers", "body" (bytes or None), "secrets"}."""
    url = fill(hook["url"], values, lambda v: quote(str(v), safe=""))
    token = data.get("gaze_token", "") if origin(url) == origin(data.get("gaze_url", "")) else ""
    headers = {}
    for key, value in (hook.get("headers") or {}).items():
        value = fill(str(value).replace(TOKEN_MARK, token), values)
        headers[key] = re.sub(r"[\r\n]+", " ", value)
    body, text = None, hook.get("body") or ""
    if text.strip() and hook["method"] != "GET":
        try:                                   # JSON: placeholders filled inside its strings, so quotes stay right
            text, kind = json.dumps(fill_json(json.loads(text), values)), "application/json"
        except ValueError:
            text = fill(text, values)
            kind = "application/json" if text.lstrip()[:1] in "{[" else "text/plain; charset=utf-8"
        body = text.encode()
        if not any(k.lower() == "content-type" for k in headers):
            headers["Content-Type"] = kind
    secrets = [v for v in list(headers.values()) + [data.get("gaze_token", "")] if len(v) >= 6]
    secrets += [v.split(" ", 1)[1] for v in secrets if v.lower().startswith("bearer ")]
    return {"name": hook["name"], "method": hook["method"], "url": url, "headers": headers, "body": body,
            "secrets": secrets + url_secrets(url)}

def merge_timed(calls):
    """One event setting off Gaze Director's same timed filter twice (win and top 3 both give the Crown): only the
    longest is sent - the second would be refused (same filter within 1 s)."""
    best, out = {}, []
    for call in calls:
        key = duration = None
        if urlsplit(call["url"]).path.rstrip("/").endswith("/filters/timed") and call["body"]:
            try:
                body = json.loads(call["body"])
                duration = float(body["duration"])
                key = (call["url"], str(body["filter"]), body.get("mode"), json.dumps(call["headers"], sort_keys=True))
            except (ValueError, KeyError, TypeError):
                key = None
        if key is None:
            out.append(call)
        elif key not in best:
            best[key] = (len(out), duration)
            out.append(call)
        elif duration > best[key][1]:
            out[best[key][0]] = call
            best[key] = (best[key][0], duration)
    return out

# ---------------------------
# SENDING
# ---------------------------

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):        # (it would carry the token along to wherever it points)
        return None

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())

def redact(text, secrets):
    for secret in sorted(secrets, key=len, reverse=True):
        text = text.replace(secret, "***")
    return text

def send_once(call, timeout=TIMEOUT):
    """(status or None if nothing answered, what went wrong or "")."""
    try:
        request = urllib.request.Request(call["url"], data=call["body"], headers=call["headers"], method=call["method"])
        if request.type not in ("http", "https"):
            return 0, "only http and https"
        with _OPENER.open(request, timeout=timeout) as response:
            response.read(1024)
            return response.status, ""
    except urllib.error.HTTPError as e:
        try:
            raw = e.read(8192).decode("utf-8", "replace")
        except OSError:
            raw = ""
        try:
            said = json.loads(raw)
            text = str(said["error"])
            if said.get("valid"):
                names = [str(v) for v in said["valid"]]
                text += f" (it has: {', '.join(names[:12])}{', ...' if len(names) > 12 else ''})"
        except (ValueError, KeyError, TypeError):
            text = raw.strip().replace("\n", " ")[:200] or str(e.reason)
        return e.code, redact(text, call["secrets"])
    except Exception as e:                    # refused, timed out, a bad header...
        reason = getattr(e, "reason", e)
        return None, redact(f"{reason.__class__.__name__}: {reason}", call["secrets"])

def send(call, timeout=TIMEOUT, wait=RETRY_WAIT, retry=True):
    """send_once, plus one retry when it can't have been acted on: nothing listening, or told to come back."""
    status, problem = send_once(call, timeout)
    if retry and (status in RETRY_STATUS or (status is None and "ConnectionRefused" in problem)):
        time.sleep(wait)
        status, problem = send_once(call, timeout)
    return status, problem

def log(text):
    print(f"[{datetime.now():%H:%M:%S}] {text}", flush=True)

class Sender:
    """Its own thread and a small queue, so a slow or missing receiver never holds up the capture."""

    def __init__(self, size=QUEUE_SIZE, timeout=TIMEOUT, wait=RETRY_WAIT, say=log, stale=STALE_AFTER):
        self.queue = queue.Queue(maxsize=size)       # (when it was put in, call)
        self.timeout, self.wait, self.say, self.stale = timeout, wait, say, stale
        self.down = set()             # addresses that don't answer: said once, then quiet until they do
        self.refused = {}             # webhook name -> the last refusal logged for it
        self.full = False
        self.thread = None

    def put(self, call):
        if self.thread is None:
            self.thread = threading.Thread(target=self.run, daemon=True, name="webhooks")
            self.thread.start()
        try:
            self.queue.put_nowait((time.monotonic(), call))
            self.full = False
        except queue.Full:
            if not self.full:
                self.say(f"Webhooks: too many waiting, dropping '{call['name']}' (and more until there's room)")
            self.full = True

    def run(self):
        while True:
            put, call = self.queue.get()
            try:
                if time.monotonic() - put > self.stale:
                    self.say(f"Webhook '{call['name']}' not sent: it waited over {self.stale:g} s")
                else:
                    self.deliver(call)
            except Exception as e:
                self.say(f"Webhook '{call['name']}' failed: {e.__class__.__name__}")
            finally:
                self.queue.task_done()

    def deliver(self, call):
        where = origin(call["url"])
        status, problem = send(call, self.timeout, self.wait, retry=where not in self.down)
        if status is None:
            if where not in self.down:
                self.down.add(where)
                self.say(f"Webhook '{call['name']}': {where} doesn't answer ({problem}); not said again until it does")
            return
        if where in self.down:
            self.down.discard(where)
            self.say(f"Webhooks: {where} answers again")
        if 200 <= status < 300:
            self.refused.pop(call["name"], None)
            self.say(f"Webhook '{call['name']}' sent ({status})")
        elif self.refused.get(call["name"]) != (status, problem):
            self.refused[call["name"]] = (status, problem)
            self.say(f"Webhook '{call['name']}' refused by {where}: {status} {problem}")

class Dispatcher:
    """Events in -> the webhooks that want them, queued. Re-reads webhooks.json when it changes."""

    def __init__(self, path=None, sender=None, clock=time.monotonic, say=log):
        self.path = Path(path or CONFIG_FILE)
        self.sender = sender or Sender(say=say)
        self.clock, self.say = clock, say
        self.data, self.hooks, self.stamp = load(os.devnull + ".none"), [], None
        self.last_sent = {}           # webhook name -> when (cooldown)

    def refresh(self):
        try:
            stamp = self.path.stat().st_mtime_ns
        except OSError:
            stamp = None
        if stamp == self.stamp:
            return
        self.stamp = stamp
        try:
            self.data = load(self.path)
            hooks = [h for h in self.data["webhooks"] if h.get("enabled")]
            self.hooks = []
            for hook in hooks:
                why = check(hook)
                if why:
                    self.say(f"Webhook '{hook.get('name')}' left out: {why}")
                else:
                    self.hooks.append(hook)
        except Exception as e:        # half-typed by hand, say: nothing is sent until it reads
            self.hooks = []
            self.say(f"Webhooks: {self.path.name} doesn't read ({e.__class__.__name__}); none are sent")

    def active(self):
        self.refresh()
        return bool(self.hooks)

    def mode_rules(self):
        """Does a switched-on webhook pick game modes (so the game's mode has to be read)?"""
        self.refresh()
        return any(h.get("modes") for h in self.hooks)

    def uses(self, *names):
        """Does any switched-on webhook use one of these placeholders?"""
        return any("{%s}" % n in " ".join([h["url"], h.get("body") or "", *map(str, (h.get("headers") or {}).values())])
                   for h in self.hooks for n in names)

    def wants(self, *events):
        """Is a switched-on webhook set off by one of these events?"""
        return any(h["event"] in events for h in self.hooks)

    def emit(self, events, info=None):
        """Events that happened at the same moment. `info`: match-wide values ({legend}, {map}, {mode}...)."""
        self.refresh()
        calls, now = [], self.clock()
        for event in events:
            values = {"legend": "", "map": "", "mode": "", "kills": 0, "assists": 0, "damage": 0, "placement": "",
                      "squads_left": "",
                      "time": datetime.now().strftime("%H:%M:%S"), **(info or {}),
                      **{k: v for k, v in event.items() if k != "old"}}
            for hook in self.hooks:
                if not matches(hook, event) or not fits_mode(hook, values["mode"]):
                    continue
                last = self.last_sent.get(hook["name"])
                if last is not None and now - last < float(hook.get("cooldown") or 0):
                    continue
                self.last_sent[hook["name"]] = now
                calls.append(build(hook, values, self.data))
        for call in merge_timed(calls):
            self.sender.put(call)

def test_hook(hook, data, timeout=TIMEOUT):
    """Send it now with sample values (on or off, no cooldown). Returns a line saying how it went."""
    why = check(hook)
    if why:
        return f"Not sent: {why}"
    values = {**SAMPLE, "event": hook["event"], "time": datetime.now().strftime("%H:%M:%S"), "match": "test"}
    status, problem = send(build(hook, values, data), timeout)
    if status is None:
        return f"No answer from {origin(hook['url'])}: {problem}"
    if 200 <= status < 300:
        return f"OK ({status})"
    hint = " Set the token first." if status == 401 else ""
    return f"Refused: {status} {problem}.{hint}"

# ---------------------------
# GAZE DIRECTOR PRESETS
# ---------------------------

def presets(url=GAZE_URL, box="Stats"):
    """key -> (what it does, [webhooks]). `box`: the name of a text box made in Gaze Director."""
    url = url.rstrip("/")
    auth = {"Authorization": f"Bearer {TOKEN_MARK}"}
    name = quote(box, safe="")

    def hook(title, event, path, body, condition="", modes=()):
        return new_hook(title, event, url + path, json.dumps(body) if body else "", condition, headers=auth,
                        modes=modes)

    def timed(title, event, filter_name, seconds, condition="", modes=()):
        return hook(title, event, "/filters/timed", {"filter": filter_name, "duration": seconds}, condition, modes)

    def words(title, event, text, modes=()):
        return hook(title, event, f"/textbox/{name}/text", {"text": text}, modes=modes)

    not_ranked = (NOT_RANKED,)                  # the Crown's win: Ranked has its own presets
    ranked = ("Ranked",)

    return {
        "kill-surprise": ("On a kill: \"Surprise !!\" for 5 s", [timed("Kill: Surprise !!", "kill", "Surprise !!", 5)]),
        "top3-crown": ("Top 3 finish: Crown for 30 s",
                       [timed("Top 3: Crown", "placement", "Crown", 30, "top 3")]),
        "death-x-eyes": ("When you die: X eyes for 4 s", [timed("Death: X eyes", "death", "X eyes", 4)]),
        "win": (f"Win (not Ranked): Crown for 60 s and CHAMPION in text box '{box}'",
                [timed("Win: Crown", "win", "Crown", 60, modes=not_ranked),
                 words("Win: CHAMPION text", "win", "CHAMPION", modes=not_ranked),
                 timed("Win: show the box", "win", box, 60, modes=not_ranked)]),
        "ranked-king-look": ("Ranked win: \"King look\" for 60 s",
                             [timed("Ranked win: King look", "win", "King look", 60, modes=ranked)]),
        "ranked-badge-rain": ("Ranked win: \"Picture rain\" (Apex Predator badges) for 20 s",
                              [timed("Ranked win: badge rain", "win", "Picture rain", 20, modes=ranked)]),
        "knocked-crack": ("Knocked down: Screen crack for 5 s",
                          [timed("Knocked: Screen crack", "knocked", "Screen crack", 5)]),
        "streak-demon": ("Every 3rd kill in a match: Demon eyes for 10 s",
                         [timed("Kill streak: Demon eyes", "kill", "Demon eyes", 10, "every 3")]),
        "kill-counter": (f"Text box '{box}' says \"<n> kills\", updated on each kill",
                         [words("Kill counter: reset", "match_start", "0 kills"),
                          words("Kill counter: update", "kill", "{kills} kills"),
                          hook("Kill counter: show", "kill", f"/textbox/{name}", {"state": "show"})]),
        "clear": ("Match start: end any timed filters",
                  [hook("Match start: clear filters", "match_start", "/filters/timed/clear", None)]),
    }

def add_preset(data, key, box="Stats"):
    """Add a preset's webhooks (switched off). Returns the names added (ones already there are left alone)."""
    added = []
    for hook in presets(data.get("gaze_url") or GAZE_URL, box)[key][1]:
        if not find(data, hook["name"]):
            data["webhooks"].append(hook)
            added.append(hook["name"])
    return added

# ---------------------------
# MAIN SCRIPT
# ---------------------------

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["list", "events", "presets", "add", "token", "url", "test", "on", "off",
                                            "remove"])
    parser.add_argument("name", nargs="?", help="webhook name (test/on/off/remove), preset (add) or address (url)")
    parser.add_argument("--box", default="Stats", help="Gaze Director text box the presets write to")
    args = parser.parse_args(argv)
    data = load()

    if args.command == "events":
        for key, (what, when) in EVENTS.items():
            print(f"{key:12} {what} [{when}]")
    elif args.command == "presets":
        for key, (what, _) in presets(box=args.box).items():
            print(f"{key:14} {what}")
    elif args.command == "list":
        for h in data["webhooks"]:
            print(f"{'on ' if h.get('enabled') else 'off'}  {h['name']:28} {rule(h):22} "
                  f"{h.get('condition') or '':10} {h['method']} {origin(h['url'])}")
        print(f"Gaze Director: {data['gaze_url']}, token {'set' if data['gaze_token'] else 'NOT set'}")
    elif args.command == "token":
        data["gaze_token"] = getpass.getpass("Gaze Director token (not shown): ").strip()
        save(data)
        print("Saved." if data["gaze_token"] else "Token cleared.")
    elif args.command == "url":
        if not args.name or urlsplit(args.name).scheme not in ("http", "https"):
            sys.exit("url http://host:port")
        old, new = origin(data["gaze_url"]), args.name.rstrip("/")
        for h in data["webhooks"]:
            if origin(h["url"]) == old:
                h["url"] = new + h["url"][len(old):]
        data["gaze_url"] = new
        save(data)
    elif args.command == "add":
        if args.name not in presets(box=args.box):
            sys.exit("Unknown preset; see: python Webhooks.py presets")
        added = add_preset(data, args.name, args.box)
        save(data)
        print("Added (off): " + ", ".join(added) if added else "Already there.")
    else:
        hook = find(data, args.name)
        if not hook:
            sys.exit("No webhook of that name; see: python Webhooks.py list")
        if args.command == "test":
            said = test_hook(hook, data)
            print(said)
            sys.exit(0 if said.startswith("OK") else 1)
        if args.command == "remove":
            data["webhooks"].remove(hook)
        else:
            hook["enabled"] = args.command == "on"
        save(data)

if __name__ == "__main__":
    main()
