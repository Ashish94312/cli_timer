"""CLI smoke tests — drive main() with an isolated store via CLI_ALARM_HOME."""

import pytest

from cli_alarm.cli import main


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    monkeypatch.setenv("CLI_ALARM_HOME", str(tmp_path))


def run(argv, capsys):
    code = main(argv)
    out = capsys.readouterr()
    return code, out.out, out.err


def test_set_and_list(capsys):
    code, out, _ = run(["set", "07:30", "--label", "wake"], capsys)
    assert code == 0 and "set for 07:30" in out
    code, out, _ = run(["list"], capsys)
    assert code == 0 and "07:30" in out and "wake" in out


def test_set_repeat_weekdays(capsys):
    code, out, _ = run(["set", "06:00", "-r", "weekdays"], capsys)
    assert code == 0 and "weekdays" in out


def test_bad_time_exit_2(capsys):
    code, _, err = run(["set", "30:00"], capsys)
    assert code == 2 and "error" in err


def test_rm_unknown_exit_1(capsys):
    code, _, err = run(["rm", "nope"], capsys)
    assert code == 1 and "no alarm" in err


def test_disable_hides_from_default_list(capsys):
    run(["set", "08:00"], capsys)
    _, out, _ = run(["list"], capsys)
    alarm_id = out.split()[0]
    run(["disable", alarm_id], capsys)
    _, out, _ = run(["list"], capsys)
    assert "No alarms." in out
    _, out_all, _ = run(["list", "--all"], capsys)
    assert alarm_id in out_all


def test_empty_list(capsys):
    code, out, _ = run(["list"], capsys)
    assert code == 0 and "No alarms." in out


def test_next_empty(capsys):
    code, out, _ = run(["next"], capsys)
    assert code == 0 and "No upcoming" in out
