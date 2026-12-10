#!/usr/bin/env bash
# (Re)start the background capture as a systemd user service.
#   ./restart_capture.sh            restart now
#   ./restart_capture.sh --after-match   restart once the current match has been written to the workbook
cd "$(dirname "$0")"
D=$(pwd)
LOG="$D/Captures/capture.log"

if [ "$1" = "--after-match" ]; then
    # The newest match's own line: every read (the 20 min clean-ups too) prints "not added" for matches left to type
    # in by hand, and a match is often read once the next has begun - that restarted mid-match (2026-11-03 23:07)
    MATCH=$(ls -d "$D"/Captures/20*/ 2>/dev/null | sort | tail -1 | xargs -r basename)
    # What Sheet_Write.write_pending prints for a match; "not tracked" is a Mixtape game (Control / Gun Run / Team
    # Deathmatch), which never gets written - waiting for "added" after one never ended (2026-12-08 Gun Run)
    DONE="(added|not added|not tracked)"
    if ! grep -qE "  $MATCH: $DONE" "$LOG"; then
        tail -n0 -F "$LOG" | grep -m1 -E "  $MATCH: $DONE|is open in Calc" >/dev/null
        sleep 5
    fi
    # ...and not in the middle of the next one: that match can be written minutes into the next (2026-11-04 00:59, a
    # long read before it). Wait for a lobby / pre-game screen (the newest screen the capture logged), or 10 min quiet
    between_matches() {
        local last
        last=$(grep -oE '^\[[0-9:]{8}\] [a-z_]+$' "$LOG" | tail -1)
        case "${last##* }" in waiting|legend_select|your_squad) return 0 ;; esac
        [ $(( $(date +%s) - $(stat -c %Y "$LOG") )) -ge 600 ]
    }
    until between_matches; do sleep 10; done
fi

systemctl --user stop apex-stat-capture 2>/dev/null
# A unit that crashed on the way out stays "failed" and blocks starting a new one with the same name
systemctl --user reset-failed apex-stat-capture 2>/dev/null
systemd-run --user --unit=apex-stat-capture --working-directory="$D" -p Restart=on-failure \
    -p StandardOutput=append:"$LOG" -p StandardError=append:"$LOG" "$D/.venv/bin/python" "$D/Stat_Capture.py"
