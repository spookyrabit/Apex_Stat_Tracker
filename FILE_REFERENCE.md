# File reference

Apex Stat Tracker: Python scripts that record Apex Legends stats from an OBS capture card and write them into LibreOffice .ods workbooks. Run with `.venv/bin/python`. Window: `Control_Panel.py`. Background capture: `Stat_Capture.py` (a systemd user service, started at login or by `restart_capture.sh`). Ports: none listened on; Stat_Capture connects to OBS WebSocket `localhost:4455` (`Stat_Capture.py`).
Tests: `python3 tests/run_all.py`. Tests → TEST_REFERENCE.md

## Find by feature
- Screen capture (OBS, saves stat screenshots, Replay Buffer clip on a win or a multi-kill) → Stat_Capture.py, Screen_Detection.py, restart_capture.sh
- Screen references / detection templates → Build_References.py, Screen_References/
- Reading stats → Extract_Stats.py, Legend_Icons.py, Check_Reads.py
- Workbook (.ods) writing → Sheet_Write.py, Calc_Macro.py, Seasons.py, Past_Seasons.py
- Map position, paths, POI, death zone → Map_Locate.py, Map_Icons.py, Maps/
- Match picture / OBS live map → Match_Map.py, Map_View.py
- Heatmap, rings, movement → Heatmap.py, Ring_Predict.py, Movement.py
- Window → Control_Panel.py, Panel_Common.py, one *_Tab.py per tab (Latest_Tab, Overview_Tab, Squad_Tab, Charts_Tab, Matches_Tab, Maps_Tab, Capture_Tab, Webhooks_Tab), Screen_Notes.py
- Webhooks on kills, deaths, squads left, placement, game mode... (Gaze Director presets) → Webhooks.py, Live_Events.py, Webhooks_Tab.py, Screen_References/live__*.png; settings in webhooks.json (git-ignored, holds the token)
- Setup and usage → Readme.md, requirements.txt

## Root (Python, run with .venv/bin/python)
| File | What it does |
|---|---|
| Stat_Capture.py | Background capture from OBS (or `--video`): saves stat screenshots and minimap crops to Captures/<match>/; a win / top-3 finish asks OBS to save its Replay Buffer (`should_save_replay`, `Tracker.watch_replay`), a multi-kill too when `STREAK_CLIPS` is on (`Tracker.kills_seen`) |
| Screen_Detection.py | Which Apex screen is showing (`ScreenClassifier`, reads Screen_References/screens.json) |
| Build_References.py | Cuts reference crops from full screenshots for Screen_Detection |
| Extract_Stats.py | Reads stats from each match's screenshots into stats.json and Sheet Rows.csv; `banner_placement` (quick placement read for the live capture); your gamertag and friends from player.json (git-ignored, `load_player`, `is_me`) |
| Check_Reads.py | Regression check: re-reads every summary.jpg and lists reads that changed |
| Legend_Icons.py | Legend per player from squad-panel portraits (fallback) |
| Screen_Notes.py | Draws the readers' measurements on a match's screenshots (Latest Match tab) |
| Map_Locate.py | Matches minimaps to the map: path, POI, death zone, rings |
| Map_Icons.py | Finds map icons (care packages, harvesters...) and removes them from map pictures |
| Map_View.py | Maps-tab layers at any zoom; SVG export |
| Match_Map.py | Per-match map picture and LiveMap (writes Latest Match Map*.png for OBS) |
| Heatmap.py | All-games heatmap and ring layers per map (Maps/<Map>/layer_*.png) |
| Ring_Predict.py | Predicts endgame ring location from rings seen and past games |
| Movement.py | Movement stats (glide, distance, squad spread) from trails.json |
| Sheet_Write.py | Writes finished matches into the season .ods workbook via headless LibreOffice; `open_in_calc` (lock file, stale ones removed); `run_job` one job at a time across processes (`job_lock`, Captures/.calc_job.lock), a stuck LibreOffice killed; failed writes retried on a back-off (`note_failure`, `RETRY_AFTER`) |
| Calc_Macro.py | Python macro run inside LibreOffice; does the workbook edits (`run_job`) |
| Seasons.py | Season of a match and its workbook (`SEASON_STARTS`); `start_warning` (old newest season, `SEASON_WARN_DAYS`) |
| Past_Seasons.py | Google Sheets exports (Past_Seasons/*.xlsx) → Past_Seasons/past_games.csv |
| Control_Panel.py | The Tk window (`App`: filters bar, the tabs, re-reading the workbooks; `dark_theme`); each tab is in its own file below |
| Panel_Common.py | What the tabs share: settings (paths, `SERVICE`, `MAP_LAYERS`, colours), reading the workbooks (`load_stats`), numbers and formats, `GROUPS`, widgets (`Table`, `MapView`, `FittedImage`) |
| Latest_Tab.py | Latest Match tab (`LatestTab`): live map, squad, stats, the capture banner and season warning |
| Overview_Tab.py | Overview tab (`OverviewTab`) |
| Squad_Tab.py | Squad tab (`SquadTab`, built on `OverviewTab`) |
| Charts_Tab.py | Charts tab (`ChartsTab`, `ChartHover`) |
| Matches_Tab.py | Matches tab (`MatchesTab`, `LegendDialog`: Set legends) |
| Maps_Tab.py | Maps tab (`MapsTab`) |
| Capture_Tab.py | Capture tab (`CaptureTab`) and the capture-status banner (`CaptureWatch`, `capture_problem`, `waiting_for_obs`) |
| Live_Events.py | Live events from the full frame once a second (kill/assist/damage counters, squads left, knocked, dead) plus match start / end / placement; state per match in live_events.json, legend / mode read in live_info.json |
| Webhooks.py | webhooks.json, conditions, game-mode rules (`MODE_CHOICES`, `fits_mode`), placeholders, the sender thread (bounded queue, one retry), Gaze Director presets; CLI `python Webhooks.py --help` |
| Webhooks_Tab.py | The window's Webhooks tab |
| restart_capture.sh | (Re)starts the capture as the apex-stat-capture systemd user service; `--install` writes + enables its login unit (`--print-unit` shows it) |

## Data folders
| Folder | What it holds |
|---|---|
| Screen_References/ | Reference crops (png), screens.json; legend_icons/, map_icons/, rank_numerals/ |
| Maps/<Map>/ | pois.json, reference_base.png (fixed); layer_* generated |
| Captures/, Past_Seasons/ | Local generated data, git-ignored |
