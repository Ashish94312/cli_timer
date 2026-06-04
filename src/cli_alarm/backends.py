"""Injectable side-effect backends: Clock, SoundBackend, Notifier.

Everything that touches the real world (time, audio, notifications, subprocess)
lives behind a Protocol so the daemon/ringer can be driven with fakes in tests
(DESIGN §8.15). Real impls follow the layered fallback chains from §3.6 and the
no-shell / whitelist safety rules from §8.11.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional, Protocol, runtime_checkable

__all__ = [
    "Clock", "SoundBackend", "Notifier",
    "SystemClock", "SubprocessSound", "SystemNotifier",
    "FrozenClock", "FakeSound", "FakeNotifier",
    "detect_sound_backend",
]

# Only these audio players may ever be exec'd (never a user-supplied string).
_SOUND_BINS = ("afplay", "paplay", "aplay")


# ====================================================================
# Protocols
# ====================================================================
@runtime_checkable
class Clock(Protocol):
    def now(self) -> datetime: ...


@runtime_checkable
class SoundBackend(Protocol):
    def play(self, tone: str) -> Optional[int]:
        """Start one playback; return its pid (or None if no backend)."""

    def kill(self, pid: Optional[int]) -> None:
        """Stop a playback started by play()."""

    def is_alive(self, pid: Optional[int]) -> bool:
        """True while the playback process is still running."""


@runtime_checkable
class Notifier(Protocol):
    def notify(self, title: str, message: str) -> None: ...


# ====================================================================
# Real implementations
# ====================================================================
class SystemClock:
    def now(self) -> datetime:
        return datetime.now()


def detect_sound_backend() -> Optional[str]:
    """Pick the first available audio player from the whitelist."""
    for binname in _SOUND_BINS:
        if shutil.which(binname):
            return binname
    return None


class SubprocessSound:
    """Plays a tone via a whitelisted CLI player. No shell, ever (§8.11)."""

    def __init__(self, binname: Optional[str] = None):
        self.bin = binname or detect_sound_backend()

    def play(self, tone: str) -> Optional[int]:
        if not self.bin:
            # No audio backend — caller falls back to bell/banner.
            return None
        if self.bin not in _SOUND_BINS:
            raise ValueError(f"refusing non-whitelisted sound backend {self.bin!r}")
        if not tone or not Path(tone).is_file():
            raise FileNotFoundError(f"tone file not found: {tone!r}")
        # arg list -> no shell interpretation of tone path
        proc = subprocess.Popen(
            [self.bin, tone],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return proc.pid

    def kill(self, pid: Optional[int]) -> None:
        if not pid:
            return
        try:
            os.kill(pid, signal.SIGTERM)
            os.waitpid(pid, os.WNOHANG)  # reap if it's our child
        except (ProcessLookupError, PermissionError, ChildProcessError):
            pass

    def is_alive(self, pid: Optional[int]) -> bool:
        if not pid:
            return False
        try:
            os.waitpid(pid, os.WNOHANG)  # reap zombie so signal-0 is accurate
        except ChildProcessError:
            pass
        try:
            os.kill(pid, 0)
            return True
        except (ProcessLookupError, PermissionError):
            return False


class SystemNotifier:
    """Native notification with fallback chain: osascript -> notify-send -> banner."""

    def notify(self, title: str, message: str) -> None:
        if sys.platform == "darwin" and shutil.which("osascript"):
            script = (
                f'display notification "{_osa_escape(message)}" '
                f'with title "{_osa_escape(title)}"'
            )
            self._run(["osascript", "-e", script])
            return
        if shutil.which("notify-send"):
            self._run(["notify-send", title, message])
            return
        self._banner(title, message)

    @staticmethod
    def _run(args: list[str]) -> None:
        try:
            subprocess.run(args, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, check=False)
        except OSError:
            pass

    @staticmethod
    def _banner(title: str, message: str) -> None:
        bar = "=" * 40
        sys.stderr.write(f"\a\n{bar}\n  🔔 {title}\n  {message}\n{bar}\n")
        sys.stderr.flush()


def _osa_escape(text: str) -> str:
    """Escape for an AppleScript double-quoted string literal."""
    return text.replace("\\", "\\\\").replace('"', '\\"')


# ====================================================================
# Test fakes (importable so daemon/ringer tests need no real I/O)
# ====================================================================
class FrozenClock:
    """Clock that returns a fixed time; advanceable in tests."""

    def __init__(self, t: datetime):
        self._t = t

    def now(self) -> datetime:
        return self._t

    def advance(self, **kwargs) -> None:
        from datetime import timedelta
        self._t = self._t + timedelta(**kwargs)

    def set(self, t: datetime) -> None:
        self._t = t


class FakeSound:
    """Records play/kill calls; hands out incrementing fake pids."""

    def __init__(self):
        self.played: list[str] = []
        self.killed: list[int] = []
        self.live: set[int] = set()
        self._next = 1000

    def play(self, tone: str) -> Optional[int]:
        self.played.append(tone)
        pid = self._next
        self._next += 1
        self.live.add(pid)
        return pid

    def kill(self, pid: Optional[int]) -> None:
        if pid is None:
            return
        self.killed.append(pid)
        self.live.discard(pid)

    def is_alive(self, pid: Optional[int]) -> bool:
        return pid in self.live

    def expire(self, pid: int) -> None:
        """Test helper: simulate the playback process finishing on its own."""
        self.live.discard(pid)


class FakeNotifier:
    """Records notifications."""

    def __init__(self):
        self.sent: list[tuple[str, str]] = []

    def notify(self, title: str, message: str) -> None:
        self.sent.append((title, message))
