"""User config (config.json): defaults for snooze, tone, sound backend.

Forward-compatible: unknown keys on disk are preserved, missing keys fall back
to DEFAULTS (DESIGN §8.16). First load creates the file.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from . import paths

# A tone that ships with the OS, so out-of-the-box it just works on macOS.
_MAC_TONE = "/System/Library/Sounds/Glass.aiff"
# Common freedesktop sound on many Linux distros; may be absent (validated later).
_LINUX_TONE = "/usr/share/sounds/freedesktop/stereo/alarm-clock-elapsed.oga"


def _default_tone() -> str:
    return _MAC_TONE if sys.platform == "darwin" else _LINUX_TONE


def defaults() -> dict:
    return {
        "snooze_min": 9,
        "tone": _default_tone(),
        "sound_backend": "auto",  # "auto" | afplay | paplay | aplay
    }


@dataclass
class Config:
    snooze_min: int
    tone: str
    sound_backend: str

    @classmethod
    def from_dict(cls, d: dict) -> "Config":
        merged = {**defaults(), **(d or {})}
        return cls(
            snooze_min=int(merged["snooze_min"]),
            tone=str(merged["tone"]),
            sound_backend=str(merged["sound_backend"]),
        )


def load_config(path: Optional[Path] = None) -> Config:
    cfg_path = path or paths.config_path()
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    if not cfg_path.exists():
        cfg_path.write_text(json.dumps(defaults(), indent=2))
        return Config.from_dict(defaults())
    try:
        raw = json.loads(cfg_path.read_text())
    except (json.JSONDecodeError, OSError):
        raw = {}
    return Config.from_dict(raw)
