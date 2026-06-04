# cli-alarm

A command-line alarm clock for macOS and Linux. Pure Python standard library —
no web UI, no database, no third-party runtime dependencies.

Alarms are owned by a small background daemon (`alarmd`) so they keep firing
after you close the shell. The daemon notifies you and plays a sound; you snooze
or dismiss from any terminal.

See [DESIGN.md](DESIGN.md) for the architecture, blocker analysis, and worked
solutions.

---

## Install

```bash
pipx install .            # recommended: isolated, puts `alarm` on PATH
# or
pip install .
```

Then optionally register the daemon to start on login/reboot:

```bash
alarm install             # launchd agent (macOS) / systemd --user unit (Linux)
```

## Run

**Installed** (after `pip`/`pipx install`):

```bash
alarm set 07:30 -l "wake up"
alarm daemon start
```

**From source, without installing** — run the module directly:

```bash
cd cli_timer
PYTHONPATH=src python3 -m cli_alarm.cli set 07:30 -l "wake up"
PYTHONPATH=src python3 -m cli_alarm.cli daemon start --foreground   # Ctrl-C to stop
PYTHONPATH=src python3 -m cli_alarm.cli list
```

Isolate all state (alarms, config, logs) into a scratch dir — handy for trying
it out without touching `~/.config`:

```bash
export CLI_ALARM_HOME=$(mktemp -d)
PYTHONPATH=src python3 -m cli_alarm.cli set +1m -l test
```

## Test

```bash
pip install -e ".[dev]"     # installs pytest
pytest                      # run the full suite (119 tests)
```

Or without installing the package:

```bash
pip install pytest
PYTHONPATH=src pytest -q
```

Useful variations:

```bash
pytest -q                       # quiet
pytest tests/test_daemon.py     # one module
pytest -k snooze -v             # tests matching a keyword
```

Tests are deterministic and fast (~0.5s): time, sound, and notifications run
through injected fakes (`FrozenClock`/`FakeSound`/`FakeNotifier`), so no real
clock waits, audio, or pop-ups. The daemon loop is unit-tested by advancing a
frozen clock and asserting on `step()`.

## Quick start

```bash
alarm set 07:30 --repeat weekdays --label "wake up"
alarm daemon start        # start the background scheduler (auto-started by `set`)
alarm list
# …when it rings:
alarm snooze <id>         # snooze (default 9 min)
alarm dismiss <id>        # stop it
```

## Commands

| Command | Description |
|---------|-------------|
| `alarm set <TIME> [--label L] [--repeat R]` | Create an alarm |
| `alarm list [--all]` | List alarms (`--all` includes disabled) |
| `alarm next` | Show the soonest upcoming alarm |
| `alarm enable <id>` / `disable <id>` | Toggle an alarm |
| `alarm rm <id>` | Delete an alarm |
| `alarm snooze <id> [MINUTES]` | Re-arm a ringing alarm |
| `alarm dismiss <id>` | Acknowledge a ringing alarm |
| `alarm daemon start [--foreground]` | Start the scheduler |
| `alarm daemon stop` / `status` | Stop / inspect the scheduler |
| `alarm install` / `uninstall` | Register / remove boot autostart |

### TIME

- `HH:MM` — 24-hour clock time (`07:30`, `23:00`). Fires at the next occurrence.
- `+DUR` — relative offset from now, chained units: `+30m`, `+1h30m`, `+90s`.

### --repeat

- `daily` — every day
- `weekdays` — Mon–Fri
- `mon,wed,fri` — an explicit comma list (`mon tue wed thu fri sat sun`)

Omit `--repeat` for a one-shot alarm (disables itself after it rings).

## Examples

```bash
alarm set 06:45 -r weekdays -l "gym"
alarm set 14:00 -r mon,wed -l "standup"
alarm set +25m  -l "tea"            # one-shot, 25 minutes from now
alarm next
alarm snooze 4f2a 5                 # snooze that alarm 5 minutes
```

## How it works

```
alarm (CLI)  ──writes──►  ~/.config/cli-alarm/alarms.json  ◄──reads──  alarmd
     │                                                                    │
     └────────────────── SIGHUP "reload" ────────────────────────────────┘
                                                              notify + sound ─► you
```

- **CLI** is short-lived: it validates input, mutates the JSON store under a
  file lock, and nudges the daemon to reload. It never rings.
- **alarmd** is event-driven: it sleeps until the next alarm (not a busy poll),
  fires by sending a desktop notification and looping a sound, and reschedules
  recurring alarms.
- Because the daemon has no terminal, **snooze/dismiss are commands**, not
  keypresses — run them from any shell while an alarm rings.

State lives in `~/.config/cli-alarm/` (override with `$CLI_ALARM_HOME`):

| File | Purpose |
|------|---------|
| `alarms.json` | the alarms (human-readable) |
| `config.json` | defaults: snooze minutes, tone, sound backend |
| `alarmd.log` | daemon log (`alarm daemon status` tails it) |
| `alarmd.pid` | single-instance lock |

## Configuration

`~/.config/cli-alarm/config.json` (created on first run):

```json
{
  "snooze_min": 9,
  "tone": "/System/Library/Sounds/Glass.aiff",
  "sound_backend": "auto"
}
```

`sound_backend` is `auto` (detect) or one of `afplay`, `paplay`, `aplay`.

## Behavior notes & limitations

- **Granularity is one minute.** Clock alarms are `HH:MM`; `+Ns` offsets round
  to the minute.
- **Wake from sleep**: on macOS the daemon asks `pmset` to wake the machine
  before an alarm. This needs privileges and may be a no-op otherwise; a missed
  alarm fires once on the next wake (catch-up), and stale recurring alarms are
  skipped rather than fired in a burst.
- **Notifications** obey system Do-Not-Disturb/Focus; the sound still plays.
- **No audio backend / headless**: falls back to a terminal bell + banner.

## Development

```bash
pip install -e ".[dev]"
pytest                    # full suite
alarm daemon start -f     # run the daemon in the foreground for debugging
```

Layout (`src/cli_alarm/`): `cli` · `service` · `models` · `repository` ·
`daemon` · `scheduler` · `ringer` · `backends` · `config` · `timefmt` · `paths`.
All side effects (time, sound, notifications, subprocess) sit behind injectable
backends, so the scheduler and ring lifecycle are tested deterministically with
a frozen clock and fakes.
