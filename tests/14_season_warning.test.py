import sys
from datetime import timedelta
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import Seasons

# The newest season's start, from the code (a new season added later keeps this test valid)
newest = max(Seasons.SEASON_STARTS)
start = Seasons.SEASON_STARTS[newest]
days = Seasons.SEASON_WARN_DAYS
text = f"Season {newest} started {days} days ago - add the next season's start in Seasons.py"

# Fake `now`: no warning just before the threshold, the warning from it on
assert Seasons.start_warning(start + timedelta(days=days - 1, hours=23, minutes=59)) is None
assert Seasons.start_warning(start + timedelta(days=days)) == text
assert Seasons.start_warning(start + timedelta(days=days + 30)) == text.replace(f"{days} days", f"{days + 30} days")

# The capture and the Control Panel both show it
for name in ("Stat_Capture.py", "Control_Panel.py"):
    assert "Seasons.start_warning(" in (Seasons.HERE / name).read_text(), name
