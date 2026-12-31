"""Extract_Stats.load_player (your gamertag and friends from the git-ignored player.json): no file = PLAYER_DEFAULTS
(the values that were in the code); a file holding those same values reads the same and is_me says the same; a file's
gamertag and friends are used; a broken file, a gamertag with no letter or digit (every name would be yours) or friends
of the wrong shape fall back to the defaults; PLAYER_NAME / FRIENDS are what load_player gives. Only temp files: a real
player.json is never read or written here."""
import json, shutil, sys, tempfile
from pathlib import Path

import _helpers
sys.path.insert(0, str(_helpers.ROOT))
_helpers.need_cv2(__file__)
import Extract_Stats as E

assert E.PLAYER_DEFAULTS == {"gamertag": "Spookyrabit", "friends": {}}, E.PLAYER_DEFAULTS
loaded = E.load_player()
assert (E.PLAYER_NAME, E.FRIENDS) == (loaded["gamertag"], loaded["friends"])

tmp = Path(tempfile.mkdtemp())
def player(text):
    path = tmp / "player.json"
    path.write_text(text)
    return E.load_player(path)

defaults = E.load_player(tmp / "none.json")
assert defaults == E.PLAYER_DEFAULTS, defaults
assert player(json.dumps(E.PLAYER_DEFAULTS)) == defaults

# is_me with the defaults and with a file of the same values: the same for your name cut off, with a club tag, and others
NAMES = ["Spookyrabit", "Spookyrabi", "[LIVE] Spookyrabit", "spookyrabit", "", None, "Lobster", "rabbit"]
def mine(player_name):
    E.PLAYER_NAME = player_name
    return [E.is_me(n) for n in NAMES]
was = E.PLAYER_NAME
assert mine(defaults["gamertag"]) == [True, True, True, True, False, False, False, False]
assert mine(player(json.dumps(E.PLAYER_DEFAULTS))["gamertag"]) == mine(defaults["gamertag"])

# a file's own values are used (the Readme's example)
got = player('{"gamertag": " YourTag ", "friends": {"tag": "Lobster"}}')
assert got == {"gamertag": "YourTag", "friends": {"tag": "Lobster"}}, got
assert player('{"friends": ["tag"]}') == {"gamertag": "Spookyrabit", "friends": ["tag"]}

# what can't be used falls back to the defaults
for text in ("{broken", "[]", '{"gamertag": ""}', '{"gamertag": "[ ]"}', '{"gamertag": 5}', '{"friends": "tag"}',
             '{"friends": {"tag": 1}}'):
    assert player(text) == defaults, (text, player(text))
E.PLAYER_NAME = was
shutil.rmtree(tmp, ignore_errors=True)
print("ok")
