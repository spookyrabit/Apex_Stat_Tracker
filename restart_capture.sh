#!/usr/bin/env bash
# (Re)start the background capture as a systemd user service (apex-stat-capture, a persistent unit that also
# starts by itself at login).
#   ./restart_capture.sh            restart now
#   ./restart_capture.sh --after-match   restart once the current match has been written to the workbook
#   ./restart_capture.sh --install  write + enable the unit (starts at every login; doesn't start it now)
#   ./restart_capture.sh --print-unit    show the unit file this would write
cd "$(dirname "$0")"
D=$(pwd)
LOG="$D/Captures/capture.log"
UNIT=apex-stat-capture
UNIT_FILE="$HOME/.config/systemd/user/$UNIT.service"

# The unit runs the same python and appends to the same log as the old systemd-run did. A transient and a persistent
# unit of one name clash, so this unit is the only way the capture is started. OBS needn't be up yet: Stat_Capture
# waits for it (connect_obs retries every 10 s). RestartSec keeps a crash loop from hitting systemd's start limit.
unit_text() {
    cat <<UNIT_END
[Unit]
Description=Apex Stat Tracker capture (Stat_Capture.py; waits for OBS)

[Service]
WorkingDirectory=$D
ExecStart="$D/.venv/bin/python" "$D/Stat_Capture.py"
Restart=on-failure
RestartSec=5
StandardOutput=append:$LOG
StandardError=append:$LOG

[Install]
WantedBy=default.target
UNIT_END
}

install_unit() {
    if [ ! -x "$D/.venv/bin/python" ]; then
        echo "No $D/.venv/bin/python: run this in the project folder (not a git worktree)" >&2
        exit 1
    fi
    mkdir -p "$(dirname "$UNIT_FILE")" "$D/Captures"
    unit_text > "$UNIT_FILE"
    systemctl --user daemon-reload
    systemctl --user enable "$UNIT"
}

case "$1" in
    --print-unit) unit_text; exit 0 ;;
    --install) install_unit; exit 0 ;;
esac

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

[ -f "$UNIT_FILE" ] || install_unit
systemctl --user stop "$UNIT" 2>/dev/null
# A unit that crashed on the way out stays "failed" (or hit the start limit): clear that before starting it again
systemctl --user reset-failed "$UNIT" 2>/dev/null
systemctl --user restart "$UNIT"
