from datetime import datetime

from cli_alarm import scheduler


def test_launchd_plist_content():
    p = scheduler.launchd_plist("/usr/local/bin/alarm", "/tmp/alarmd.log")
    assert scheduler.LAUNCHD_LABEL in p
    assert "<string>/usr/local/bin/alarm</string>" in p
    assert "<string>daemon</string>" in p and "<string>start</string>" in p
    assert "RunAtLoad" in p and "KeepAlive" in p
    assert "/tmp/alarmd.log" in p


def test_systemd_unit_content():
    u = scheduler.systemd_unit("/usr/local/bin/alarm")
    assert "ExecStart=/usr/local/bin/alarm daemon start --foreground" in u
    assert "Restart=always" in u
    assert "WantedBy=default.target" in u


def test_pmset_wake_args_format():
    args = scheduler.pmset_wake_args(datetime(2026, 6, 4, 7, 30, 0))
    # 30s lead -> 07:29:30
    assert args == ["pmset", "schedule", "wake", "06/04/26 07:29:30"]


def test_schedule_wake_noop_on_none():
    assert scheduler.schedule_wake(None) is False


def test_schedule_wake_noop_off_mac(monkeypatch):
    monkeypatch.setattr(scheduler.sys, "platform", "linux")
    assert scheduler.schedule_wake(datetime(2026, 6, 4, 7, 30)) is False


def test_install_writes_systemd_on_linux(tmp_path, monkeypatch):
    monkeypatch.setattr(scheduler.sys, "platform", "linux")
    unit = tmp_path / "cli-alarm.service"
    monkeypatch.setattr(scheduler, "systemd_unit_path", lambda: unit)
    monkeypatch.setattr(scheduler.shutil, "which", lambda _: None)  # no systemctl
    msg = scheduler.install()
    assert unit.exists()
    assert "systemctl not found" in msg


def test_install_writes_launchd_on_mac(tmp_path, monkeypatch):
    monkeypatch.setattr(scheduler.sys, "platform", "darwin")
    plist = tmp_path / "co.cli-alarm.daemon.plist"
    monkeypatch.setattr(scheduler, "launchd_plist_path", lambda: plist)
    monkeypatch.setattr(scheduler, "_run", lambda args: True)  # stub launchctl
    msg = scheduler.install()
    assert plist.exists()
    assert "launchd agent" in msg


def test_uninstall_removes_launchd(tmp_path, monkeypatch):
    monkeypatch.setattr(scheduler.sys, "platform", "darwin")
    plist = tmp_path / "co.cli-alarm.daemon.plist"
    plist.write_text("x")
    monkeypatch.setattr(scheduler, "launchd_plist_path", lambda: plist)
    monkeypatch.setattr(scheduler, "_run", lambda args: True)
    msg = scheduler.uninstall()
    assert not plist.exists()
    assert "removed" in msg
