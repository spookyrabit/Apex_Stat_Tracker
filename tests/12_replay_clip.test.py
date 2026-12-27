"""Stat_Capture's replay-buffer clip after a win / top finish: `should_save_replay` (REPLAY_TOP), ObsSource.save_replay
(asks OBS only while its Replay Buffer runs) and Tracker.watch_replay (reads the banner once, asks once, finds OBS's file,
and writes it all into match.json's "replay"). OBS is a stand-in client; the banner read is test 13's."""
import json, sys, tempfile
from datetime import datetime
from pathlib import Path

import _helpers
sys.path.insert(0, str(_helpers.ROOT))
_helpers.need_cv2(__file__)
import Stat_Capture as S
from obsws_python.error import OBSSDKRequestError

# The decision: a win and every place up to REPLAY_TOP, nothing else
for placement in range(1, 31):
    assert S.should_save_replay(placement) == (placement <= S.REPLAY_TOP), placement
assert not S.should_save_replay(None) and not S.should_save_replay(0)
assert S.should_save_replay(1, top=1) and not S.should_save_replay(2, top=1) and not S.should_save_replay(1, top=0)

class Obj:
    def __init__(self, **kw):
        self.__dict__.update(kw)

class FakeOBS:
    """What obsws_python's ReqClient answers: the Replay Buffer's status, saving, and the last clip's path."""
    def __init__(self, running=True, last=None):
        self.running, self.last, self.saves = running, last, 0
    def get_replay_buffer_status(self):
        return Obj(output_active=self.running)
    def save_replay_buffer(self):
        self.saves += 1
    def get_last_replay_buffer_replay(self):
        if self.last is None:
            raise OBSSDKRequestError("GetLastReplayBufferReplay", 604, "no replay")
        return Obj(saved_replay_path=self.last)

def obs_source(client):
    source = S.ObsSource.__new__(S.ObsSource)         # (no OBS to connect to)
    source.client, source.replay_before = client, None
    return source

# ObsSource: not running -> a reason and no save; running -> one save, the clip before it remembered
client = FakeOBS(running=False)
assert "isn't running" in obs_source(client).save_replay() and client.saves == 0
client = FakeOBS(last="/clips/old.mkv")
source = obs_source(client)
assert source.save_replay() is None and client.saves == 1 and source.replay_before == "/clips/old.mkv"
assert obs_source(FakeOBS()).last_replay() is None        # nothing saved since OBS started

matches = []
def tracker_on(captures, source, placement):
    S.CAPTURES_FOLDER = Path(captures)
    S.Extract_Stats.banner_placement = lambda image: placement      # (read on real screens by test 13)
    t = S.Tracker.__new__(S.Tracker)
    matches.append(1)                                               # (a match folder of its own each time)
    t.source, t.replay_wait, t.match = source, None, S.Match(datetime(2026, 12, 11, 20, len(matches), 0))
    return t

def saved(t):
    return json.loads((t.match.folder / "match.json").read_text()).get("replay")

when = datetime(2026, 12, 11, 20, 30, 0)
with tempfile.TemporaryDirectory() as tmp:
    # A win: asked once; the file shows up on a later look -> its path is in match.json
    client = FakeOBS(last="/clips/old.mkv")
    t = tracker_on(tmp, obs_source(client), 1)
    t.watch_replay(None, when)
    t.watch_replay(None, when)                                    # (the next SUMMARY check: no second ask)
    assert client.saves == 1 and saved(t) == {"placement": 1}, (client.saves, saved(t))
    t.replay_wait = (*t.replay_wait[:3], 0.0)
    t.look_for_clip()
    assert t.replay_wait, "the clip isn't there yet: keep looking"
    client.last = "/clips/win.mkv"
    t.replay_wait = (*t.replay_wait[:3], 0.0)
    t.look_for_clip()
    assert t.replay_wait is None and saved(t) == {"placement": 1, "clip": "/clips/win.mkv"}, saved(t)
    # (a restart reopens the match from match.json: the clip isn't asked for again)
    t.match.log(when, "post_game", "enter")
    t.match = S.Match.resume_latest(when)
    assert t.match.replay == {"placement": 1, "clip": "/clips/win.mkv"}, t.match.replay
    t.watch_replay(None, when)
    assert client.saves == 1

    # OBS never writes the file: given up on after REPLAY_WAIT, with the reason
    client = FakeOBS(last="/clips/old.mkv")
    t = tracker_on(tmp, obs_source(client), 2)
    t.watch_replay(None, when)
    t.replay_wait = (*t.replay_wait[:2], 0.0, 0.0)                # (past its deadline)
    t.look_for_clip()
    assert t.replay_wait is None and "no clip" in saved(t)["note"], saved(t)

    # Replay Buffer off: no ask, one note
    client = FakeOBS(running=False)
    t = tracker_on(tmp, obs_source(client), 1)
    t.watch_replay(None, when)
    assert client.saves == 0 and t.replay_wait is None and "isn't running" in saved(t)["note"], saved(t)

    # Not a top finish / nothing read: OBS isn't asked, and the placement read is the only thing tried
    for placement in (S.REPLAY_TOP + 1, 20):
        client = FakeOBS()
        t = tracker_on(tmp, obs_source(client), placement)
        t.watch_replay(None, when)
        assert client.saves == 0 and t.match.replay is None and t.match.replay_reads == S.REPLAY_READS
    client = FakeOBS()
    t = tracker_on(tmp, obs_source(client), None)
    for _ in range(S.REPLAY_READS + 3):
        t.watch_replay(None, when)
    assert client.saves == 0 and t.match.replay_reads == S.REPLAY_READS        # (gives up after REPLAY_READS looks)

    # --video: no OBS, said in match.json
    t = tracker_on(tmp, S.VideoSource.__new__(S.VideoSource), 1)
    t.watch_replay(None, when)
    assert "no OBS" in saved(t)["note"], saved(t)

    # Webhooks on: told the place once (also with clips off), and their failing doesn't stop the clip
    told = []
    stub = Obj(active=lambda: True, placement=lambda m, place, at: told.append(place), broken=set())
    top, S.REPLAY_TOP = S.REPLAY_TOP, 0
    t = tracker_on(tmp, obs_source(FakeOBS()), 5)
    t.events = stub
    t.watch_replay(None, when)
    t.watch_replay(None, when)
    assert told == [5] and t.source.client.saves == 0, told
    S.REPLAY_TOP = top
    client = FakeOBS()
    t = tracker_on(tmp, obs_source(client), 1)
    t.events = Obj(active=lambda: True, placement=lambda *a: 1 / 0, broken=set())
    t.watch_replay(None, when)
    assert client.saves == 1 and t.events.broken == {"placement"}
print("ok")
