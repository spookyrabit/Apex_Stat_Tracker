"""Stat_Capture's replay-buffer clip after a win / top finish: `should_save_replay` (REPLAY_TOP), ObsSource.save_replay
(asks OBS only while its Replay Buffer runs) and Tracker.watch_replay (reads the banner once, asks once, finds OBS's file,
and writes it all into match.json's "replay"), and the multi-kill clips (Tracker.kills_seen: match.json's "clips").
OBS is a stand-in client; the banner read is test 13's."""
import json, sys, tempfile
from datetime import datetime, timedelta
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
    t.win_due, t.streak_due, t.kill_times, t.kill_match = None, None, [], None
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
    t.replay_wait = (*t.replay_wait[:3], 0.0, t.replay_wait[4])
    t.look_for_clip()
    assert t.replay_wait, "the clip isn't there yet: keep looking"
    client.last = "/clips/win.mkv"
    t.replay_wait = (*t.replay_wait[:3], 0.0, t.replay_wait[4])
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
    t.replay_wait = (*t.replay_wait[:2], 0.0, 0.0, t.replay_wait[4])   # (past its deadline)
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

    # Multi-kills: STREAK_KILLS kills within STREAK_SECONDS ask once, STREAK_AFTER s after the last kill (a kill
    # meanwhile moves it on); fewer, or spread out, don't
    def kills_at(t, *seconds):
        for s in seconds:
            t.kills_seen(1, when + timedelta(seconds=s))

    def tick(t, seconds):
        t.clip_due(when + timedelta(seconds=seconds))

    def found(t, client, path):
        client.last = path
        t.replay_wait = (*t.replay_wait[:3], 0.0, t.replay_wait[4])
        t.look_for_clip()

    assert S.STREAK_KILLS == 3 and S.STREAK_SECONDS == 20 and not S.STREAK_CLIPS
    client = FakeOBS(last="/clips/old.mkv")
    t = tracker_on(tmp, obs_source(client), 1)
    kills_at(t, 0, 8)
    tick(t, 60)
    assert client.saves == 0 and not t.match.clips                 # two kills: no clip
    kills_at(t, 15)
    tick(t, 15 + S.STREAK_AFTER - 1)
    assert client.saves == 0                                       # 3 in 20 s, but not asked straight away
    kills_at(t, 18)                                                # a 4th: asked STREAK_AFTER s after it
    tick(t, 15 + S.STREAK_AFTER)
    assert client.saves == 0
    tick(t, 18 + S.STREAK_AFTER)
    assert client.saves == 1 and saved(t) is None, saved(t)
    stamp = (when + timedelta(seconds=18)).isoformat(timespec="seconds")
    assert json.loads((t.match.folder / "match.json").read_text())["clips"] == [{"kills": 4, "time": stamp}]
    tick(t, 30)
    assert client.saves == 1                                       # asked once
    found(t, client, "/clips/fight.mkv")
    assert t.match.clips == [{"kills": 4, "time": stamp, "clip": "/clips/fight.mkv"}], t.match.clips
    kills_at(t, 40, 45)                                            # the next one needs 3 new kills
    tick(t, 60)
    assert client.saves == 1
    kills_at(t, 70, 80, 95)                                        # 3 kills, but over 25 s: none
    tick(t, 120)
    assert client.saves == 1
    # a win soon after still gets its own clip in "replay", asked once the multi-kill's file is in
    kills_at(t, 130, 131, 132)
    tick(t, 132 + S.STREAK_AFTER)
    assert client.saves == 2 and t.replay_wait
    t.watch_replay(None, when)
    assert client.saves == 2 and t.win_due == (1, when)            # (the multi-kill's file still to come)
    found(t, client, "/clips/fight2.mkv")
    t.clip_due(when)
    assert client.saves == 3 and saved(t) == {"placement": 1}, saved(t)
    found(t, client, "/clips/win.mkv")
    assert saved(t) == {"placement": 1, "clip": "/clips/win.mkv"}
    kept = json.loads((t.match.folder / "match.json").read_text())["clips"]
    assert [c["clip"] for c in kept] == ["/clips/fight.mkv", "/clips/fight2.mkv"], kept
    # a restart keeps both; the window's old match.json files (a single "replay", no "clips") read as before
    t.match.log(when, "post_game", "enter")
    resumed = S.Match.resume_latest(when)
    assert resumed.clips == kept and resumed.replay == saved(t)
    log = json.loads((t.match.folder / "match.json").read_text())
    del log["clips"]
    (t.match.folder / "match.json").write_text(json.dumps(log))
    resumed = S.Match.resume_latest(when)
    assert resumed.clips == [] and resumed.replay == {"placement": 1, "clip": "/clips/win.mkv"}
    resumed.write()
    assert "clips" not in json.loads((t.match.folder / "match.json").read_text())   # (written back unchanged)
    # Replay Buffer off: the multi-kill's note says why
    client = FakeOBS(running=False)
    t = tracker_on(tmp, obs_source(client), 1)
    kills_at(t, 0)
    t.kills_seen(2, when + timedelta(seconds=1))                   # (two kills seen at once count as two)
    tick(t, 1 + S.STREAK_AFTER)
    assert client.saves == 0 and "isn't running" in t.match.clips[0]["note"] and t.match.clips[0]["kills"] == 3
print("ok")
