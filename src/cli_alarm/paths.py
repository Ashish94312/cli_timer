"""XDG config dir resolution + well-known file paths.

Honors $XDG_CONFIG_HOME, falls back to ~/.config. $CLI_ALARM_HOME overrides
everything (used by tests to isolate state).
"""

from __future__ import annotations

import os
from pathlib import Path


def config_dir() -> Path:
    """Return the cli-alarm config dir. Does not create it."""
    override = os.environ.get("CLI_ALARM_HOME")
    if override:
        return Path(override)
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / "cli-alarm"


def ensure_config_dir() -> Path:
    """Create (if needed) and return the config dir."""
    d = config_dir()
    d.mkdir(parents=True, exist_ok=True)
    return d


def store_path() -> Path:
    return config_dir() / "alarms.json"


def config_path() -> Path:
    return config_dir() / "config.json"


def lock_path() -> Path:
    return config_dir() / "alarms.lock"


def pid_path() -> Path:
    return config_dir() / "alarmd.pid"


def log_path() -> Path:
    return config_dir() / "alarmd.log"
