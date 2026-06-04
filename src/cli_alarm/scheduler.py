"""OS-native scheduling: keep alarmd alive across reboot, wake the machine.

DESIGN §3.10 / blockers #2:
- **launchd** (macOS): a LaunchAgent with RunAtLoad + KeepAlive restarts the
  daemon on login/reboot.
- **systemd --user** (Linux): a service unit with Restart=always, enabled for
  the default target.
- **pmset schedule wake** (macOS): wake the box ~30s before the next alarm so a
  sleeping laptop still rings.

Template builders are pure (unit-tested); install/uninstall and wake scheduling
shell out via arg lists (no shell, §8.11) and degrade gracefully when the tool
is absent.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from . import paths

LAUNCHD_LABEL = "co.cli-alarm.daemon"
SYSTEMD_UNIT = "cli-alarm.service"
WAKE_LEAD = timedelta(seconds=30)  # wake the machine this early


# ====================================================================
# Template builders (pure)
# ====================================================================
def launchd_plist(program: str, log_path: str) -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>{LAUNCHD_LABEL}</string>
    <key>ProgramArguments</key>
    <array>
        <string>{program}</string>
        <string>daemon</string>
        <string>start</string>
        <string>--foreground</string>
    </array>
    <key>RunAtLoad</key>
    <true/>
    <key>KeepAlive</key>
    <true/>
    <key>StandardOutPath</key>
    <string>{log_path}</string>
    <key>StandardErrorPath</key>
    <string>{log_path}</string>
</dict>
</plist>
"""


def systemd_unit(program: str) -> str:
    return f"""[Unit]
Description=cli-alarm background scheduler
After=default.target

[Service]
Type=simple
ExecStart={program} daemon start --foreground
Restart=always
RestartSec=5

[Install]
WantedBy=default.target
"""


def pmset_wake_args(next_fire: datetime) -> list[str]:
    """Build the `pmset schedule wake "<MM/dd/yy HH:mm:ss>"` arg list."""
    when = (next_fire - WAKE_LEAD).strftime("%m/%d/%y %H:%M:%S")
    return ["pmset", "schedule", "wake", when]


# ====================================================================
# Paths
# ====================================================================
def launchd_plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LAUNCHD_LABEL}.plist"


def systemd_unit_path() -> Path:
    return Path.home() / ".config" / "systemd" / "user" / SYSTEMD_UNIT


def _program() -> str:
    """Resolve the installed `alarm` entry point, else fall back to module run."""
    found = shutil.which("alarm")
    return found or f"{sys.executable} -m cli_alarm.cli"


def _run(args: list[str]) -> bool:
    try:
        subprocess.run(args, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, check=False)
        return True
    except OSError:
        return False


# ====================================================================
# Install / uninstall
# ====================================================================
def install() -> str:
    """Register the daemon for restart-on-boot. Returns a human status line."""
    program = _program()
    if sys.platform == "darwin":
        p = launchd_plist_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(launchd_plist(program, str(paths.log_path())))
        _run(["launchctl", "unload", str(p)])
        _run(["launchctl", "load", str(p)])
        return f"installed launchd agent at {p}"
    # Linux / other -> systemd user unit
    p = systemd_unit_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(systemd_unit(program))
    if shutil.which("systemctl"):
        _run(["systemctl", "--user", "daemon-reload"])
        _run(["systemctl", "--user", "enable", "--now", SYSTEMD_UNIT])
        return f"installed systemd user unit at {p}"
    return f"wrote {p} (systemctl not found; start manually)"


def uninstall() -> str:
    if sys.platform == "darwin":
        p = launchd_plist_path()
        if p.exists():
            _run(["launchctl", "unload", str(p)])
            p.unlink()
            return f"removed launchd agent {p}"
        return "no launchd agent installed"
    p = systemd_unit_path()
    if p.exists():
        if shutil.which("systemctl"):
            _run(["systemctl", "--user", "disable", "--now", SYSTEMD_UNIT])
        p.unlink()
        return f"removed systemd user unit {p}"
    return "no systemd user unit installed"


# ====================================================================
# Wake scheduling
# ====================================================================
def schedule_wake(next_fire: Optional[datetime]) -> bool:
    """Ask the OS to wake the machine before ``next_fire`` (macOS only).

    Best-effort: returns False (no-op) on non-mac or if pmset is unavailable.
    """
    if next_fire is None or sys.platform != "darwin" or not shutil.which("pmset"):
        return False
    return _run(pmset_wake_args(next_fire))
