"""restart_capture.sh --print-unit: the login unit runs Stat_Capture.py from this folder, restarts on failure, starts at
login, and has the name the Control Panel's Capture tab asks systemd about."""
import re, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
script = (ROOT / "restart_capture.sh").read_text()
panel = (ROOT / "Control_Panel.py").read_text()

service = re.search(r'^SERVICE = "([^"]+)"', panel, re.M).group(1)
assert re.search(rf"^UNIT={service}$", script, re.M), f"restart_capture.sh UNIT isn't the panel's SERVICE {service}"
code = "\n".join(l for l in script.splitlines() if not l.lstrip().startswith("#"))
assert "systemd-run" not in code, "a transient unit of the same name would clash with the persistent one"
assert "systemctl --user restart" in script and "--install" in script

unit = subprocess.run(["bash", str(ROOT / "restart_capture.sh"), "--print-unit"], capture_output=True, text=True,
                      check=True).stdout
keys = dict(re.findall(r"^(\w+)=(.*)$", unit, re.M))
assert keys["Restart"] == "on-failure"
assert keys["WantedBy"] == "default.target"
assert keys["WorkingDirectory"] == str(ROOT)
assert keys["ExecStart"] == f'"{ROOT}/.venv/bin/python" "{ROOT}/Stat_Capture.py"'
assert (ROOT / "Stat_Capture.py").exists()
log = f"append:{ROOT}/Captures/capture.log"
assert keys["StandardOutput"] == log and keys["StandardError"] == log
print("ok")
