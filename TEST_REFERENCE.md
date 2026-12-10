# Test reference

Runner: `tests/run_all.py` (the one runner). `python3 tests/run_all.py` prints "X Tests Pass X Fail" and failed names; `python3 tests/run_all.py <part>` shows one test's full output; log in tests/last_run.log. Each test is `tests/NN_name.test.py`, a script: exit 0 = pass. No shared helpers.

| Test | What it checks |
|---|---|
| 01_modules_compile.test.py | Every root .py file parses (Python `ast`) |
| 02_screens_json.test.py | Screen_References/screens.json: every anchor has its png |
| 03_map_pois.test.py | Every POI in Maps/*/pois.json lies inside its map |
| 04_seasons.test.py | Seasons.py: each `SEASON_STARTS` entry maps back to its season |
| 05_after_match_lines.test.py | `restart_capture.sh --after-match` DONE pattern matches the line `Sheet_Write.write_pending` prints for a Mixtape match (needs cv2: re-runs itself with .venv python) |
| 06_capture_unit.test.py | `restart_capture.sh --print-unit`: login unit runs Stat_Capture.py here, Restart=on-failure, WantedBy=default.target, name = Control_Panel `SERVICE` |
