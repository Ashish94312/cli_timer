from datetime import datetime, timedelta

import pytest

from cli_alarm import timefmt
from cli_alarm.timefmt import TimeParseError

NOW = datetime(2026, 6, 4, 10, 0, 0)  # Thu


# ---- parse_clock ----
@pytest.mark.parametrize("text,hh,mm", [
    ("07:30", 7, 30),
    ("0:00", 0, 0),
    ("23:59", 23, 59),
    ("  09:05 ", 9, 5),
])
def test_parse_clock_ok(text, hh, mm):
    t = timefmt.parse_clock(text)
    assert (t.hour, t.minute) == (hh, mm)


@pytest.mark.parametrize("bad", ["24:00", "07:60", "7:5", "abc", "0730", "-1:00"])
def test_parse_clock_bad(bad):
    with pytest.raises(TimeParseError):
        timefmt.parse_clock(bad)


# ---- parse_duration ----
@pytest.mark.parametrize("text,secs", [
    ("30m", 1800),
    ("1h30m", 5400),
    ("90s", 90),
    ("2h", 7200),
    ("1h1m1s", 3661),
])
def test_parse_duration_ok(text, secs):
    assert timefmt.parse_duration(text) == timedelta(seconds=secs)


@pytest.mark.parametrize("bad", ["", "0m", "5", "1d", "h", "1.5h", "-5m"])
def test_parse_duration_bad(bad):
    with pytest.raises(TimeParseError):
        timefmt.parse_duration(bad)


# ---- parse_time_spec ----
def test_time_spec_offset():
    assert timefmt.parse_time_spec("+30m", NOW) == NOW + timedelta(minutes=30)


def test_time_spec_clock_future_today():
    assert timefmt.parse_time_spec("23:00", NOW) == NOW.replace(hour=23, minute=0)


def test_time_spec_clock_past_rolls_tomorrow():
    got = timefmt.parse_time_spec("09:00", NOW)
    assert got == NOW.replace(hour=9, minute=0) + timedelta(days=1)


# ---- parse_weekdays ----
def test_weekdays_ok():
    assert timefmt.parse_weekdays("mon,wed,fri") == {0, 2, 4}
    assert timefmt.parse_weekdays("SUN") == {6}


@pytest.mark.parametrize("bad", ["", "funday", "mon,xyz"])
def test_weekdays_bad(bad):
    with pytest.raises(TimeParseError):
        timefmt.parse_weekdays(bad)


# ---- humanize_delta ----
@pytest.mark.parametrize("secs,expect", [
    (0, "now"),
    (-5, "now"),
    (90, "1m 30s"),
    (3661, "1h 1m 1s"),
    (90000, "1d 1h"),
])
def test_humanize(secs, expect):
    assert timefmt.humanize_delta(timedelta(seconds=secs)) == expect
