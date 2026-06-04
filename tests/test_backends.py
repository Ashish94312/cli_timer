import os
import sys
from datetime import datetime

import pytest

from cli_alarm.backends import (
    FakeNotifier,
    FakeSound,
    FrozenClock,
    SubprocessSound,
    SystemNotifier,
    _osa_escape,
    detect_sound_backend,
)


# ---- SubprocessSound safety (§8.11) ----
def test_no_backend_returns_none(tmp_path):
    snd = SubprocessSound(binname=None)
    snd.bin = None
    assert snd.play("whatever") is None


def test_non_whitelisted_backend_rejected(tmp_path):
    f = tmp_path / "t.aiff"
    f.write_bytes(b"x")
    snd = SubprocessSound(binname="afplay")
    snd.bin = "rm"  # force a non-whitelisted bin
    with pytest.raises(ValueError):
        snd.play(str(f))


def test_missing_tone_rejected():
    snd = SubprocessSound(binname="afplay")
    with pytest.raises(FileNotFoundError):
        snd.play("/no/such/tone.aiff")


def test_real_playback_pid_and_kill(tmp_path):
    # Use a real whitelisted player if present; otherwise skip.
    binname = detect_sound_backend()
    if not binname:
        pytest.skip("no audio backend on this host")
    f = tmp_path / "t.aiff"
    f.write_bytes(b"\x00" * 16)  # not real audio; player exits fast, that's fine
    snd = SubprocessSound(binname=binname)
    pid = snd.play(str(f))
    assert isinstance(pid, int)
    snd.kill(pid)  # must not raise even if already exited


def test_kill_none_is_noop():
    SubprocessSound(binname="afplay").kill(None)


# ---- osascript escaping ----
def test_osa_escape():
    assert _osa_escape('say "hi"\\') == 'say \\"hi\\"\\\\'


def test_notifier_banner_fallback(capsys, monkeypatch):
    # Force fallback: pretend nothing is available.
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr("cli_alarm.backends.shutil.which", lambda _: None)
    SystemNotifier().notify("Alarm", "wake up")
    err = capsys.readouterr().err
    assert "wake up" in err and "🔔" in err


# ---- fakes ----
def test_frozen_clock_advance():
    c = FrozenClock(datetime(2026, 6, 4, 10, 0))
    assert c.now() == datetime(2026, 6, 4, 10, 0)
    c.advance(minutes=9)
    assert c.now() == datetime(2026, 6, 4, 10, 9)


def test_fake_sound_records():
    snd = FakeSound()
    p1 = snd.play("a")
    p2 = snd.play("b")
    assert snd.played == ["a", "b"] and p1 != p2
    assert snd.live == {p1, p2}
    snd.kill(p1)
    assert snd.killed == [p1] and snd.live == {p2}


def test_fake_notifier_records():
    n = FakeNotifier()
    n.notify("Alarm", "wake")
    assert n.sent == [("Alarm", "wake")]
