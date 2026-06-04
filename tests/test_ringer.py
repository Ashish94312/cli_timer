from cli_alarm.backends import FakeNotifier, FakeSound
from cli_alarm.models import Alarm
from cli_alarm.ringer import Ringer


def test_ring_notifies_and_plays():
    notifier, sound = FakeNotifier(), FakeSound()
    r = Ringer(notifier, sound, tone="/t.aiff")
    a = Alarm(at="07:00", label="wake")
    pid = r.ring(a)
    assert notifier.sent == [("Alarm", "wake")]
    assert sound.played == ["/t.aiff"]
    assert a.sound_pid == pid
    assert r.is_ringing(a.id)


def test_ring_uses_at_when_no_label():
    notifier, sound = FakeNotifier(), FakeSound()
    r = Ringer(notifier, sound, tone="/t.aiff")
    r.ring(Alarm(at="07:00"))
    assert notifier.sent[0][1] == "07:00 alarm"


def test_ring_idempotent():
    notifier, sound = FakeNotifier(), FakeSound()
    r = Ringer(notifier, sound, tone="/t.aiff")
    a = Alarm(at="07:00")
    pid1 = r.ring(a)
    pid2 = r.ring(a)
    assert pid1 == pid2
    assert len(sound.played) == 1  # not played twice


def test_stop_kills_and_clears():
    notifier, sound = FakeNotifier(), FakeSound()
    r = Ringer(notifier, sound, tone="/t.aiff")
    a = Alarm(at="07:00")
    pid = r.ring(a)
    r.stop(a)
    assert sound.killed == [pid]
    assert not r.is_ringing(a.id)
    assert a.sound_pid is None


def test_stop_not_ringing_is_safe():
    r = Ringer(FakeNotifier(), FakeSound(), tone="/t.aiff")
    r.stop(Alarm(at="07:00"))  # must not raise


def test_multiple_alarms_concurrent():
    notifier, sound = FakeNotifier(), FakeSound()
    r = Ringer(notifier, sound, tone="/t.aiff")
    a, b = Alarm(at="07:00"), Alarm(at="08:00")
    r.ring(a)
    r.ring(b)
    assert set(r.active_ids()) == {a.id, b.id}
    assert len(sound.played) == 2


def test_tick_respawns_finished_sound():
    notifier, sound = FakeNotifier(), FakeSound()
    r = Ringer(notifier, sound, tone="/t.aiff")
    a = Alarm(at="07:00")
    pid = r.ring(a)
    sound.expire(pid)            # simulate player finishing
    assert not sound.is_alive(pid)
    r.tick()                     # should re-spawn
    assert len(sound.played) == 2
    assert r.is_ringing(a.id)


def test_tick_no_respawn_while_alive():
    sound = FakeSound()
    r = Ringer(FakeNotifier(), sound, tone="/t.aiff")
    r.ring(Alarm(at="07:00"))
    r.tick()
    assert len(sound.played) == 1  # still alive, no re-spawn


def test_stop_all():
    sound = FakeSound()
    r = Ringer(FakeNotifier(), sound, tone="/t.aiff")
    r.ring(Alarm(at="07:00"))
    r.ring(Alarm(at="08:00"))
    r.stop_all()
    assert r.active_ids() == []
    assert len(sound.killed) == 2
