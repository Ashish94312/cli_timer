"""argparse entry point. Thin layer: parse -> AlarmService -> format.

Exit codes: 0 ok · 1 unknown id · 2 bad input/usage.
"""

from __future__ import annotations

import argparse
import os
import signal
import sys
from datetime import datetime

from . import __version__, timefmt
from .models import Alarm, RecurKind
from .service import AlarmService, NotFoundError, ServiceError


# ---- formatting ----
def _recur_label(alarm: Alarm) -> str:
    r = alarm.recur
    if r.kind == RecurKind.ONCE:
        return "once"
    if r.kind == RecurKind.DAILY:
        return "daily"
    if r.kind == RecurKind.WEEKDAYS:
        return "weekdays"
    names = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
    return ",".join(names[d] for d in sorted(r.days))


def _fmt_alarm(alarm: Alarm, now: datetime) -> str:
    status = "on " if alarm.enabled else "off"
    fire = alarm.fire_at()
    when = ""
    if alarm.enabled and fire:
        when = f"  (in {timefmt.humanize_delta(fire - now)})"
    label = f"  {alarm.label}" if alarm.label else ""
    return f"{alarm.id}  {alarm.at}  [{status}]  {_recur_label(alarm):<10}{label}{when}"


# ---- command handlers ----
def _cmd_set(svc: AlarmService, args) -> int:
    alarm = svc.create(args.time, repeat=args.repeat, label=args.label or "")
    fire = alarm.fire_at()
    extra = f", next fire {fire:%a %H:%M}" if fire else ""
    print(f"Alarm {alarm.id} set for {alarm.at} ({_recur_label(alarm)}){extra}")
    return 0


def _cmd_list(svc: AlarmService, args) -> int:
    alarms = svc.list()
    if not args.all:
        alarms = [a for a in alarms if a.enabled]
    if not alarms:
        print("No alarms.")
        return 0
    now = datetime.now()
    for a in alarms:
        print(_fmt_alarm(a, now))
    return 0


def _cmd_enable(svc: AlarmService, args) -> int:
    a = svc.set_enabled(args.id, True)
    print(f"Alarm {a.id} enabled")
    return 0


def _cmd_disable(svc: AlarmService, args) -> int:
    a = svc.set_enabled(args.id, False)
    print(f"Alarm {a.id} disabled")
    return 0


def _cmd_rm(svc: AlarmService, args) -> int:
    svc.remove(args.id)
    print(f"Alarm {args.id} removed")
    return 0


def _cmd_install(svc: AlarmService, args) -> int:
    from . import scheduler
    print(scheduler.install())
    return 0


def _cmd_uninstall(svc: AlarmService, args) -> int:
    from . import scheduler
    print(scheduler.uninstall())
    return 0


def _cmd_snooze(svc: AlarmService, args) -> int:
    a = svc.snooze(args.id, minutes=args.minutes)
    fire = a.fire_at()
    print(f"Alarm {a.id} snoozed until {fire:%H:%M}")
    return 0


def _cmd_dismiss(svc: AlarmService, args) -> int:
    a = svc.dismiss(args.id)
    print(f"Alarm {a.id} dismissed")
    return 0


def _cmd_daemon(svc: AlarmService, args) -> int:
    # Imported lazily: daemon pulls in signal/fcntl machinery not needed for
    # the common CLI commands.
    from . import daemon as dmn
    from . import paths

    if args.action == "start":
        return dmn.run_daemon(detach=not args.foreground)

    if args.action == "stop":
        pid = dmn.SingleInstanceLock.read_pid()
        if not dmn.pid_alive(pid):
            print("alarmd not running")
            return 0
        os.kill(pid, signal.SIGTERM)
        print(f"sent stop to alarmd (pid {pid})")
        return 0

    # status
    pid = dmn.SingleInstanceLock.read_pid()
    alive = dmn.pid_alive(pid)
    print(f"alarmd: {'running (pid %d)' % pid if alive else 'stopped'}")
    nxt = svc.next_alarm()
    if nxt:
        fire = nxt.fire_at()
        print(f"next: {nxt.id} {nxt.at} {fire:%a %H:%M} "
              f"(in {timefmt.humanize_delta(fire - datetime.now())})")
    else:
        print("next: none")
    logp = paths.log_path()
    if logp.exists():
        tail = logp.read_text().splitlines()[-5:]
        if tail:
            print("--- log ---")
            for line in tail:
                print(line)
    return 0


def _cmd_next(svc: AlarmService, args) -> int:
    a = svc.next_alarm()
    if a is None:
        print("No upcoming alarms.")
        return 0
    fire = a.fire_at()
    print(f"{a.id}  {a.at}  {fire:%a %H:%M}  (in {timefmt.humanize_delta(fire - datetime.now())})")
    return 0


# ---- parser ----
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="alarm", description="CLI alarm clock.")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("set", help="set an alarm")
    s.add_argument("time", help="HH:MM (24h) or +DUR (e.g. +30m, +1h30m)")
    s.add_argument("--label", "-l", help="optional label")
    s.add_argument("--repeat", "-r",
                   help="daily | weekdays | comma list (mon,wed,fri)")
    s.set_defaults(func=_cmd_set)

    ls = sub.add_parser("list", help="list alarms")
    ls.add_argument("--all", "-a", action="store_true", help="include disabled")
    ls.set_defaults(func=_cmd_list)

    en = sub.add_parser("enable", help="enable an alarm")
    en.add_argument("id")
    en.set_defaults(func=_cmd_enable)

    di = sub.add_parser("disable", help="disable an alarm")
    di.add_argument("id")
    di.set_defaults(func=_cmd_disable)

    rm = sub.add_parser("rm", help="delete an alarm")
    rm.add_argument("id")
    rm.set_defaults(func=_cmd_rm)

    sz = sub.add_parser("snooze", help="re-arm a ringing alarm")
    sz.add_argument("id")
    sz.add_argument("minutes", nargs="?", type=int, default=None,
                    help="snooze minutes (default from config)")
    sz.set_defaults(func=_cmd_snooze)

    ds = sub.add_parser("dismiss", help="acknowledge a ringing alarm")
    ds.add_argument("id")
    ds.set_defaults(func=_cmd_dismiss)

    nx = sub.add_parser("next", help="show soonest upcoming alarm")
    nx.set_defaults(func=_cmd_next)

    dm = sub.add_parser("daemon", help="control the background scheduler")
    dm.add_argument("action", choices=["start", "stop", "status"])
    dm.add_argument("--foreground", "-f", action="store_true",
                    help="run in foreground (do not detach)")
    dm.set_defaults(func=_cmd_daemon)

    ins = sub.add_parser("install",
                         help="register daemon to start on login/reboot")
    ins.set_defaults(func=_cmd_install)

    uns = sub.add_parser("uninstall", help="remove the boot registration")
    uns.set_defaults(func=_cmd_uninstall)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    svc = AlarmService()
    try:
        return args.func(svc, args)
    except NotFoundError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    except ServiceError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
