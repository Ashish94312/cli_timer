import json

import pytest

from cli_alarm.models import Alarm, RecurKind, Recurrence, State
from cli_alarm.repository import StoreRepository


@pytest.fixture
def repo(tmp_path):
    return StoreRepository(
        store_file=tmp_path / "alarms.json",
        lock_file=tmp_path / "alarms.lock",
    )


# ---- first run ----
def test_first_run_returns_empty(repo):
    store = repo.load()
    assert store.alarms == []


def test_save_creates_dir(tmp_path):
    nested = tmp_path / "deep" / "cfg"
    repo = StoreRepository(store_file=nested / "alarms.json",
                           lock_file=nested / "alarms.lock")
    repo.save(repo.load())
    assert (nested / "alarms.json").exists()


# ---- round trip ----
def test_roundtrip(repo):
    with repo.txn() as store:
        store.add(Alarm(at="07:30", label="wake",
                        recur=Recurrence(kind=RecurKind.WEEKDAYS)))
    again = repo.load()
    assert len(again.alarms) == 1
    a = again.alarms[0]
    assert a.at == "07:30" and a.label == "wake"
    assert a.recur.kind == RecurKind.WEEKDAYS


# ---- atomic write: temp file does not linger ----
def test_no_temp_leftover(repo):
    repo.save(repo.load())
    tmp = repo._store.with_suffix(".tmp")
    assert not tmp.exists()


# ---- corrupt recovery ----
def test_corrupt_json_recovers_and_backs_up(repo):
    repo._ensure_dir()
    repo._store.write_text("{ this is : not json ]")
    store = repo.load()  # must not raise
    assert store.alarms == []
    assert repo._store.with_suffix(".bak").exists()


def test_txn_exception_aborts_write(repo):
    with repo.txn() as store:
        store.add(Alarm(at="06:00"))
    with pytest.raises(RuntimeError):
        with repo.txn() as store:
            store.add(Alarm(at="07:00"))
            raise RuntimeError("boom")
    # second alarm must not have been written
    final = repo.load()
    assert len(final.alarms) == 1
    assert final.alarms[0].at == "06:00"


# ---- migration v1 -> v2 ----
def test_migration_v1_to_v2(repo):
    repo._ensure_dir()
    v1 = {
        "version": 1,
        "alarms": [
            {
                "id": "old1", "label": "legacy", "at": "08:15",
                "recur": {"kind": "DAILY", "days": []},
                "enabled": True,
                "snooze_min": 9,                 # v1-only field, must drop
                "next_fire": "2026-01-01T08:15:00",  # v1-only, must drop
            }
        ],
    }
    repo._store.write_text(json.dumps(v1))
    store = repo.load()
    assert store.version == 2
    a = store.alarms[0]
    assert a.id == "old1" and a.at == "08:15"
    assert a.state == State.IDLE
    assert a.snooze_until is None
    # confirm dropped fields don't round-trip back
    d = a.to_dict()
    assert "snooze_min" not in d and "next_fire" not in d
