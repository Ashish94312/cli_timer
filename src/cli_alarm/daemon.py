"""alarmd — the background scheduler.

DESIGN §3.4 / §3.9:
- **Event-driven**: sleeps until the soonest alarm (or a signal), never busy
  polls. While an alarm is ringing it wakes every RING_TICK to re-spawn the
  looping sound.
- **Single instance**: a pidfile held with a non-blocking flock; a second
  ``start`` is refused.
- **Signals**: SIGHUP -> reload store on next loop; SIGTERM/SIGINT -> stop,
  silence sounds, clean up pidfile.

Catch-up policy, snooze handling and crash-resume are layered on in M7; this
milestone delivers the core loop, waiter, locking and lifecycle.
"""

from __future__ import annotations

import errno
import fcntl
import logging
import os
import select
import signal
import sys
from datetime import datetime
from typing import Callable, Optional

from . import paths
from .backends import Clock, Notifier, SoundBackend, SystemClock, SubprocessSound, SystemNotifier
from .config import load_config
from .models import RecurKind, State, Store
from .repository import StoreRepository
from .ringer import Ringer

log = logging.getLogger("alarmd")

IDLE_TIMEOUT = 3600.0  # cap sleep when no alarms are scheduled
RING_TICK = 1.0        # while ringing, wake this often to re-loop the sound
GRACE = 120.0          # overdue beyond this (s) is treated as stale (DESIGN §3.5)


# ====================================================================
# Single-instance pidfile lock (DESIGN §8.12)
# ====================================================================
class SingleInstanceLock:
    def __init__(self, pidfile: Optional[object] = None):
        self.pidfile = pidfile or paths.pid_path()
        self._fh = None

    def acquire(self) -> bool:
        """Try to take the lock. Returns False if another daemon holds it."""
        paths.ensure_config_dir()
        self._fh = open(self.pidfile, "a+")
        try:
            fcntl.flock(self._fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            if e.errno in (errno.EACCES, errno.EAGAIN):
                self._fh.close()
                self._fh = None
                return False
            raise
        self._fh.seek(0)
        self._fh.truncate()
        self._fh.write(str(os.getpid()))
        self._fh.flush()
        return True

    def release(self) -> None:
        if self._fh is None:
            return
        try:
            fcntl.flock(self._fh, fcntl.LOCK_UN)
            self._fh.close()
            if os.path.exists(self.pidfile):
                os.remove(self.pidfile)
        except OSError:
            pass
        finally:
            self._fh = None

    @staticmethod
    def read_pid(pidfile: Optional[object] = None) -> Optional[int]:
        pf = pidfile or paths.pid_path()
        try:
            txt = open(pf).read().strip()
            return int(txt) if txt else None
        except (OSError, ValueError):
            return None


def nudge() -> bool:
    """Best-effort: tell a running daemon to reload (SIGHUP). True if signaled."""
    pid = SingleInstanceLock.read_pid()
    if not pid_alive(pid):
        return False
    try:
        os.kill(pid, signal.SIGHUP)
        return True
    except OSError:
        return False


def pid_alive(pid: Optional[int]) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
        return True
    except (ProcessLookupError, PermissionError):
        return False


# ====================================================================
# Waiter: sleep until timeout OR an external wake() (self-pipe)
# ====================================================================
class SelfPipeWaiter:
    def __init__(self):
        self._r, self._w = os.pipe()
        os.set_blocking(self._r, False)
        os.set_blocking(self._w, False)

    def wait(self, timeout: float) -> None:
        try:
            ready, _, _ = select.select([self._r], [], [], max(0.0, timeout))
        except InterruptedError:
            return
        if ready:
            try:
                while os.read(self._r, 4096):
                    pass
            except (BlockingIOError, OSError):
                pass

    def wake(self) -> None:
        try:
            os.write(self._w, b"\x01")
        except (BlockingIOError, OSError):
            pass

    def close(self) -> None:
        for fd in (self._r, self._w):
            try:
                os.close(fd)
            except OSError:
                pass


# ====================================================================
# Daemon
# ====================================================================
class Daemon:
    def __init__(
        self,
        repo: Optional[StoreRepository] = None,
        ringer: Optional[Ringer] = None,
        clock: Optional[Clock] = None,
        waiter: Optional[SelfPipeWaiter] = None,
    ):
        self.repo = repo or StoreRepository()
        self.clock = clock or SystemClock()
        self.waiter = waiter or SelfPipeWaiter()
        self.ringer = ringer or self._default_ringer()
        self._stop = False
        self._reload = True            # force initial load on first step
        self.store: Store = Store.empty()

    @staticmethod
    def _default_ringer() -> Ringer:
        cfg = load_config()
        sound: SoundBackend = SubprocessSound(
            None if cfg.sound_backend == "auto" else cfg.sound_backend
        )
        notifier: Notifier = SystemNotifier()
        return Ringer(notifier, sound, tone=cfg.tone)

    # ---- store loading ----
    def reload(self) -> None:
        """Load the store from disk and compute next_fire once (DESIGN §8.8).

        next_fire is the soonest occurrence strictly after 'now' at load time;
        the daemon then sleeps until it and fires when the clock reaches it. It
        is NOT recomputed every step — that would keep pushing the target into
        the future and the alarm would never become due.
        """
        self.store = self.repo.load()
        now = self.clock.now()
        for a in self.store.alarms:
            if a.next_fire is None and a.snooze_until is None:
                a.next_fire = a.compute_next(now)
        self._reload = False
        self._maybe_schedule_wake(now)

    def _maybe_schedule_wake(self, now: datetime) -> None:
        """Best-effort: wake the machine before the next alarm (macOS)."""
        try:
            from . import scheduler
            scheduler.schedule_wake(self.store.soonest(now))
        except Exception:  # never let wake scheduling break the loop
            pass

    def _persist_state(self, alarm) -> None:
        """Write back just this alarm's mutable state under the store lock."""
        with self.repo.txn() as disk:
            d = disk.get(alarm.id)
            if d is not None:
                d.state = alarm.state
                d.snooze_until = alarm.snooze_until
                d.enabled = alarm.enabled

    def _reschedule(self, alarm, now: datetime) -> None:
        """After a ring is resolved: ONCE disables, recurring advances."""
        alarm.snooze_until = None
        alarm.state = State.IDLE
        if alarm.recur.kind == RecurKind.ONCE:
            alarm.enabled = False
            alarm.next_fire = None
        else:
            alarm.next_fire = alarm.compute_next(now)

    def _reconcile(self, now: datetime) -> None:
        """Apply control-command transitions seen after a reload.

        - dismiss: stop the sound, reschedule/disable.
        - snooze: state was reset to IDLE with snooze_until set -> stop the old
          sound; it will re-fire at snooze_until.
        - crash-resume: a persisted RINGING alarm we aren't ringing -> resume.
        """
        # Stop sounds for alarms no longer in RINGING (snoozed/dismissed/removed).
        for aid in self.ringer.active_ids():
            a = self.store.get(aid)
            if a is None or a.state != State.RINGING:
                self.ringer.stop_id(aid)
        # Finalize dismissed alarms.
        for a in self.store.alarms:
            if a.state == State.DISMISSED:
                log.info("dismissed alarm %s -> reschedule", a.id)
                self._reschedule(a, now)
                self._persist_state(a)
        # Resume any alarm that was ringing when a previous daemon died.
        for a in self.store.active():
            if a.state == State.RINGING and not self.ringer.is_ringing(a.id):
                log.info("resuming ringing alarm %s after restart", a.id)
                self.ringer.ring(a)

    # ---- core loop step (unit-testable) ----
    def step(self) -> float:
        """Fire any due alarms, keep sounds looping, return seconds to sleep."""
        if self._reload:
            self.reload()
        now = self.clock.now()
        self._reconcile(now)
        for a in self.store.active():
            if a.state == State.RINGING or self.ringer.is_ringing(a.id):
                continue
            fire = a.fire_at()
            if not (fire and fire <= now):
                continue
            overdue = (now - fire).total_seconds()
            if overdue > GRACE and a.recur.kind != RecurKind.ONCE:
                # Stale recurring fire (e.g. machine was asleep): skip, advance.
                log.info("alarm %s overdue %.0fs -> skip stale, reschedule",
                         a.id, overdue)
                self._reschedule(a, now)
                self._persist_state(a)
                continue
            log.info("firing alarm %s (%s)", a.id, a.label or a.at)
            a.state = State.RINGING             # persist BEFORE ring (idempotent)
            self._persist_state(a)
            self.ringer.ring(a)
        self.ringer.tick()  # re-spawn finished sounds for still-ringing alarms
        return self._timeout(now)

    def _timeout(self, now: datetime) -> float:
        nxt = self.store.soonest(now)
        timeout = (nxt - now).total_seconds() if nxt else IDLE_TIMEOUT
        if self.ringer.active_ids():
            timeout = min(timeout, RING_TICK)
        return max(0.0, timeout)

    # ---- lifecycle ----
    def request_stop(self) -> None:
        self._stop = True
        self.waiter.wake()

    def request_reload(self) -> None:
        self._reload = True
        self.waiter.wake()

    def run(self) -> None:
        log.info("alarmd started pid=%s", os.getpid())
        while not self._stop:
            timeout = self.step()
            self.waiter.wait(timeout)
        self.ringer.stop_all()
        self.waiter.close()
        log.info("alarmd stopped")


# ====================================================================
# Process entry: signals, optional detach
# ====================================================================
def _install_signals(daemon: Daemon) -> None:
    signal.signal(signal.SIGTERM, lambda *_: daemon.request_stop())
    signal.signal(signal.SIGINT, lambda *_: daemon.request_stop())
    signal.signal(signal.SIGHUP, lambda *_: daemon.request_reload())


def _detach() -> None:
    """Double-fork to detach from the controlling terminal."""
    if os.fork() > 0:
        os._exit(0)
    os.setsid()
    if os.fork() > 0:
        os._exit(0)
    devnull = os.open(os.devnull, os.O_RDWR)
    for fd in (0, 1, 2):
        os.dup2(devnull, fd)


def run_daemon(detach: bool = True) -> int:
    """Acquire the single-instance lock and run the loop. Returns exit code."""
    lock = SingleInstanceLock()
    # Probe before detaching so the user gets immediate feedback.
    if not lock.acquire():
        print("alarmd already running", file=sys.stderr)
        return 1
    if detach:
        lock.release()       # child re-acquires after fork (pid changes)
        _detach()
        lock = SingleInstanceLock()
        if not lock.acquire():
            return 1
    logging.basicConfig(
        filename=str(paths.log_path()),
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    daemon = Daemon()
    _install_signals(daemon)
    try:
        daemon.run()
    finally:
        lock.release()
    return 0
