"""Ringer — fires an alarm via notification + looping sound, non-blocking.

DESIGN §3.6 / §8.3: ring() returns immediately so the scheduler loop can keep
serving other due alarms; multiple alarms can ring at once. Sound is looped by
re-spawning the player whenever it exits (drive via tick()); stop() kills it.
The detached daemon never reads a keypress — dismiss/snooze arrive as store
state changes (M7), and the daemon calls stop() in response.
"""

from __future__ import annotations

from typing import Dict, Optional

from .backends import Notifier, SoundBackend
from .models import Alarm


class Ringer:
    def __init__(self, notifier: Notifier, sound: SoundBackend, tone: str):
        self._notifier = notifier
        self._sound = sound
        self._tone = tone
        self._active: Dict[str, Optional[int]] = {}  # alarm_id -> sound pid

    def ring(self, alarm: Alarm) -> Optional[int]:
        """Notify + start looping sound for ``alarm``. Idempotent per alarm."""
        if alarm.id in self._active:
            return self._active[alarm.id]
        title = "Alarm"
        message = alarm.label or f"{alarm.at} alarm"
        self._notifier.notify(title, message)
        pid = self._sound.play(self._tone)
        self._active[alarm.id] = pid
        alarm.sound_pid = pid
        return pid

    def tick(self) -> None:
        """Re-spawn any finished sound so ringing alarms keep looping."""
        for alarm_id, pid in list(self._active.items()):
            if not self._sound.is_alive(pid):
                self._active[alarm_id] = self._sound.play(self._tone)

    def stop(self, alarm: Alarm) -> None:
        """Stop ringing ``alarm`` (kill its sound). Safe if not ringing."""
        pid = self._active.pop(alarm.id, None)
        self._sound.kill(pid)
        alarm.sound_pid = None

    def stop_id(self, alarm_id: str) -> None:
        pid = self._active.pop(alarm_id, None)
        self._sound.kill(pid)

    def is_ringing(self, alarm_id: str) -> bool:
        return alarm_id in self._active

    def active_ids(self) -> list[str]:
        return list(self._active.keys())

    def stop_all(self) -> None:
        for alarm_id in list(self._active.keys()):
            self.stop_id(alarm_id)
