"""Webhooks.py against a local test receiver (port 0): settings file, conditions, placeholders, the token only to Gaze
Director and never in the log, one retry, a closed app said once, no redirects, cooldown, the bounded queue, the
presets (all off) and the Test line. No cv2."""
import contextlib, io, json, socket, stat, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import Webhooks as W

got, answers = [], []          # requests seen; (status, body) to give, else 200

class Receiver(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        got.append((self.path, dict(self.headers), body.decode()))
        status, reply = answers.pop(0) if answers else (200, {})
        self.send_response(status)
        if status == 302:
            self.send_header("Location", "/elsewhere")
        data = json.dumps(reply).encode()
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)
    do_GET = do_POST
    def log_message(self, *a):
        pass

server = ThreadingHTTPServer(("127.0.0.1", 0), Receiver)
threading.Thread(target=server.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{server.server_address[1]}"
TOKEN = "tok-SECRET-123456789"
tmp = Path(tempfile.mkdtemp())
path = tmp / "webhooks.json"
said = []

# conditions
def fires(event, condition, value, old=None):
    e = {"event": event, W.COUNTED[event]: value}
    if old is not None:
        e["old"] = old
    return W.matches(W.new_hook("x", event, URL, condition=condition), e)

assert [k for k in range(1, 10) if fires("kill", "every 3", k, k - 1)] == [3, 6, 9]
assert [d for d, o in ((400, 0), (1100, 400), (1500, 1100)) if fires("damage", "over 1000", d, o)] == [1100]
assert [d for d, o in ((900, 0), (2100, 900), (2200, 2100)) if fires("damage", "every 1000", d, o)] == [2100]
assert [p for p in range(1, 7) if fires("placement", "top 3", p)] == [1, 2, 3]
assert W.check(W.new_hook("x", "death", URL, condition="every 2"))
# squads left counts down: blank fires on each drop, "at most 3" once as it gets there (also when it skips 3)
drops = ((20, 21), (18, 20), (4, 18), (3, 4), (2, 3), (1, 2))
assert [v for v, o in drops if fires("squads_left", "", v, o)] == [20, 18, 4, 3, 2, 1]
assert [v for v, o in drops if fires("squads_left", "at most 3", v, o)] == [3]
assert [v for v, o in ((6, 7), (2, 6), (1, 2)) if fires("squads_left", "top 3", v, o)] == [2]
assert W.check(W.new_hook("x", "squads_left", URL, condition="at least 3"))
assert W.check(W.new_hook("x", "squads_left", URL, condition="every 2"))
assert not W.check(W.new_hook("x", "squads_left", URL, condition="at most 3"))
assert W.check(W.new_hook("x", "kill", URL, condition="soon"))
for bad in ("file:///etc/passwd", "ftp://host/x", "ws://host", "host:80", "http://me:pass@host/x"):
    assert W.check(W.new_hook("x", "kill", bad)), bad

# presets: added switched off, valid, the token only as its mark
data = W.load(path)
assert data["webhooks"] == []
data.update(gaze_url=URL, gaze_token=TOKEN)
for key in W.presets(URL):
    assert W.add_preset(data, key), key
    assert not W.add_preset(data, key)
assert not any(h["enabled"] or W.check(h) for h in data["webhooks"])
W.save(data, path)
assert stat.S_IMODE(path.stat().st_mode) == 0o600
assert TOKEN not in json.dumps(data["webhooks"])

sender = W.Sender(wait=0.05, say=said.append)
clock = [100.0]
disp = W.Dispatcher(path, sender, clock=lambda: clock[0], say=said.append)

def emit(*events, info=None):
    del got[:]
    disp.emit(list(events), info)
    sender.queue.join()
    return [(p, json.loads(b) if b else None) for p, _, b in got]

# off until switched on
assert not disp.active() and emit({"event": "kill", "kills": 1}) == []
for h in data["webhooks"]:
    h["enabled"] = True
W.save(data, path)
disp.stamp = None

sent = emit({"event": "kill", "kills": 3, "old": 2})
assert ("/filters/timed", {"filter": "Surprise !!", "duration": 5}) in sent
assert ("/filters/timed", {"filter": "Demon eyes", "duration": 10}) in sent
assert ("/textbox/Stats/text", {"text": "3 kills"}) in sent
assert all(h["Authorization"] == f"Bearer {TOKEN}" for _, h, _ in got)
# win and top 3 give the Crown: only the longer one goes; the words go before the box is shown
# (the top 3 Crown, 30 s, goes on any placement 1; the win's 60 s Crown and CHAMPION in every game but Ranked,
# also one whose mode isn't read)
win = [{"event": "placement", "placement": 1}, {"event": "win", "placement": 1}]
crowns = lambda sent: [b["duration"] for _, b in sent if b and b.get("filter") == "Crown"]
assert crowns(emit(*win)) == [60] and crowns(emit(*win, info={"mode": "Ranked"})) == [30]
sent = emit(*win, info={"mode": "Trios"})
assert crowns(sent) == [60] and any(b == {"text": "CHAMPION"} for _, b in sent), sent
assert [p for p, _ in sent].index("/textbox/Stats/text") < [b and b.get("filter") for _, b in sent].index("Stats")
assert ("/filters/timed", {"filter": "X eyes", "duration": 4}) in emit({"event": "death"})
assert TOKEN not in "\n".join(said)

# the token never leaves for another address; placeholders stay valid JSON / URL
other = W.new_hook("o", "kill", "http://localhost:1/x/{legend}", '{"who": "{legend}", "n": "{kills}"}',
                   headers={"Authorization": "Bearer " + W.TOKEN_MARK})
call = W.build(other, {"legend": 'Mad "M"', "kills": 2}, data)
assert TOKEN not in str(call["headers"]) and json.loads(call["body"]) == {"who": 'Mad "M"', "n": "2"}
assert call["url"].endswith("/x/Mad%20%22M%22")
assert W.build(W.new_hook("t", "kill", URL, "{kills} kills"), {"kills": 4}, data)["body"] == b"4 kills"

# cooldown
data["webhooks"] = [W.new_hook("one", "kill", URL + "/secret-path", "hi", headers={"X-Api-Token": TOKEN},
                               cooldown=10, enabled=True)]
W.save(data, path)
disp.stamp = None
del got[:]
disp.emit([{"event": "kill", "kills": 1}])
disp.emit([{"event": "kill", "kills": 2}])
sender.queue.join()
assert len(got) == 1
clock[0] += 11
disp.emit([{"event": "kill", "kills": 3}])
sender.queue.join()
assert len(got) == 2

def one(*replies):
    """One kill with these answers: how many requests it took."""
    clock[0] += 11
    answers[:] = replies
    del got[:], said[:]
    disp.emit([{"event": "kill", "kills": 1}])
    sender.queue.join()
    return len(got)

assert one((429, {})) == 2 and "sent (200)" in said[-1]            # one retry
assert one((429, {}), (429, {}), (429, {})) == 2                   # only one
assert one((500, {})) == 1
assert one((302, {})) == 1 and "302" in said[-1]                   # not followed
assert one((404, {"error": "unknown filter 'X eyes'", "valid": ["Crown", TOKEN]})) == 1
line = said[-1]
assert "unknown filter 'X eyes'" in line and "Crown" in line and TOKEN not in line and "secret-path" not in line
one((404, {"error": "unknown filter 'X eyes'", "valid": ["Crown", TOKEN]}))
assert said == []                                                  # the same refusal isn't repeated

# the Test line
hook = W.new_hook("t", "death", URL + "/filters/timed", '{"filter": "X eyes", "duration": 4}')
answers[:] = [(404, {"error": "unknown filter 'X eyes'", "valid": ["Crown"]})]
line = W.test_hook(hook, data)
assert "unknown filter 'X eyes'" in line and "Crown" in line, line
assert W.test_hook(hook, data) == "OK (200)"

# the app closed: said once, however often
free = socket.socket()
free.bind(("127.0.0.1", 0))
port = free.getsockname()[1]
free.close()
del said[:]
closed = W.build(W.new_hook("closed", "kill", f"http://127.0.0.1:{port}/x"), {}, data)
for _ in range(5):
    sender.put(closed)
sender.queue.join()
assert len(said) == 1 and "doesn't answer" in said[0], said

# a slow receiver never blocks the caller; the queue is bounded
quiet = socket.socket()
quiet.bind(("127.0.0.1", 0))
quiet.listen(64)
slow = W.build(W.new_hook("slow", "kill", f"http://127.0.0.1:{quiet.getsockname()[1]}/x"), {}, data)
small = W.Sender(size=4, timeout=0.2, say=said.append)
del said[:]
started = time.monotonic()
for _ in range(50):
    small.put(slow)
assert time.monotonic() - started < 0.1
assert small.queue.qsize() <= 4 and sum("too many waiting" in s for s in said) <= 2

# ...and what waited too long behind it isn't sent any more
late = W.Sender(timeout=0.3, stale=0.1, say=said.append)
del said[:], got[:]
late.put(slow)
late.put(W.build(W.new_hook("late", "kill", URL + "/x"), {}, data))
late.queue.join()
assert got == [] and "'late' not sent" in said[-1], said

# the command line never prints the token or a URL's path
W.CONFIG_FILE = path
out = io.StringIO()
with contextlib.redirect_stdout(out):
    W.main(["list"])
assert TOKEN not in out.getvalue() and "secret-path" not in out.getvalue()

# a secret in the URL (Discord, n8n) isn't logged when the receiver repeats it
hook = W.new_hook("n8n", "kill", URL + "/hook/0123456789abcdef-SECRET?key=qwerty", "hi")
for reply in ("POST hook/0123456789abcdef-SECRET is not registered", "no hook 0123456789abcdef-SECRET", "bad key qwerty"):
    answers[:] = [(404, {"error": reply})]
    line = W.test_hook(hook, data)
    assert "404" in line and "SECRET" not in line and "qwerty" not in line, line

# a broken file sends nothing, doesn't raise, and isn't written over
path.write_text("{ not json")
assert not disp.active()
try:
    W.save(data, path)
    raise SystemExit("saved over a file that doesn't read")
except ValueError:
    assert path.read_text() == "{ not json"
server.shutdown()
print("ok")
