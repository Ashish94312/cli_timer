from datetime import datetime, timedelta

import pytest

from cli_alarm.backends import FakeNotifier, FakeSound, FrozenClock
from cli_alarm.daemon import Daemon, SingleInstanceLock, IDLE_TIMEOUT, RING_TICK
from cli_alarm.models import Alarm, RecurKind, Recurrence, State
from cli_alarm.repository import StoreRepository
from cli_alarm.ringer import Ringer

THU_10 = datetime(2026, 6, 4, 10, 0, 0)


@pytest.fixture
def env(tmp_path):
    repo = StoreRepository(store_file=tmp_path / "a.json",
                           lock_file=tmp_path / "a.lock")
    sound, notifier = FakeSound(), FakeNotifier()
    ringer = Ringer(notifier, sound, tone="/t.aiff")
    clock = FrozenClock(THU_10)
    daemon = Daemon(repo=repo, ringer=ringer, clock=clock)
    return daemon, repo, ringer, sound, clock


def add(repo, **kw):
    with repo.txn() as store:
        a = Alarm(**kw)
        store.add(a)
    return a.id


# ---- firing ----
def test_step_fires_due_alarm(env):
    daemon, repo, ringer, sound, clock = env
    aid = add(repo, at="10:30", recur=Recurrence(kind=RecurKind.ONCE))
    daemon.step()                       # reload: next_fire=10:30, not due yet
    assert not ringer.is_ringing(aid)
    clock.set(datetime(2026, 6, 4, 10, 30))  # clock reaches fire time
    daemon.step()
    assert ringer.is_ringing(aid)
    assert sound.played == ["/t.aiff"]
    assert repo.load().get(aid).state == State.RINGING  # persisted before ring


def test_step_does_not_refire_ringing(env):
    daemon, repo, ringer, sound, clock = env
    add(repo, at="10:30", recur=Recurrence(kind=RecurKind.ONCE))
    daemon.step()
    clock.set(datetime(2026, 6, 4, 10, 30))
    daemon.step()
    daemon.step()  # still due, but already RINGING
    assert len(sound.played) == 1


def test_step_skips_disabled(env):
    daemon, repo, ringer, sound, clock = env
    aid = add(repo, at="10:30", recur=Recurrence(kind=RecurKind.ONCE),
              enabled=False)
    daemon.step()
    clock.set(datetime(2026, 6, 4, 10, 30))
    daemon.step()
    assert not ringer.is_ringing(aid)


# ---- timeout calc ----
def test_timeout_idle_when_no_alarms(env):
    daemon, *_ = env
    assert daemon.step() == IDLE_TIMEOUT


def test_timeout_counts_down_to_next(env):
    daemon, repo, ringer, sound, clock = env
    add(repo, at="10:30", recur=Recurrence(kind=RecurKind.ONCE))  # 30m away
    t = daemon.step()
    assert t == pytest.approx(1800, abs=2)


def test_timeout_clamped_while_ringing(env):
    daemon, repo, ringer, sound, clock = env
    add(repo, at="10:30", recur=Recurrence(kind=RecurKind.ONCE))
    daemon.step()
    clock.set(datetime(2026, 6, 4, 10, 30))
    t = daemon.step()  # fires -> now ringing
    assert t == RING_TICK


def test_ring_tick_respawns_during_loop(env):
    daemon, repo, ringer, sound, clock = env
    add(repo, at="10:30", recur=Recurrence(kind=RecurKind.ONCE))
    daemon.step()
    clock.set(datetime(2026, 6, 4, 10, 30))
    daemon.step()
    pid = sound.live.copy().pop()
    sound.expire(pid)        # sound finished
    daemon.step()            # tick should re-spawn
    assert len(sound.played) == 2


# ---- single-instance lock ----
def test_single_instance_lock(tmp_path):
    pf = tmp_path / "alarmd.pid"
    a = SingleInstanceLock(pidfile=pf)
    b = SingleInstanceLock(pidfile=pf)
    assert a.acquire() is True
    assert b.acquire() is False     # second refused
    assert SingleInstanceLock.read_pid(pf) is not None
    a.release()
    assert not pf.exists()
    assert b.acquire() is True       # now free
    b.release()


# ---- lifecycle ----
def test_request_stop_breaks_run(env):
    daemon, repo, ringer, sound, clock = env
    # No alarms -> step returns IDLE_TIMEOUT; pre-stop so run() exits at once.
    daemon.request_stop()
    daemon.run()  # must return promptly
    assert daemon._stop is True
