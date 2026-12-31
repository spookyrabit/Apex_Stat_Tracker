# Test reference

Runner: `tests/run_all.py` (the one runner). `python3 tests/run_all.py` prints "X Tests Pass X Fail" and failed names; `python3 tests/run_all.py <part>` shows one test's full output; log in tests/last_run.log. Each test is `tests/NN_name.test.py`, a script: exit 0 = pass. Shared helper `tests/_helpers.py` (`need_cv2`: re-runs a test under the .venv python when this python has no cv2; `captures_folder` / `kept_matches`: the real kept data in Captures/, the main folder's when run from a worktree).

| Test | What it checks |
|---|---|
| 01_modules_compile.test.py | Every root .py file parses (Python `ast`) |
| 02_screens_json.test.py | Screen_References/screens.json: every anchor has its png |
| 03_map_pois.test.py | Every POI in Maps/*/pois.json lies inside its map |
| 04_seasons.test.py | Seasons.py: each `SEASON_STARTS` entry maps back to its season |
| 05_after_match_lines.test.py | `restart_capture.sh --after-match` DONE pattern matches the line `Sheet_Write.write_pending` prints for a Mixtape match (needs cv2: re-runs itself with .venv python) |
| 06_capture_unit.test.py | `restart_capture.sh --print-unit`: login unit runs Stat_Capture.py here, Restart=on-failure, WantedBy=default.target, name = Control_Panel `SERVICE` |
| 07_untracked_cleanup.test.py | `Extract_Stats.clean_up` / `work_due` clean a finished Mixtape (untracked, no `location`) match; fresh or unfinished ones stay |
| 08_capture_banner.test.py | `Control_Panel` capture banner: `waiting_for_obs` log parsing (markers = what Stat_Capture.py prints), `capture_problem` per service state, `log_tail`, `CaptureWatch.look` |
| 09_stale_lock.test.py | `Sheet_Write.open_in_calc` / `stale_lock`: a Calc lock with no soffice running and older than `STALE_LOCK_AGE` is removed and doesn't block (`check_closed`, `pending_ready`); a fresh lock or a running soffice still does |
| 10_build_rows_real.test.py | `Extract_Stats.build_rows` on the newest 30 real `Captures/*/stats.json`: row length = `SHEET_HEADER`, every `Sheet_Write.GAME_CELLS` index inside it (and = its column letter's number), squad rows have every `SQUAD_HEADER` column, `SQUAD_KINDS` names only real columns, `match_job` builds a job; skips with no Captures |
| 11_parse_summary_real.test.py | `Extract_Stats.parse_summary` on the newest 10 real `summary.jpg`: placement and card count equal stats.json's (`Check_Reads.differences`); RapidOCR, ~25 s, run under a 2G cap; skips with no Captures |
| 12_replay_clip.test.py | `Stat_Capture.should_save_replay` (win + places up to `REPLAY_TOP`), `ObsSource.save_replay` (stand-in OBS client: asks only while the buffer runs), `Tracker.watch_replay` / `look_for_clip` (asks once, finds the file, match.json `replay`, resume, give-up notes, `--video`) |
| 13_banner_placement_real.test.py | `Extract_Stats.banner_placement` on the newest 5 real top-3 and 5 other `Captures/*/summary.jpg`: equals stats.json's placement; RapidOCR, ~10 s, run under a 2G cap; skips with no Captures |
| 14_season_warning.test.py | `Seasons.start_warning` with a fake `now`: none before `SEASON_WARN_DAYS`, the warning from it on; Stat_Capture and Control_Panel call it |
| 15_webhooks.test.py | `Webhooks.py` against a local receiver (port 0): conditions, placeholders, token only to Gaze Director and never logged, one retry, closed app said once, no redirects, cooldown, bounded queue, late calls dropped, URL secrets not logged, a broken file not overwritten, presets off, Test line |
| 16_live_events_real.test.py | `Live_Events` replaying the 3 kept full games (`Captures/full_games.json`): kills / assists fired = stats screen, knocks / deaths = as seen, nothing twice with repeated frames and restarts; RapidOCR, ~1 min, 2G cap; skips when not kept |
| 18_webhook_game_mode.test.py | `Webhooks` game-mode rules: a rule fires only in its modes (Ranked never while unknown; Not Ranked also unknown, never Mixtape); none on match_start; an old webhooks.json unchanged; "Win · Ranked" text; win presets split (not Ranked / Ranked only) |
| 19_webhook_game_mode_real.test.py | `Live_Events.read_info` on kept matches (Ranked, Trios, Wildcard, Gun Run; legend select pictures): the mode read = stats mode; rules fire in their mode only, unknown fires no Ranked one, Mixtape nothing; the read kept for a restart; RapidOCR, 3G cap; skips when not kept |
| 17_live_events_counting.test.py | `Live_Events.LiveEvents` on made-up counter readings: misreads and too big steps never fire (`MAX_STEP`, `RESYNC_READS`), each kill once, nothing while dead, one-poll deaths, knocks, restart, next match from zero, a Mixtape game's place fires nothing, the mode read once a match and again after a restart that lost it |
| 20_calc_job_lock.test.py | `Sheet_Write.run_job` / `job_lock`: two processes writing at once (LibreOffice stood in by a script) take turns, the second says it waits, each gets its own result; a lock held past `LOCK_WAIT` raises TimeoutError without writing a job; a failed job frees the lock |
| 21_sheet_write_backoff.test.py | `Sheet_Write.note_failure` / `pending_ready` after failed writes: waits `RETRY_AFTER` (1, 5, 15, 60 min), the same error isn't new, a workbook open in Calc still waits, an old empty flag is one try; a LibreOffice stand-in (a script with a child) stuck past `JOB_TIMEOUT` is killed with its child and the job lock is free |
