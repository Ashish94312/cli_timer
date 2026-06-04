from datetime import datetime

import pytest

from cli_alarm.models import RecurKind
from cli_alarm.repository import StoreRepository
from cli_alarm.service import AlarmService, NotFoundError, ServiceError

THU_10 = datetime(2026, 6, 4, 10, 0, 0)  # Thursday


@pytest.fixture
def svc(tmp_path):
    repo = StoreRepository(store_file=tmp_path / "a.json",
                           lock_file=tmp_path / "a.lock")
    return AlarmService(repo=repo, now=lambda: THU_10, nudge=lambda: None)


def test_create_clock(svc):
    a = svc.create("07:30", label="wake")
    assert a.at == "07:30" and a.recur.kind == RecurKind.ONCE
    assert svc.list()[0].id == a.id


def test_create_offset_resolves_to_clock(svc):
    a = svc.create("+30m")
    assert a.at == "10:30"  # 10:00 + 30m


def test_create_repeat_daily(svc):
    assert svc.create("06:00", repeat="daily").recur.kind == RecurKind.DAILY


def test_create_repeat_weekdays(svc):
    assert svc.create("06:00", repeat="weekdays").recur.kind == RecurKind.WEEKDAYS


def test_create_repeat_custom(svc):
    a = svc.create("06:00", repeat="mon,wed,fri")
    assert a.recur.kind == RecurKind.CUSTOM and a.recur.days == {0, 2, 4}


def test_create_bad_time(svc):
    with pytest.raises(ServiceError):
        svc.create("99:99")


def test_create_bad_weekday(svc):
    with pytest.raises(ServiceError):
        svc.create("06:00", repeat="mon,funday")


def test_enable_disable(svc):
    a = svc.create("06:00")
    assert svc.set_enabled(a.id, False).enabled is False
    assert svc.set_enabled(a.id, True).enabled is True


def test_remove(svc):
    a = svc.create("06:00")
    svc.remove(a.id)
    assert svc.list() == []


def test_remove_unknown(svc):
    with pytest.raises(NotFoundError):
        svc.remove("zzzz")


def test_enable_unknown(svc):
    with pytest.raises(NotFoundError):
        svc.set_enabled("zzzz", True)


def test_next_alarm_picks_soonest(svc):
    svc.create("23:00")           # today 23:00
    soon = svc.create("11:00")    # today 11:00 (sooner)
    assert svc.next_alarm().id == soon.id


def test_next_alarm_ignores_disabled(svc):
    a = svc.create("11:00")
    svc.set_enabled(a.id, False)
    svc.create("23:00")
    assert svc.next_alarm().at == "23:00"


def test_list_sorted_by_fire(svc):
    svc.create("23:00")
    svc.create("11:00")
    ats = [a.at for a in svc.list()]
    assert ats == ["11:00", "23:00"]
