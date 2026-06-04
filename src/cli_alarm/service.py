"""AlarmService — business logic over the repository.

Owns validation, recurrence construction, and id-based mutations. Holds no I/O
details (delegates to StoreRepository) and no time source of its own (Clock is
injected) so it is fully unit-testable with a frozen clock.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Callable, Optional

from . import timefmt
from .models import Alarm, RecurKind, Recurrence, State, Store
from .repository import StoreRepository


class ServiceError(Exception):
    """User-facing error (bad input). Maps to CLI exit code 2."""


class NotFoundError(ServiceError):
    """Unknown alarm id. Maps to CLI exit code 1."""


def _system_now() -> datetime:
    return datetime.now()


class AlarmService:
    def __init__(
        self,
        repo: Optional[StoreRepository] = None,
        now: Callable[[], datetime] = _system_now,
        nudge: Optional[Callable[[], bool]] = None,
    ):
        self.repo = repo or StoreRepository()
        self._now = now
        # Decoupled so service stays import-light and unit-testable; defaults to
        # signaling a running daemon to reload.
        self._nudge_fn = nudge

    def _nudge(self) -> None:
        if self._nudge_fn is not None:
            self._nudge_fn()
            return
        from . import daemon as dmn
        dmn.nudge()

    def _default_snooze_min(self) -> int:
        from .config import load_config
        return load_config().snooze_min

    # ---- helpers ----
    def _build_recurrence(self, repeat: Optional[str]) -> Recurrence:
        if not repeat:
            return Recurrence(kind=RecurKind.ONCE)
        key = repeat.strip().lower()
        if key == "daily":
            return Recurrence(kind=RecurKind.DAILY)
        if key == "weekdays":
            return Recurrence(kind=RecurKind.WEEKDAYS)
        # otherwise treat as an explicit weekday list, e.g. "mon,wed"
        days = timefmt.parse_weekdays(repeat)
        return Recurrence(kind=RecurKind.CUSTOM, days=days)

    def _resolve_at(self, time_spec: str, now: datetime) -> str:
        """Resolve a TIME spec to a stored 'HH:MM' wall-clock string."""
        try:
            dt = timefmt.parse_time_spec(time_spec, now)
        except timefmt.TimeParseError as e:
            raise ServiceError(str(e)) from e
        return f"{dt.hour:02d}:{dt.minute:02d}"

    # ---- commands ----
    def create(
        self,
        time_spec: str,
        repeat: Optional[str] = None,
        label: str = "",
    ) -> Alarm:
        now = self._now()
        try:
            recur = self._build_recurrence(repeat)
        except timefmt.TimeParseError as e:
            raise ServiceError(str(e)) from e
        at = self._resolve_at(time_spec, now)
        alarm = Alarm(at=at, recur=recur, label=label)
        with self.repo.txn() as store:
            store.add(alarm)
        alarm.hydrate(now)
        self._nudge()
        return alarm

    def list(self) -> list[Alarm]:
        store = self.repo.load()
        store.hydrate(self._now())
        return sorted(store.alarms, key=lambda a: a.fire_at() or self._now())

    def set_enabled(self, alarm_id: str, enabled: bool) -> Alarm:
        with self.repo.txn() as store:
            alarm = self._require(store, alarm_id)
            alarm.enabled = enabled
        alarm.hydrate(self._now())
        self._nudge()
        return alarm

    def remove(self, alarm_id: str) -> None:
        with self.repo.txn() as store:
            if not store.remove(alarm_id):
                raise NotFoundError(f"no alarm with id {alarm_id!r}")
        self._nudge()

    def snooze(self, alarm_id: str, minutes: Optional[int] = None) -> Alarm:
        """Re-arm a (typically ringing) alarm to fire again after N minutes."""
        mins = minutes if minutes is not None else self._default_snooze_min()
        if mins <= 0:
            raise ServiceError("snooze minutes must be positive")
        now = self._now()
        with self.repo.txn() as store:
            alarm = self._require(store, alarm_id)
            alarm.snooze_until = now + timedelta(minutes=mins)
            alarm.state = State.IDLE          # stop current ring; re-fire later
        self._nudge()
        return alarm

    def dismiss(self, alarm_id: str) -> Alarm:
        """Acknowledge a ringing alarm; daemon will stop it and reschedule."""
        with self.repo.txn() as store:
            alarm = self._require(store, alarm_id)
            alarm.state = State.DISMISSED
            alarm.snooze_until = None
        self._nudge()
        return alarm

    def next_alarm(self) -> Optional[Alarm]:
        now = self._now()
        store = self.repo.load()
        store.hydrate(now)
        upcoming = [a for a in store.active() if a.fire_at() and a.fire_at() > now]
        return min(upcoming, key=lambda a: a.fire_at()) if upcoming else None

    # ---- internal ----
    @staticmethod
    def _require(store: Store, alarm_id: str) -> Alarm:
        alarm = store.get(alarm_id)
        if alarm is None:
            raise NotFoundError(f"no alarm with id {alarm_id!r}")
        return alarm
