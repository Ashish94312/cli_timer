"""M7: full ring lifecycle — fire, snooze, dismiss, reschedule, catch-up, resume.

Drives the real Daemon + AlarmService against a shared isolated repo with a
FrozenClock, so the daemon and the control commands meet through the store
exactly as they do in production (minus signals)."""

from datetime import datetime, timedelta

import pytest

from cli_alarm.backends import FakeNotifier, FakeSound, FrozenClock
from cli_alarm.daemon import Daemon, GRACE
from cli_alarm.models import Alarm, RecurKind, Recurrence, State
from cli_alarm.repository import StoreRepository
from cli_alarm.ringer import Ringer
from cli_alarm.service import AlarmService

THU_10 = datetime(2026, 6, 4, 10, 0, 0)


@pytest.fixture
def env(tmp_path):
    repo = StoreRepository(store_file=tmp_path / "a.json",
                           lock_file=tmp_path / "a.lock")
    sound, notifier = FakeSound(), FakeNotifier()
    ringer = Ringer(notifier, sound, tone="/t.aiff")
    clock = FrozenClock(THU_10)
    daemon = Daemon(repo=repo, ringer=ringer, clock=clock)
    svc = AlarmService(repo=repo, now=clock.now, nudge=lambda: None)
    return daemon, svc, repo, ringer, sound, clock


def reload_and_step(daemon):
    """Simulate a SIGHUP-driven reload followed by a loop step."""
    daemon.request_reload()
    return daemon.step()


# ---- dismiss: ONCE disables ----
def test_dismiss_once_disables(env):
    daemon, svc, repo, ringer, sound, clock = env
    a = svc.create("10:30")                 # ONCE
    daemon.step()
    clock.set(datetime(2026, 6, 4, 10, 30))
    daemon.step()
    assert ringer.is_ringing(a.id)
    svc.dismiss(a.id)
    reload_and_step(daemon)
    assert not ringer.is_ringing(a.id)
    disk = repo.load().get(a.id)
    assert disk.enabled is False
    assert disk.state == State.IDLE


# ---- dismiss: recurring reschedules to next day ----
def test_dismiss_recurring_reschedules(env):
    daemon, svc, repo, ringer, sound, clock = env
    a = svc.create("10:30", repeat="daily")
    daemon.step()
    clock.set(datetime(2026, 6, 4, 10, 30))
    daemon.step()
    assert ringer.is_ringing(a.id)
    svc.dismiss(a.id)
    reload_and_step(daemon)
    assert not ringer.is_ringing(a.id)
    disk = repo.load().get(a.id)
    assert disk.enabled is True
    # next_fire is runtime; daemon's in-memory copy advanced to tomorrow 10:30
    assert daemon.store.get(a.id).next_fire == datetime(2026, 6, 5, 10, 30)


# ---- snooze: re-arms and re-fires ----
def test_snooze_rearms_and_refires(env):
    daemon, svc, repo, ringer, sound, clock = env
    a = svc.create("10:30")
    daemon.step()
    clock.set(datetime(2026, 6, 4, 10, 30))
    daemon.step()
    assert ringer.is_ringing(a.id)
    svc.snooze(a.id, minutes=9)             # snooze 9m -> 10:39
    reload_and_step(daemon)
    assert not ringer.is_ringing(a.id)      # ring stopped
    # not yet due again
    assert not ringer.is_ringing(a.id)
    clock.set(datetime(2026, 6, 4, 10, 39))
    daemon.step()
    assert ringer.is_ringing(a.id)          # re-fired after snooze
    assert len(sound.played) == 2


def test_snooze_default_minutes(env, monkeypatch):
    daemon, svc, repo, ringer, sound, clock = env
    monkeypatch.setattr(svc, "_default_snooze_min", lambda: 5)
    a = svc.create("10:30")
    out = svc.snooze(a.id)                   # no explicit minutes
    assert out.snooze_until == THU_10 + timedelta(minutes=5)


# ---- crash-resume: persisted RINGING resumes on restart ----
def test_crash_resume(env, tmp_path):
    daemon, svc, repo, ringer, sound, clock = env
    a = svc.create("10:30")
    # Simulate a prior daemon that fired then died: state RINGING on disk.
    with repo.txn() as store:
        store.get(a.id).state = State.RINGING
    # Fresh daemon (new ringer) starts up.
    sound2, notifier2 = FakeSound(), FakeNotifier()
    ringer2 = Ringer(notifier2, sound2, tone="/t.aiff")
    fresh = Daemon(repo=repo, ringer=ringer2, clock=clock)
    fresh.step()                             # reload + reconcile -> resume
    assert ringer2.is_ringing(a.id)
    assert sound2.played == ["/t.aiff"]


# ---- catch-up: stale recurring fire is skipped, not machine-gunned ----
def test_catch_up_skips_stale_recurring(env):
    daemon, svc, repo, ringer, sound, clock = env
    a = svc.create("10:30", repeat="daily")
    daemon.step()                            # next_fire = today 10:30
    # Machine "asleep": clock jumps far past the fire time (> GRACE).
    clock.set(datetime(2026, 6, 4, 10, 30) + timedelta(seconds=GRACE + 60))
    daemon.step()
    assert not ringer.is_ringing(a.id)       # skipped, not rung
    # rescheduled to tomorrow
    assert daemon.store.get(a.id).next_fire == datetime(2026, 6, 5, 10, 30)


def test_catch_up_within_grace_still_fires(env):
    daemon, svc, repo, ringer, sound, clock = env
    a = svc.create("10:30", repeat="daily")
    daemon.step()
    clock.set(datetime(2026, 6, 4, 10, 30) + timedelta(seconds=30))  # within grace
    daemon.step()
    assert ringer.is_ringing(a.id)


def test_catch_up_once_fires_even_if_stale(env):
    daemon, svc, repo, ringer, sound, clock = env
    a = svc.create("10:30")                  # ONCE
    daemon.step()
    clock.set(datetime(2026, 6, 4, 10, 30) + timedelta(seconds=GRACE + 60))
    daemon.step()
    assert ringer.is_ringing(a.id)           # missed one-shot still matters
