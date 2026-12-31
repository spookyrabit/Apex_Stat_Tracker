"""Live_Events' rules on made-up counter readings (no pictures): a misread never fires, a number held long enough is
taken quietly, each kill fires once, nothing is counted while dead / spectating, one-poll deaths are caught, the next
match starts from zero, a Mixtape game's place fires nothing, and squads left fires on each drop."""
import sys, tempfile, types
from datetime import datetime, timedelta
from pathlib import Path

import _helpers
sys.path.insert(0, str(_helpers.ROOT))
_helpers.need_cv2(__file__)
import Live_Events as L

class Reader:
    """What the screen says."""
    def __init__(self):
        self.shown, self.is_dead, self.is_knocked, self.anew = {}, False, False, []
        self.squads, self.squads_read = None, 0
    def counters(self, frame, anew=()):
        self.anew.append(set(anew))
        return dict(self.shown)
    def squads_left(self, frame, anew=False):
        self.squads_read += 1
        return self.squads
    def dead(self, frame):
        return self.is_dead
    def knocked(self, frame):
        return self.is_knocked

fired = []
dispatcher = types.SimpleNamespace(active=lambda: True, uses=lambda *names: False, mode_rules=lambda: False,
                                   wants=lambda *names: False, emit=lambda events, info: fired.extend(events))
tmp = Path(tempfile.mkdtemp())
clock = [datetime(2026, 1, 1, 12, 0, 0)]
POLL = timedelta(seconds=1 / 3)

def new_match(name):
    (tmp / name).mkdir()
    return types.SimpleNamespace(folder=tmp / name, finished=False, events=[], jumped_at=clock[0])

def play(match, seconds, screen="in_game", **shown):
    """Look at the same screen that long; the events it fired, as names."""
    del fired[:]
    if shown:
        reader.shown = shown
    for _ in range(round(seconds * 3)):
        events.look(lambda: None, clock[0], screen, match)
        clock[0] += POLL
    return [e["event"] for e in fired]

reader = Reader()
events = L.LiveEvents(dispatcher, reader)
match = new_match("a")
far = L.MAX_STEP["kills"] + 1

assert play(match, 2, kills=0) == ["match_start"]
assert play(match, 3, kills=2) == ["kill", "kill"]
assert [e["kills"] for e in fired] == [1, 2]
assert play(match, 5) == []                                        # the same number again: nothing
# 2 -> 12 -> 2: nothing, and the next real kill fires once
assert play(match, 2, kills=2 + far) == []
assert play(match, 2, kills=2) == [] and play(match, 2, kills=3) == ["kill"]
# one frame only of a small step (the number changing): nothing; the second look is a read of its own
del reader.anew[:]
reader.shown = {"kills": 4}
del fired[:]
events.last_sample = None
events.look(lambda: None, clock[0], "in_game", match)
assert not fired and events.confirm
clock[0] += POLL
assert play(match, 2, kills=3) == [] and {"kills"} in reader.anew
# a big step that stays is taken quietly, and counting goes on from there
assert play(match, L.RESYNC_READS + 3, kills=3 + far) == []
assert play(match, 2, kills=4 + far) == ["kill"]

# dead: a teammate's numbers never count, nor right after the respawn; the kill made meanwhile counts then
assert play(match, 1 / 3, "spectate", kills=6 + far) == ["death"]  # (one poll is enough)
assert play(match, 10, "spectate") == []
assert play(match, L.ALIVE_AGAIN_SECONDS - 1, kills=5 + far) == []
assert play(match, 4) == ["kill"]
# knocked: once, however long; again after being picked up
reader.is_knocked = True
assert play(match, 8) == ["knocked"]
reader.is_knocked = False
assert play(match, L.UP_AGAIN_SECONDS + 2) == []
reader.is_knocked = True
assert play(match, 2) == ["knocked"]
reader.is_knocked = False

# a capture restart carries on where it was
events = L.LiveEvents(dispatcher, reader)
assert play(match, 3) == []
# after the stats screen: nothing more; the next match starts from zero
match.finished = True
assert play(match, 3, kills=9 + far) == []
match = new_match("b")
assert play(match, 2, kills=1) == ["match_start", "kill"]
# webhooks switched on half way through a match: what's on screen is taken as already said
events = L.LiveEvents(dispatcher, reader)
match = new_match("c")
clock[0] += timedelta(minutes=5)
assert play(match, 3, kills=2) == [] and play(match, 2, kills=3) == ["kill"]
# the stats screen: once each; nothing for a Mixtape game (no battle royale HUD: never "in game")
def stats_screen(match, place):
    del fired[:]
    for _ in range(3):
        events.match_over(match, clock[0])
        events.placement(match, place, clock[0])
    return [e["event"] for e in fired]

assert stats_screen(match, 1) == ["match_end", "placement", "win"]
assert stats_screen(new_match("d"), 3) == ["match_end", "placement"]
mixtape = new_match("e")
mixtape.jumped_at = None
assert stats_screen(mixtape, 2) == []

# the legend select read is asked once a match: at its start, and after a restart that lost it (not when it was kept)
asked = []
reading = types.SimpleNamespace(active=lambda: True, uses=lambda *names: False, mode_rules=lambda: True,
                                wants=lambda *names: False, emit=lambda events, info: None)

class Reading(L.LiveEvents):
    def read_info(self, match):
        asked.append(match.folder.name)
        self.asked = True

events, reader.shown, reader.is_knocked = Reading(reading, reader), {}, False
match = new_match("read")
play(match, 3)
assert asked == ["read"], asked
events = Reading(reading, reader)                                  # restarted before the read was done
play(match, 3)
assert asked == ["read", "read"], asked
(match.folder / L.INFO_FILE).write_text('{"mode": "Ranked"}')
events = Reading(reading, reader)                                  # restarted after it: taken from the folder
play(match, 3)
assert asked == ["read", "read"] and events.info == {"mode": "Ranked"}, (asked, events.info)
play(new_match("next"), 3)                                         # nothing carried into the next match
assert asked[-1] == "next" and events.info == {}, (asked, events.info)

# squads left: not read while no webhook wants it; then the first number is taken quietly, each drop fires once (a big
# drop is a misread until it holds), a misread up never fires, nothing while dead, and none in a Mixtape game
assert reader.squads_read == 0
squads = types.SimpleNamespace(active=lambda: True, uses=lambda *names: False, mode_rules=lambda: False,
                               wants=lambda *names: "squads_left" in names,
                               emit=lambda events, info: fired.extend(events))
events, reader.shown = L.LiveEvents(squads, reader), {}
match = new_match("squads")

def squads_left(match, seconds, number, screen="in_game"):
    reader.squads = number
    play(match, seconds, screen)
    return [(e["event"], e["squads_left"]) for e in fired if e["event"] == "squads_left"]

assert squads_left(match, 2, 20) == [] and events.state["squads_left"] == 20
assert squads_left(match, 2, 18) == [("squads_left", 18)]
assert [e["old"] for e in fired] == [20]
assert squads_left(match, 3, 18) == []
assert squads_left(match, 2, 18 - L.MAX_STEP["squads_left"] - 1) == []            # 18 -> 12: a misread
assert squads_left(match, 2, 18) == [] and squads_left(match, 2, 21) == []        # back, then up: nothing
assert squads_left(match, 2, 17) == [("squads_left", 17)]
assert squads_left(match, L.RESYNC_READS + 2, 9) == [] and events.state["squads_left"] == 9   # held: taken quietly
assert squads_left(match, 2, 8) == [("squads_left", 8)]
# kill events carry {squads_left} too
reader.shown = {"kills": 0}
play(match, 2)
reader.shown = {"kills": 1}
assert play(match, 2) == ["kill"] and fired[0]["squads_left"] == 8, fired
reader.is_dead = True
assert squads_left(match, 3, 6) == [] and events.state["squads_left"] == 8
reader.is_dead = False
assert squads_left(match, L.ALIVE_AGAIN_SECONDS + 2, 8) == [] and not events.state["dead"]
events = L.LiveEvents(squads, reader)                                             # a restart: carries on from 8
assert squads_left(match, 3, 8) == [] and squads_left(match, 2, 7) == [("squads_left", 7)]
mixtape = new_match("squads-mixtape")
(mixtape.folder / L.INFO_FILE).write_text('{"mode": "Gun Run"}')
read_before = reader.squads_read
assert squads_left(mixtape, 3, 5) == [] and reader.squads_read == read_before
print("ok")
