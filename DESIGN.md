# CLI Alarm Clock — Architecture & Design

> Python CLI alarm clock. No web UI, no DB. File-backed persistence.
> This doc: requirements → HLD → LLD → workflow → **blockers & solutions**.
> Renders with Mermaid on GitHub / VSCode preview (`Cmd+Shift+V`).

---

## 1. Requirements (AI-refined)

### 1.1 Functional

| ID | Requirement | Priority |
|----|-------------|----------|
| F1 | One-shot alarm at absolute (`HH:MM`) or relative (`+30m`, `+1h30m`) | Must |
| F2 | Recurring alarm (daily, weekdays, specific weekdays `mon,wed`) | Must |
| F3 | List alarms: id, time, label, recurrence, status | Must |
| F4 | Enable / disable / delete by id | Must |
| F5 | Persist across restarts AND reboots | Must |
| F6 | Ring: native notification + sound; snooze / dismiss via control commands | Must |
| F7 | Optional label per alarm | Should |
| F8 | Countdown timer (`timer 5m`) foreground mode | Should |
| F9 | Configurable snooze duration | Should |
| F10 | Tone selection / config file | Could |

### 1.2 Non-functional

- **Portability**: macOS + Linux. Sound + notification via OS-native fallback chain.
- **No external services**: stdlib-only runtime; persistence = local file.
- **Resilience**: corrupt store, crash mid-ring, clock jumps must not break.
- **Accuracy**: fire within ±1s of wall-clock target.
- **Battery**: no busy poll — event-driven sleep-until-next.
- **Testability**: clock/sound/notifier injectable → deterministic, no real `sleep`.

### 1.3 Out of scope

Web UI, React, database, network sync, calendar integration.

### 1.4 Key design decisions

| Decision | Choice | Why |
|----------|--------|-----|
| Persistence | JSON at `~/.config/cli-alarm/alarms.json` | Human-readable, no DB |
| Scheduling — primary | **OS-native**: `launchd` (mac) / `systemd --user` timer (linux) | Survives reboot, can wake machine |
| Scheduling — fallback | Custom `alarmd` daemon, **event-driven** (sleep-until-next) | When no launchd/systemd; not busy poll |
| Ring interaction | Daemon fires → **notification + sound**; user runs `alarm snooze/dismiss` | Detached daemon has **no TTY** — cannot read keypress |
| Wake from sleep | `pmset schedule wake` (mac) before next alarm | Else laptop-asleep = no ring |
| Time semantics | **Wall-clock**: store `at`+`recur`, recompute `next_fire` each cycle | DST/tz-travel safe |
| Concurrency | `flock` on store for read-modify-write | Prevent lost updates |
| Sound | arg-list subprocess `afplay`→`paplay`/`aplay`→bell; track PID, kill on dismiss | No shell injection; stoppable |
| Packaging | `pyproject.toml`, console entry `alarm` | `pipx install` friendly |

---

## 2. High-Level Design (HLD)

### 2.1 Component diagram

```mermaid
graph TD
    U[Terminal user]
    subgraph CLI["alarm CLI (short-lived)"]
        ARG[Arg parser]
        SVC[AlarmService]
    end
    subgraph Core
        REPO[StoreRepository + flock]
        STORE[(alarms.json)]
        CFG[(config.json)]
        LOG[(alarmd.log)]
    end
    subgraph Sched["Scheduler tier"]
        OSN[launchd / systemd timer\nPRIMARY]
        DMN[alarmd daemon\nFALLBACK, event-driven]
    end
    subgraph Ring["Ringer (injectable backends)"]
        NOTIF[Notifier: osascript / notify-send]
        SND[Sound: afplay / paplay / bell]
        WAKE[pmset wake scheduler]
    end

    U -->|set/list/rm/snooze/dismiss| ARG --> SVC --> REPO <--> STORE
    SVC --> CFG
    SVC -.->|SIGHUP reload| DMN
    OSN --> SVC
    DMN --> REPO
    DMN --> NOTIF & SND
    DMN --> WAKE
    DMN --> LOG
    NOTIF --> U
    SND --> U
```

### 2.2 Responsibility split

| Component | Owns | Does NOT |
|-----------|------|----------|
| CLI | Parse, validate, mutate store, send snooze/dismiss | Never rings, never polls |
| AlarmService | Validation, id gen, recurrence, catch-up policy | No I/O details |
| StoreRepository | `flock` + atomic write, schema migration | No business rules |
| Scheduler (os/daemon) | Compute next, sleep-until-due, trigger ring, wake-schedule | No store mutation except state transition |
| Ringer | Notification + sound (injectable), track/kill sound PID | No persistence, no stdin read |

### 2.3 Ring interaction — TTY problem solved

Detached daemon has **no controlling terminal** → cannot read `[s]/[d]` keypress.
So ringing is decoupled from dismissing:

```mermaid
sequenceDiagram
    participant D as alarmd
    participant S as alarms.json
    participant N as Notifier+Sound
    participant U as User
    participant C as alarm CLI

    D->>S: alarm due -> set state=RINGING (persist FIRST, idempotent)
    D->>N: notify + loop sound (track PID)
    N-->>U: 🔔 banner + sound
    U->>C: alarm snooze 3   (or dismiss 3)
    C->>S: set snooze_until / state=DISMISSED
    C->>D: SIGHUP
    D->>S: read state change
    D->>N: kill sound PID
    D->>S: reschedule (recur -> next_fire) / disable (once)
```

### 2.4 Process model — set flow

```mermaid
sequenceDiagram
    participant U as User
    participant CLI as alarm CLI
    participant S as alarms.json
    participant Sch as Scheduler

    U->>CLI: alarm set 07:30 --repeat weekdays "wake"
    CLI->>S: flock + append + atomic write
    CLI->>Sch: ensure up (launchd plist / autostart daemon) + SIGHUP
    CLI->>Sch: pmset schedule wake (next_fire)  [mac]
    CLI-->>U: "Alarm #3 set, next fire Wed 07:30"
```

---

## 3. Low-Level Design (LLD)

### 3.1 Module layout

```
cli_alarm/
├── pyproject.toml
├── README.md
├── DESIGN.md
└── src/cli_alarm/
    ├── cli.py            # argparse, subcommands -> service
    ├── service.py        # AlarmService: validate, recurrence, catch-up
    ├── models.py         # Alarm, Recurrence, State dataclasses + serde
    ├── repository.py     # StoreRepository: flock + atomic JSON, migration
    ├── daemon.py         # alarmd: event-driven loop, signals, pidfile lock
    ├── scheduler.py      # OS-native: launchd/systemd plist + pmset wake
    ├── ringer.py         # Notifier + Sound backends (injectable), PID kill
    ├── backends.py       # Clock, SoundBackend, Notifier interfaces + impls
    ├── timefmt.py        # parse HH:MM / +dur / weekday list; humanize
    ├── config.py         # config.json: defaults (snooze, tone, backend)
    └── paths.py          # XDG config dir, pidfile, logfile
```

### 3.2 Data model

```mermaid
classDiagram
    class Alarm {
        +str id
        +str label
        +str at            // "HH:MM" — authoritative
        +Recurrence recur
        +bool enabled
        +State state       // IDLE|RINGING|DISMISSED
        +datetime next_fire   // DERIVED cache, recomputed on load
        +datetime snooze_until // transient, separate from recur
        +int sound_pid     // runtime, for kill-on-dismiss
        +compute_next(now) datetime
    }
    class Recurrence {
        +Kind kind         // ONCE|DAILY|WEEKDAYS|CUSTOM
        +set~int~ days     // 0=Mon..6=Sun
        +matches(date) bool
    }
    Alarm --> Recurrence
```

**Source of truth**: `at` + `recur` authoritative. `next_fire` is a recomputed cache (fixes drift). `snooze_until` is transient, overrides `next_fire` only while set (fixes snooze-vs-recurrence collision).

**Store schema** (`alarms.json`):

```json
{
  "version": 2,
  "alarms": [
    {
      "id": "a3f9", "label": "wake", "at": "07:30",
      "recur": { "kind": "WEEKDAYS", "days": [] },
      "enabled": true, "state": "IDLE",
      "snooze_until": null
    }
  ]
}
```
`next_fire`/`sound_pid` are runtime — not persisted (recomputed/transient).

### 3.3 CLI surface

```
alarm set <TIME> [--label L] [--repeat daily|weekdays|mon,wed] [--snooze N]
alarm timer <DURATION> [--label L]        # foreground one-shot, blocks, reads TTY
alarm list [--all]
alarm enable <ID> | disable <ID> | rm <ID>
alarm snooze <ID> [N] | dismiss <ID>      # control commands (TTY-free ring)
alarm daemon start|stop|status
alarm install | uninstall                 # launchd/systemd registration
alarm next
```

TIME = `HH:MM` | `+<dur>` (`\d+(h|m|s)` chained). Weekday list = `mon,tue,...` → {0..6}.

### 3.4 Event-driven scheduler (fixes busy poll)

```python
def loop():
    while not stopped:
        store = repo.load()                      # flock read
        store = service.apply_catch_up(store, clock.now())   # overdue policy
        due = [a for a in store.active() if a.fire_at() <= clock.now()]
        for a in due:
            ring(a, store)                       # non-blocking: spawn sound, store pid
        nxt = service.soonest_future(store)      # min next_fire / snooze_until
        timeout = max(0, (nxt - clock.now()).total_seconds()) if nxt else 3600
        wait_signal_or(timeout)                  # wakes on SIGHUP or timeout — no busy poll
```

`wait_signal_or` = `signal.sigtimedwait` / self-pipe. CPU idle between alarms.

### 3.5 Catch-up policy (fixes overdue storm on wake)

```mermaid
flowchart TD
    A[alarm overdue by D] --> B{D <= grace 120s?}
    B -->|yes| C[fire once now]
    B -->|no, recurring| D[skip stale, reschedule to next future occurrence]
    B -->|no, once| E[fire once - missed alarm still matters - then disable]
    C --> F[reschedule / disable]
    D --> F
    E --> F
```

Collapse multiple overdue of same alarm → one ring. Never machine-gun on wake.

### 3.6 Ringer (fixes blocking + stuck sound + injection)

```python
class Ringer:
    def __init__(self, notifier: Notifier, sound: SoundBackend): ...
    def ring(self, alarm) -> int:        # returns sound pid, NON-blocking
        self.notifier.notify(alarm.label)
        return self.sound.play_loop(alarm.tone)   # subprocess, args list, no shell
    def stop(self, pid): self.sound.kill(pid)
```

- Sound: `subprocess.Popen([backend, tone])` — **never `shell=True`**; validate `tone` path exists. Loop via re-spawn; kill PID on dismiss.
- Notifier chain: `osascript display notification` → `notify-send` → ASCII banner (covers headless/SSH).
- Non-blocking → loop keeps serving other due alarms.

### 3.7 Repository (fixes lost-update + corruption)

```python
def save(store):
    with flock(lockpath):                # exclusive — serialize writers
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(store, indent=2))
        tmp.replace(path)                # atomic rename
def load():
    with flock(lockpath, shared=True):
        try: return migrate(json.loads(path.read_text()))
        except (JSONDecodeError, OSError):
            backup_corrupt(path); return empty_store()   # never crash
```

### 3.8 Crash idempotency (fixes re-ring / lost)

State persisted **before** ringing. On daemon restart:
- `state==RINGING` → resume ring (alarm still owed).
- `state==DISMISSED` + recurring → reschedule, set `IDLE`.
- Mark-fired is the state transition, written under `flock` → exactly-once.

### 3.9 Daemon lifecycle (fixes double daemon)

- Pidfile `~/.config/cli-alarm/alarmd.pid` held with `flock`; second `start` sees lock → refuse.
- `SIGHUP` → reload (optimization; loop also reloads each wake → SIGHUP loss ≠ correctness bug).
- `SIGTERM` → kill active sound, remove pid, exit.
- Logs to `alarmd.log`; `daemon status` = pid alive + tail + next alarm.

### 3.10 OS-native scheduler (fixes reboot + sleep)

| OS | Mechanism |
|----|-----------|
| macOS | `launchd` LaunchAgent plist (`~/Library/LaunchAgents`) → restart on login/reboot; `pmset schedule wake <next_fire>` to wake box |
| Linux | `systemd --user` timer unit → restart on boot; (wake-from-suspend via `rtcwake` if permitted) |

`alarm install` writes the plist/unit. Custom daemon = fallback when neither available.

### 3.11 Error handling

| Case | Behavior |
|------|----------|
| Corrupt JSON | Backup `.bak`, fresh store, warn |
| Bad time arg | Reject + grammar hint, exit 2 |
| No sound backend | Fall to terminal bell + banner |
| No notifier (headless) | ASCII banner to log + any TTY |
| Clock jumped (NTP/travel) | Recompute next_fire from wall-clock `at` on wake |
| Unknown id | Exit 1 |
| pmset/launchd unavailable | Degrade to daemon-only, warn once |

---

## 4. Blockers & Solutions (consolidated)

🔴 critical (changes arch) · 🟠 major (correctness) · 🟡 minor

| # | Sev | Blocker | Root cause | Solution | Where |
|---|-----|---------|-----------|----------|-------|
| 1 | 🔴 | Snooze/dismiss impossible | Detached daemon has no TTY to read keypress | Notification + `alarm snooze/dismiss` control commands | §2.3, 3.3 |
| 2 | 🔴 | No ring when laptop asleep / after reboot | Hand daemon dies on reboot, can't wake box | launchd/systemd primary + `pmset schedule wake` | §1.4, 3.10 |
| 3 | 🔴 | 2nd alarm starved; sound never stops | `ring()` blocks loop; no sound PID tracked | Non-blocking ring; track+kill sound PID | §3.6 |
| 4 | 🔴 | Busy 1s poll drains battery | Fixed-interval poll | Event-driven sleep-until-next, wake on SIGHUP | §3.4 |
| 5 | 🟠 | Overdue storm on wake (machine-gun / stale fire) | Naive loop fires all overdue at once | Grace-window + catch-up: collapse, reschedule | §3.5 |
| 6 | 🟠 | Re-ring or lost alarm on crash mid-ring | No idempotency | Persist RINGING state before ring; resume on restart | §3.8 |
| 7 | 🟠 | Lost update (concurrent writers) | Atomic rename guards file, not read-modify-write | `flock` around RMW | §3.7 |
| 8 | 🟠 | `next_fire` drifts from `at`/`recur` | Two sources of truth | `at`+`recur` authoritative; next_fire = recomputed cache | §3.2 |
| 9 | 🟠 | DST / tz-travel mis-fire | Stored absolute instant | Wall-clock semantics; recompute from `at` | §1.4, 3.11 |
| 10 | 🟠 | Snooze vs recurrence collision | snooze reused next_fire field | Separate transient `snooze_until` | §3.2 |
| 11 | 🟠 | Sound subprocess injection | shell + unsanitized tone path | arg-list Popen, no shell, validate path | §3.6 |
| 12 | 🟠 | Double daemon → double ring | No singleton guard | Pidfile `flock`, refuse 2nd start | §3.9 |
| 13 | 🟡 | Daemon dies silently | No log | `alarmd.log` + `daemon status` tail | §3.9 |
| 14 | 🟡 | No native notification | Only ASCII banner | osascript/notify-send chain | §3.6 |
| 15 | 🟡 | Untestable rings | Hardcoded clock/sound | Inject Clock/SoundBackend/Notifier | §3.1, 4.1(test) |
| 16 | 🟡 | No config / first-run | — | `config.json`; repo creates dir+file on load | §3.1, 3.7 |

---

## 5. Implementation Plan / Workflow

```mermaid
graph LR
    M1[M1 models+timefmt+recurrence] --> M2[M2 repo flock+atomic+migrate]
    M2 --> M3[M3 service+CLI set/list/rm]
    M3 --> M4[M4 backends DI: Clock/Sound/Notifier]
    M4 --> M5[M5 ringer non-block + PID kill]
    M5 --> M6[M6 daemon event-loop + signals + pidlock]
    M6 --> M7[M7 catch-up + snooze + idempotency]
    M7 --> M8[M8 OS-native install + pmset wake]
    M8 --> M9[M9 packaging + README + e2e]
```

| M | Deliverable | Done when |
|---|-------------|-----------|
| M1 | models, timefmt | parse + compute_next unit-tested (frozen clock) |
| M2 | repository | atomic write + corrupt-recover + flock tested |
| M3 | service, cli | set/list/enable/disable/rm work |
| M4 | backends | injectable Clock/Sound/Notifier, fakes for test |
| M5 | ringer | non-blocking, PID kill verified |
| M6 | daemon | event-driven, ±1s, sleep-until-next, single instance |
| M7 | catch-up/snooze | overdue collapse + snooze + crash-resume tested |
| M8 | scheduler | launchd/systemd install, pmset wake (mac) |
| M9 | packaging | `pipx install .` → end-to-end alarm fires |

### 5.1 Testing strategy

- **Unit**: timefmt, compute_next, recurrence (DST, week-wrap), catch-up policy — all via injected `Clock`, zero real sleep.
- **Repo**: atomic write under simulated crash; flock contention; v1→v2 migration.
- **Ringer**: fake Sound/Notifier assert called; PID-kill on dismiss.
- **Integration**: daemon subprocess + near-future alarm + fake backends → assert fire within window; crash mid-ring → resume; overdue batch → single ring.

---

## 6. Risks & Tradeoffs

| Risk | Mitigation |
|------|-----------|
| OS-native scheduling adds platform code | Custom daemon fallback; `install` optional |
| `pmset`/`rtcwake` need perms | Degrade to daemon, warn; document limitation |
| JSON full-rewrite per mutation | Fine at alarm-clock scale (10s of entries) |
| Notification suppressed (Focus/DND) | Sound still fires; documented |

## 7. Alternative considered: foreground-only

No daemon — `alarm set` blocks until ring, reads TTY for snooze. Simpler, but dies on shell close, single alarm only. **Kept as `timer` subcommand** for quick one-shots where a live TTY exists.

---

## 8. Solution Deep-Dive — concrete fix per blocker

Worked solution for every row in §4. Code is reference-grade pseudocode (real stdlib calls).

### 8.1 🔴 #1 — TTY-free snooze/dismiss

Daemon never reads stdin. CLI writes intent into store; daemon reacts.

```python
# cli.py
def cmd_snooze(id, minutes=None):
    with repo.txn() as store:                      # flock RMW
        a = store.get(id)
        a.snooze_until = clock.now() + timedelta(minutes=minutes or cfg.snooze_min)
        a.state = "IDLE"                            # stop current ring
    daemon.signal(SIGHUP)                           # nudge; loop also self-reloads

def cmd_dismiss(id):
    with repo.txn() as store:
        store.get(id).state = "DISMISSED"
    daemon.signal(SIGHUP)
```

Daemon on wake sees `state` change → kills sound, reschedules. No keypress ever needed.
UX nicety: notification body shows `run: alarm snooze 3`.

### 8.2 🔴 #2 — wake from sleep + survive reboot

Two layers. (a) register a restart-on-boot agent, (b) schedule a hardware wake just before each alarm.

```python
# scheduler.py  (macOS)
def schedule_wake(next_fire):
    # wake box 30s early so daemon is alive when alarm is due
    t = (next_fire - timedelta(seconds=30)).strftime("%m/%d/%y %H:%M:%S")
    run(["pmset", "schedule", "wake", t])          # arg list, no shell

def install_launchd():
    plist = LAUNCHD_TEMPLATE.format(prog=which("alarm"))
    (LA_DIR / "co.cli-alarm.daemon.plist").write_text(plist)
    run(["launchctl", "load", str(path)])          # RunAtLoad + KeepAlive
```

Linux: `systemd --user` service (`Restart=always`, `WantedBy=default.target`) + optional `rtcwake -m no -t <epoch>` for suspend wake. Reschedule wake on every store mutation and after each fire.

### 8.3 🔴 #3 — non-blocking ring + stoppable sound

```python
# ringer.py
def ring(self, alarm):
    self.notifier.notify(alarm.label or "Alarm")
    proc = subprocess.Popen([self.sound.bin, self.sound.tone])   # no shell, no block
    alarm.sound_pid = proc.pid                       # runtime field
    return proc.pid                                  # loop continues immediately

def stop(self, alarm):
    if alarm.sound_pid:
        try: os.kill(alarm.sound_pid, SIGTERM)
        except ProcessLookupError: pass
        alarm.sound_pid = None
```

Sound loops by re-spawn on child exit (track in a small `{id: proc}` map in daemon). Loop never parks on a ring → alarm B fires while A rings.

### 8.4 🔴 #4 — event-driven, no busy poll

```python
# daemon.py
import signal, select, os
r, w = os.pipe()                                     # self-pipe
signal.set_wakeup_fd(w)

def loop():
    while not stopped:
        store = repo.load()
        service.apply_catch_up(store, clock.now())
        for a in store.due(clock.now()):
            ringer.ring(a); a.state = "RINGING"; repo.save(store)
        nxt = service.soonest(store)                 # min(next_fire, snooze_until)
        timeout = (nxt - clock.now()).total_seconds() if nxt else 3600
        select.select([r], [], [], max(0, timeout))  # sleeps until due OR signal
        os.read(r, 1024) if ready else None          # drain
```

CPU fully idle between alarms; SIGHUP writes the pipe → instant wake on store change.

### 8.5 🟠 #5 — overdue storm / catch-up

```python
# service.py
GRACE = timedelta(seconds=120)
def apply_catch_up(store, now):
    for a in store.active():
        fire = a.fire_at()
        if fire > now: continue
        overdue = now - fire
        if overdue <= GRACE:
            mark_due(a)                              # fire once, on time enough
        elif a.recur.kind == "ONCE":
            mark_due(a)                              # missed one-shot still matters
        else:
            a.next_fire = a.compute_next(now)        # skip stale, jump to next future
    # de-dup: each alarm yields at most ONE due event per wake -> no machine-gun
```

### 8.6 🟠 #6 — crash idempotency

State is the commit point, written under flock *before* sound starts.

```python
# on fire
a.state = "RINGING"; repo.save(store)   # durable BEFORE ring
ringer.ring(a)

# on daemon startup
for a in store.alarms:
    if a.state == "RINGING":   ringer.ring(a)              # resume — still owed
    elif a.state == "DISMISSED":
        a.state = "IDLE"
        a.next_fire = a.compute_next(now) if a.recur.kind != "ONCE" else None
        a.enabled = a.recur.kind != "ONCE"
```

Exactly-once: a second fire can't happen while `state==RINGING`; dismiss is the only exit.

### 8.7 🟠 #7 — lost-update via flock

```python
# repository.py
@contextmanager
def txn():                                # read-modify-write under exclusive lock
    f = open(lockpath, "w")
    fcntl.flock(f, fcntl.LOCK_EX)         # blocks concurrent writers
    try:
        store = _read()
        yield store
        _atomic_write(store)
    finally:
        fcntl.flock(f, fcntl.LOCK_UN); f.close()
```

Both CLI mutations and daemon state-writes go through `txn()` → no lost alarm.

### 8.8 🟠 #8 — single source of truth

`next_fire` never trusted from disk. Recompute on every load:

```python
def migrate_and_hydrate(raw, now):
    store = parse(raw)                    # only at + recur + state persisted
    for a in store.alarms:
        a.next_fire = a.compute_next(now) # derived, fresh — cannot drift
    return store
```

### 8.9 🟠 #9 — wall-clock / DST

Store local `"07:30"`, never an absolute UTC instant. `compute_next` builds a *naive local* datetime each cycle:

```python
def compute_next(self, now):
    hh, mm = map(int, self.at.split(":"))
    cand = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    while cand <= now or not self.recur.matches(cand.date()):
        cand += timedelta(days=1)
    return cand            # 07:30 means 07:30 wall-clock, before AND after DST
```

No tz math → DST shift and travel both "just work" for a wall-clock alarm.

### 8.10 🟠 #10 — snooze vs recurrence

Separate field; `fire_at` prefers snooze, then falls back to recurrence:

```python
def fire_at(self):
    return self.snooze_until or self.next_fire
# on dismiss/fire of a snooze: clear it, recurrence resumes untouched
def clear_snooze(self): self.snooze_until = None
```

Daily alarm snoozed at 07:31 → rings 07:40; tomorrow's 07:30 still computed from `recur`, unaffected.

### 8.11 🟠 #11 — no shell injection

```python
subprocess.Popen([bin, tone])            # NEVER f"{bin} {tone}" with shell=True
assert Path(tone).is_file()              # validate before play
ALLOWED_BINS = {"afplay", "paplay", "aplay"}   # whitelist resolved backend
```

Tone path from config is validated; backend is from a fixed set, not user string.

### 8.12 🟠 #12 — single daemon

```python
# daemon.py start
lock = open(pidfile, "w")
try:
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)   # non-blocking
except BlockingIOError:
    die("alarmd already running")        # 2nd start refused
lock.write(str(os.getpid())); lock.flush()
# lock auto-released on process exit -> stale pidfile harmless
```

### 8.13 🟡 #13 — daemon observability

```python
logging.basicConfig(filename=paths.LOG, level=INFO,
                    format="%(asctime)s %(levelname)s %(message)s")
# status command
def cmd_status():
    alive = pid_alive(read_pid())
    print("running" if alive else "stopped")
    print(tail(paths.LOG, 10)); print("next:", service.soonest(load()))
```

### 8.14 🟡 #14 — native notification chain

```python
def notify(self, msg):
    if mac:   run(["osascript","-e",f'display notification "{esc(msg)}" with title "Alarm"'])
    elif which("notify-send"): run(["notify-send","Alarm",msg])
    else:     sys.stderr.write(banner(msg))          # headless/SSH fallback
```

`esc()` escapes quotes for the osascript literal (still arg-list, no shell).

### 8.15 🟡 #15 — DI for testability

```python
# backends.py — protocols
class Clock(Protocol):        def now(self)->datetime: ...
class SoundBackend(Protocol): def play_loop(self,tone)->int; def kill(self,pid): ...
class Notifier(Protocol):     def notify(self,msg): ...

# real: SystemClock, AfplaySound, OsaNotifier
# test: FrozenClock(t), FakeSound(records calls), FakeNotifier
daemon = Daemon(clock=FrozenClock(t0), ringer=Ringer(FakeNotifier(), FakeSound()))
```

Every time/sound/notify call goes through an injected seam → tests are deterministic, zero real sleep, zero audio.

### 8.16 🟡 #16 — config + first-run

```python
# config.py
DEFAULTS = {"snooze_min": 9, "tone": "/System/Library/Sounds/Glass.aiff",
            "sound_backend": "auto"}
def load_config():
    paths.CONFIG_DIR.mkdir(parents=True, exist_ok=True)   # first-run creates dir
    if not CFG.exists(): CFG.write_text(json.dumps(DEFAULTS, indent=2))
    return {**DEFAULTS, **json.loads(CFG.read_text())}     # forward-compatible merge
```

Repository `load()` likewise creates `alarms.json` as empty store on first run.

---

**All 16 blockers now have a concrete, implementation-ready solution.** Ready to code M1.
