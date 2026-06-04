"""Domain models: Recurrence, Alarm, and their (de)serialization.

Source-of-truth rule (DESIGN §8.8): only ``at`` + ``recur`` + ``enabled`` +
``state`` + ``snooze_until`` are persisted. ``next_fire`` is a derived cache,
recomputed on load; ``sound_pid`` is pure runtime. Both are excluded from serde.

Time is wall-clock local (DESIGN §8.9): ``compute_next`` builds a naive-local
datetime each call, so DST shifts and timezone travel "just work".
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from enum import Enum
from typing import Optional

from . import timefmt

__all__ = ["RecurKind", "State", "Recurrence", "Alarm", "Store", "SCHEMA_VERSION"]

SCHEMA_VERSION = 2


class RecurKind(str, Enum):
    ONCE = "ONCE"
    DAILY = "DAILY"
    WEEKDAYS = "WEEKDAYS"  # Mon-Fri
    CUSTOM = "CUSTOM"      # explicit set of weekday ints


class State(str, Enum):
    IDLE = "IDLE"
    RINGING = "RINGING"
    DISMISSED = "DISMISSED"


_WEEKDAYS_SET = {0, 1, 2, 3, 4}  # Mon..Fri


@dataclass
class Recurrence:
    kind: RecurKind = RecurKind.ONCE
    days: set[int] = field(default_factory=set)  # used only for CUSTOM

    def matches(self, d) -> bool:
        """True if a date with weekday d.weekday() is eligible to fire."""
        wd = d.weekday()
        if self.kind == RecurKind.DAILY or self.kind == RecurKind.ONCE:
            return True
        if self.kind == RecurKind.WEEKDAYS:
            return wd in _WEEKDAYS_SET
        if self.kind == RecurKind.CUSTOM:
            return wd in self.days
        return False

    def to_dict(self) -> dict:
        return {"kind": self.kind.value, "days": sorted(self.days)}

    @classmethod
    def from_dict(cls, d: dict) -> "Recurrence":
        return cls(
            kind=RecurKind(d.get("kind", "ONCE")),
            days=set(d.get("days", []) or []),
        )


def _gen_id() -> str:
    """Short, collision-unlikely id (4 hex chars)."""
    return secrets.token_hex(2)


@dataclass
class Alarm:
    at: str                                   # "HH:MM" — authoritative
    recur: Recurrence = field(default_factory=Recurrence)
    label: str = ""
    enabled: bool = True
    state: State = State.IDLE
    snooze_until: Optional[datetime] = None   # transient override of next_fire
    id: str = field(default_factory=_gen_id)
    # --- runtime only (never persisted) ---
    next_fire: Optional[datetime] = field(default=None, compare=False)
    sound_pid: Optional[int] = field(default=None, compare=False)

    # ---- scheduling ----
    def clock_time(self) -> time:
        return timefmt.parse_clock(self.at)

    def compute_next(self, now: datetime) -> datetime:
        """Next wall-clock firing strictly after (or equal handling) ``now``.

        Scans up to 8 days to honor recurrence; ONCE simply takes the next
        future occurrence of the clock time.
        """
        t = self.clock_time()
        cand = now.replace(hour=t.hour, minute=t.minute, second=0, microsecond=0)
        for _ in range(9):
            if cand > now and self.recur.matches(cand.date()):
                return cand
            cand += timedelta(days=1)
        # Unreachable for valid recurrences; defensive fallback.
        return cand

    def fire_at(self) -> Optional[datetime]:
        """Effective time the alarm should ring: snooze wins over next_fire."""
        return self.snooze_until or self.next_fire

    def hydrate(self, now: datetime) -> "Alarm":
        """Recompute the derived next_fire cache from authoritative fields."""
        self.next_fire = self.compute_next(now)
        return self

    # ---- serialization ----
    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "label": self.label,
            "at": self.at,
            "recur": self.recur.to_dict(),
            "enabled": self.enabled,
            "state": self.state.value,
            "snooze_until": (
                self.snooze_until.isoformat() if self.snooze_until else None
            ),
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Alarm":
        snooze = d.get("snooze_until")
        return cls(
            id=d.get("id", _gen_id()),
            label=d.get("label", ""),
            at=d["at"],
            recur=Recurrence.from_dict(d.get("recur", {})),
            enabled=bool(d.get("enabled", True)),
            state=State(d.get("state", "IDLE")),
            snooze_until=datetime.fromisoformat(snooze) if snooze else None,
        )


@dataclass
class Store:
    """In-memory collection of alarms with id lookup + scheduling helpers."""

    alarms: list[Alarm] = field(default_factory=list)
    version: int = SCHEMA_VERSION

    # ---- lookup / mutation ----
    def get(self, alarm_id: str) -> Optional[Alarm]:
        return next((a for a in self.alarms if a.id == alarm_id), None)

    def add(self, alarm: Alarm) -> Alarm:
        self.alarms.append(alarm)
        return alarm

    def remove(self, alarm_id: str) -> bool:
        before = len(self.alarms)
        self.alarms = [a for a in self.alarms if a.id != alarm_id]
        return len(self.alarms) != before

    # ---- scheduling views ----
    def active(self) -> list[Alarm]:
        """Enabled alarms eligible to be considered for firing."""
        return [a for a in self.alarms if a.enabled]

    def hydrate(self, now: datetime) -> "Store":
        for a in self.alarms:
            a.hydrate(now)
        return self

    def soonest(self, now: datetime) -> Optional[datetime]:
        times = [a.fire_at() for a in self.active() if a.fire_at()]
        future = [t for t in times if t and t > now]
        return min(future) if future else None

    # ---- serialization ----
    def to_dict(self) -> dict:
        return {
            "version": SCHEMA_VERSION,
            "alarms": [a.to_dict() for a in self.alarms],
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Store":
        d = migrate(d)
        return cls(
            version=SCHEMA_VERSION,
            alarms=[Alarm.from_dict(a) for a in d.get("alarms", [])],
        )

    @classmethod
    def empty(cls) -> "Store":
        return cls(alarms=[], version=SCHEMA_VERSION)


def migrate(raw: dict) -> dict:
    """Upgrade an on-disk store dict to the current SCHEMA_VERSION.

    v1 -> v2: persisted ``next_fire`` and per-alarm ``snooze_min`` are dropped
    (next_fire is now derived; snooze duration lives in config). ``state`` and
    ``snooze_until`` are introduced with safe defaults.
    """
    version = raw.get("version", 1)
    if version >= SCHEMA_VERSION:
        return raw
    if version == 1:
        for a in raw.get("alarms", []):
            a.pop("next_fire", None)
            a.pop("snooze_min", None)
            a.setdefault("state", "IDLE")
            a.setdefault("snooze_until", None)
        raw["version"] = 2
    return raw
