from datetime import datetime, timedelta

import pytest

from cli_alarm.models import Alarm, Recurrence, RecurKind, State

# Reference clock: Thursday 2026-06-04 10:00 (weekday 3).
THU_10 = datetime(2026, 6, 4, 10, 0, 0)


def mk(at, kind=RecurKind.ONCE, days=None):
    return Alarm(at=at, recur=Recurrence(kind=kind, days=set(days or [])))


# ---- compute_next: ONCE ----
def test_once_future_today():
    a = mk("23:00")
    assert a.compute_next(THU_10) == THU_10.replace(hour=23, minute=0)


def test_once_past_rolls_tomorrow():
    a = mk("09:00")
    assert a.compute_next(THU_10) == datetime(2026, 6, 5, 9, 0)


# ---- compute_next: DAILY ----
def test_daily_past_is_tomorrow():
    a = mk("08:00", RecurKind.DAILY)
    assert a.compute_next(THU_10) == datetime(2026, 6, 5, 8, 0)


# ---- compute_next: WEEKDAYS (Mon-Fri) ----
def test_weekdays_skips_to_friday():
    # Thursday past-time -> next is Friday same week.
    a = mk("08:00", RecurKind.WEEKDAYS)
    assert a.compute_next(THU_10) == datetime(2026, 6, 5, 8, 0)


def test_weekdays_friday_past_skips_weekend_to_monday():
    fri_pm = datetime(2026, 6, 5, 20, 0)  # Friday evening
    a = mk("08:00", RecurKind.WEEKDAYS)
    assert a.compute_next(fri_pm) == datetime(2026, 6, 8, 8, 0)  # Monday


# ---- compute_next: CUSTOM ----
def test_custom_specific_days():
    # Only Wednesdays. Thursday now -> next Wednesday.
    a = mk("08:00", RecurKind.CUSTOM, days=[2])
    assert a.compute_next(THU_10) == datetime(2026, 6, 10, 8, 0)


# ---- fire_at: snooze overrides next_fire ----
def test_fire_at_prefers_snooze():
    a = mk("08:00", RecurKind.DAILY).hydrate(THU_10)
    assert a.fire_at() == a.next_fire
    a.snooze_until = THU_10 + timedelta(minutes=9)
    assert a.fire_at() == THU_10 + timedelta(minutes=9)


# ---- serde round-trip ----
def test_serde_roundtrip():
    a = Alarm(
        at="07:30",
        recur=Recurrence(kind=RecurKind.CUSTOM, days={0, 2, 4}),
        label="wake",
        state=State.RINGING,
        snooze_until=datetime(2026, 6, 4, 7, 39),
    )
    b = Alarm.from_dict(a.to_dict())
    assert b == a
    assert b.recur.days == {0, 2, 4}
    assert b.state == State.RINGING
    assert b.snooze_until == datetime(2026, 6, 4, 7, 39)


def test_serde_excludes_runtime_fields():
    a = mk("07:30").hydrate(THU_10)
    a.sound_pid = 1234
    d = a.to_dict()
    assert "next_fire" not in d
    assert "sound_pid" not in d
