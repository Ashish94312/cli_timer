import json

from cli_alarm.config import Config, defaults, load_config


def test_first_run_writes_defaults(tmp_path):
    p = tmp_path / "config.json"
    cfg = load_config(p)
    assert p.exists()
    assert cfg.snooze_min == defaults()["snooze_min"]


def test_partial_config_merges_defaults(tmp_path):
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"snooze_min": 5}))
    cfg = load_config(p)
    assert cfg.snooze_min == 5
    assert cfg.tone == defaults()["tone"]  # filled from defaults


def test_corrupt_config_falls_back(tmp_path):
    p = tmp_path / "config.json"
    p.write_text("{ not json")
    cfg = load_config(p)
    assert cfg.snooze_min == defaults()["snooze_min"]


def test_unknown_keys_ignored(tmp_path):
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"snooze_min": 7, "future_flag": True}))
    cfg = load_config(p)
    assert cfg.snooze_min == 7
