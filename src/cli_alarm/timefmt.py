"""Time parsing and humanizing for the CLI.

Grammar
-------
TIME      := CLOCK | OFFSET
CLOCK     := HH:MM          (24h, 00:00..23:59)
OFFSET    := "+" DUR        (relative to now, e.g. +30m, +1h30m)
DUR       := (\\d+[hms])+    (chained units, e.g. 1h30m, 90s)
WEEKDAYS  := DAY ("," DAY)*  (mon,tue,wed,thu,fri,sat,sun — case-insensitive)

Everything is wall-clock local time; no timezone math (see DESIGN §8.9).
"""

from __future__ import annotations

import re
from datetime import datetime, time, timedelta

__all__ = [
    "TimeParseError",
    "parse_clock",
    "parse_duration",
    "parse_time_spec",
    "parse_weekdays",
    "humanize_delta",
]

_DUR_TOKEN = re.compile(r"(\d+)([hms])")
_DUR_FULL = re.compile(r"^(?:\d+[hms])+$")

_WEEKDAYS = {
    "mon": 0, "tue": 1, "wed": 2, "thu": 3,
    "fri": 4, "sat": 5, "sun": 6,
}
_UNIT_SECONDS = {"h": 3600, "m": 60, "s": 1}


class TimeParseError(ValueError):
    """Raised when a user-supplied time/duration/weekday string is invalid."""


def parse_clock(text: str) -> time:
    """Parse 'HH:MM' (24h) into a datetime.time. Raises TimeParseError."""
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", text.strip())
    if not m:
        raise TimeParseError(
            f"bad clock time {text!r}; expected HH:MM (24h), e.g. 07:30"
        )
    hh, mm = int(m.group(1)), int(m.group(2))
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        raise TimeParseError(f"clock time out of range {text!r}; HH 0-23, MM 0-59")
    return time(hour=hh, minute=mm)


def parse_duration(text: str) -> timedelta:
    """Parse a chained duration like '1h30m', '90s', '2h' into a timedelta."""
    s = text.strip()
    if not s or not _DUR_FULL.match(s):
        raise TimeParseError(
            f"bad duration {text!r}; use chained units like 1h30m, 45m, 90s"
        )
    total = 0
    for value, unit in _DUR_TOKEN.findall(s):
        total += int(value) * _UNIT_SECONDS[unit]
    if total <= 0:
        raise TimeParseError(f"duration must be positive, got {text!r}")
    return timedelta(seconds=total)


def parse_time_spec(text: str, now: datetime) -> datetime:
    """Resolve a TIME spec to an absolute wall-clock datetime.

    '+<dur>' is relative to ``now``. 'HH:MM' is the next future occurrence of
    that clock time (today if still ahead, else tomorrow).
    """
    s = text.strip()
    if s.startswith("+"):
        return now + parse_duration(s[1:])
    clock = parse_clock(s)
    cand = now.replace(hour=clock.hour, minute=clock.minute, second=0, microsecond=0)
    if cand <= now:
        cand += timedelta(days=1)
    return cand


def parse_weekdays(text: str) -> set[int]:
    """Parse 'mon,wed,fri' into a set of weekday ints (Mon=0..Sun=6)."""
    days: set[int] = set()
    for token in text.split(","):
        key = token.strip().lower()
        if key not in _WEEKDAYS:
            raise TimeParseError(
                f"unknown weekday {token!r}; use mon,tue,wed,thu,fri,sat,sun"
            )
        days.add(_WEEKDAYS[key])
    if not days:
        raise TimeParseError("no weekdays given")
    return days


def humanize_delta(delta: timedelta) -> str:
    """Render a timedelta as a short human string, e.g. '1h 30m', 'now'."""
    secs = int(delta.total_seconds())
    if secs <= 0:
        return "now"
    parts = []
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60), ("s", 1)):
        if secs >= size:
            qty, secs = divmod(secs, size)
            parts.append(f"{qty}{unit}")
    return " ".join(parts[:3])
