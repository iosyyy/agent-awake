"""Command line. The `hook` path imports as little as possible: it runs on every tool call."""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import asdict, replace

from . import (
    __version__,
    activity,
    agents,
    clock,
    config,
    core,
    engine,
    history,
    hooks,
    leases,
    lid,
    lid_guard,
    paths,
    power,
    procs,
    timer,
)
from .log import log


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agent-awake",
        description="Keep a Mac awake while Claude Code or Codex is working, and let it sleep afterwards.",
    )
    parser.add_argument("--version", action="version", version=f"agent-awake {__version__}")
    sub = parser.add_subparsers(dest="cmd", required=True, metavar="command")

    install = sub.add_parser("install", help="install the hooks and the watchdog (safe to repeat)")
    install.add_argument(
        "--agent",
        action="append",
        choices=list(agents.AGENTS),
        metavar="NAME",
        help="only this agent; repeat it for more (default: every agent found). Names: " + ", ".join(agents.AGENTS),
    )
    install.add_argument(
        "--replace-other-copy", action="store_true", help="take the place of the hooks of an older copy (backed up)"
    )
    install.add_argument("--dry-run", action="store_true", help="show what would change and write nothing")

    uninstall = sub.add_parser("uninstall", help="remove everything `install` added")
    uninstall.add_argument(
        "--agent",
        action="append",
        choices=list(agents.AGENTS),
        metavar="NAME",
        help="only take the hooks out of this agent and keep the rest; repeat it for more",
    )
    uninstall.add_argument("--dry-run", action="store_true", help="show what would change and write nothing")

    status = sub.add_parser("status", help="running session, working agents, problems")
    status.add_argument("--json", action="store_true", help="machine-readable output")

    setting = sub.add_parser("config", help="show the settings, change one (config wait_minutes 15), or: config reset")
    setting.add_argument("key", nargs="?")
    setting.add_argument("value", nargs="?")

    until = sub.add_parser("timer", help="stay awake for a while without an agent: timer 45m, 4h, 17:30, off")
    until.add_argument("length", nargs="?")

    past = sub.add_parser("history", help="what kept the Mac awake during the last days")
    past.add_argument("--json", action="store_true", help="machine-readable output")

    audit = sub.add_parser("audit", help="did the Mac sleep right after agent-awake changed a session?")
    audit.add_argument("--since", help='"YYYY-MM-DD HH:MM:SS" (default: today)')

    guard = sub.add_parser("lid-guard", help="stay awake when a display comes or goes while the lid is shut (root)")
    guard.add_argument("action", nargs="?", choices=("show", "allow", "remove"), default="show")
    guard.add_argument("--prompt", default="", help="the text in macOS's password window")

    sub.add_parser("sweep", help="one clean-up pass, as the watchdog does it")
    sub.add_parser("watch", help="the watchdog loop (started by launchd)")
    hook = sub.add_parser("hook", help="called by the agents; payload on stdin")
    hook.add_argument("--agent", required=True, choices=list(agents.AGENTS))
    hook.add_argument("event", nargs="?")
    return parser


def status_report() -> dict:
    settings = config.load()
    state = engine.State.load()
    now, table = clock.mono(), procs.process_table()
    found = leases.read_leases()
    live = [x for x in found if leases.lease_is_live(x, now, state.boot, table)]
    for lease in live:
        if activity.was_answered(lease, table):
            lease.waiting = ""
    state.wait_until = state.wait_until if settings.wait_minutes and state.wait_until > now else 0.0
    held_back = state.held_back[0] if engine.reasons_to_stay_awake(state, settings, live)[1] else ""
    charge = power.battery() if held_back == power.BATTERY else None
    return {
        "version": __version__,
        "home": str(paths.home()),
        "closed_lid_problem": state.lid_problem if settings.closed_lid else "",
        "lid_guard": lid_guard.installed(),
        "settings": asdict(settings),
        "wait_remaining": int(state.wait_until - now) if state.wait_until else None,
        "problem": state.problem or None,
        "session_remaining": core.current().remaining() or None,
        "held_back": held_back,
        "battery_percent": charge.percent if charge else None,
        "timer": next(
            (
                {"remaining": int(x.until - now), "length": int(x.length), "ends_at": int(time.time() + x.until - now)}
                for x in found
                if x.until and leases.lease_is_live(x, now, state.boot, table)
            ),
            None,
        ),
        "leases": [
            {
                "name": lease.path.stem,
                "agent": lease.agent,
                "title": agents.title(lease.agent),
                "folder": lease.folder,
                "pid": lease.pid,
                "idle_seconds": max(0, int(now - lease.touched)),
                "live": leases.lease_is_live(lease, now, state.boot, table),
                "background_tasks": len(lease.tasks),
                "turn_ended": lease.stopped,
                "working_seconds": max(0, int(now - lease.began)) if lease.began > 0 else 0,
                "waiting": lease.waiting,
                "waiting_seconds": max(0, int(now - lease.waiting_since)) if lease.waiting else 0,
                "doing": lease.doing,
            }
            for lease in found
            if not lease.until
        ],
    }


def print_history(as_json: bool) -> int:
    record = history.report(engine.State.load())
    spans = [
        {
            "agent": name,
            "title": "Timer" if name == timer.AGENT else agents.title(name),
            "start": int(start),
            "end": int(end),
            "going_on": record["working"].get(name) == i,
        }
        for i, (name, start, end) in enumerate(record["spans"])
    ]
    sleeps = [{"start": int(a), "end": int(b), "cause": c} for a, b, c in record["sleeps"]]
    if as_json:
        print(json.dumps({"spans": spans, "sleeps": sleeps}))
        return 0
    if not spans:
        print("nothing yet")
    for span in spans:
        until = time.strftime("%H:%M", time.localtime(span["end"]))
        print(f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(span['start']))} to {until}  {span['title']}")
    for sleep in sleeps:
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(sleep["start"]))
        why = sleep["cause"] or "cause not known yet"
        print(f"{when}  the Mac slept {(sleep['end'] - sleep['start'] + 59) // 60} min while an agent worked ({why})")
    return 0


HELD_BACK = {
    power.BATTERY: "battery low; connect the charger to continue",
    power.HEAT: "too hot; continues when the Mac has cooled down",
    power.UNPLUGGED: "not on power, and only_while_charging is on",
}


def describe_timer(running: dict | None) -> str:
    if running is None:
        return "no timer"
    left = running["remaining"] // 60
    return f"{left // 60} h {left % 60} min left, until {time.strftime('%H:%M', time.localtime(running['ends_at']))}"


def change_timer(length: str | None) -> int:
    from . import installer

    try:
        if length == "off":
            timer.stop()
        elif length is not None:
            seconds = timer.parse(length)
            if seconds > engine.SESSION_SECONDS and not installer.launchd_loaded():
                print("agent-awake: more than an hour needs the watchdog; run `install` first", file=sys.stderr)
                return 1
            timer.start(seconds)
            settings = config.load()
            if not settings.enabled:  # the user wants the Mac awake: that is what the switch is for
                settings.enabled = True
                config.save(settings)
                print("turned agent-awake on again")
    except ValueError as exc:
        print(f"agent-awake: {exc}", file=sys.stderr)
        return 2
    except engine.LockBusy:
        print("agent-awake: busy, nothing changed; try again", file=sys.stderr)
        return 1
    if length is not None:
        engine.reconcile(core.current(), new_settings=True)
    report = status_report()
    print(describe_timer(report["timer"]))
    if report["held_back"]:
        print(f"STOPPED: {HELD_BACK[report['held_back']]}")
    return 0


def describe_session(report: dict) -> str:
    remaining = report["session_remaining"]
    if remaining is None:
        return "none; the Mac may sleep"
    return f"{remaining // 60} min {remaining % 60} s left; renewed while there is a reason"


def print_status(as_json: bool) -> int:
    from . import installer

    report = status_report()
    report["installed"] = {"watchdog": installer.launchd_loaded()}
    report["agents"] = installer.describe_agents()
    if as_json:
        print(json.dumps(report, indent=2))
        return 0
    lid = "yes" if report["settings"]["closed_lid"] else "no (idle sleep only)"
    if not report["settings"]["enabled"]:
        print("OFF:         agents do not keep the Mac awake; turn it on with: agent-awake config enabled true")
    print(f"closed lid:  {lid}")
    if report["lid_guard"] != "no":
        print(f"lid guard:   {GUARD[report['lid_guard']]}{', holds now' if lid_guard.holds() else ''}")
    print(f"display:     {'kept on' if report['settings']['keep_display_on'] else 'may turn off'}")
    for problem in filter(None, (report["problem"], report["closed_lid_problem"])):
        print(f"PROBLEM:     {problem}")
    print(f"session:     {describe_session(report)}")
    if report["held_back"]:
        print(f"STOPPED:     {HELD_BACK[report['held_back']]}")
    if report["timer"]:
        print(f"timer:       {describe_timer(report['timer'])}")
    if report["wait_remaining"]:
        print(f"waiting:     no agent works; the Mac may sleep in {report['wait_remaining'] // 60 + 1} min")
    watchdog = "running" if report["installed"]["watchdog"] else "not running"
    with_hooks = [agent["title"] for agent in report["agents"] if agent["installed"]]
    print(f"installed:   watchdog {watchdog}; hooks in {', '.join(with_hooks) or 'no agent'}")
    for agent in report["agents"]:
        if agent["waiting"]:
            print(f"TO DO:       {agent['step']} {agent['step_command']}".rstrip())
    if not report["leases"]:
        print("agents:      none working")
    for lease in report["leases"]:
        name = lease["name"] + (f" in {lease['folder']}" if lease["folder"] else "")
        extra = f", {lease['background_tasks']} background task(s)" if lease["background_tasks"] else ""
        extra += ", turn ended" if lease["turn_ended"] else ""
        state = "working" if lease["live"] else "stale"
        state = f"WAITS FOR YOUR {lease['waiting'].upper()}," if lease["live"] and lease["waiting"] else state
        print(f"agent:       {name} pid={lease['pid']} {state}, active {lease['idle_seconds']} s ago{extra}")
    return 0


GUARD = {
    "yes": "allowed",
    "no": "not allowed; to change that, run: agent-awake lid-guard allow",
    "broken": "allowed, but it does not run or is from another version; run: agent-awake lid-guard allow",
}


def change_guard(action: str, prompt: str) -> int:
    if action == "show":
        print(f"lid guard: {GUARD[lid_guard.installed()]}")
        print(f"\nThis is what an administrator allows. {lid_guard.PLIST}:\n\n{lid_guard.plist_text()}")
        print(f"{lid_guard.SCRIPT}, which runs as root:\n\n{lid_guard.script_text()}")
        return 0
    refusal = why_not_closed_lid() if action == "allow" else None
    if action == "allow" and not config.load().closed_lid:
        refusal = refusal or "it does nothing without closed_lid; first run: agent-awake config closed_lid true"
    if refusal:
        print(f"agent-awake: {refusal}", file=sys.stderr)
        return 1
    try:
        (lid_guard.allow if action == "allow" else lid_guard.remove)(prompt)
    except lid_guard.GuardError as exc:
        print(f"agent-awake: {exc}", file=sys.stderr)
        return 1
    print(f"lid guard: {GUARD[lid_guard.installed()]}")
    return 0


def why_not_closed_lid() -> str | None:
    from . import installer

    if lid.lid_closed() is None:
        return "this Mac has no lid"
    if not installer.launchd_loaded():
        return "closed_lid needs the watchdog, which turns the switch off again; run `install` first"
    return None if lid.can_connect() else "macOS does not let this user set the closed-lid switch"


def change_config(key: str | None, value: str | None) -> int:
    settings = config.load()
    if key is None:
        for name, current in asdict(settings).items():
            print(f"{name} = {config.shown(current)}")
        return 0
    if key == "reset" and value is None:
        return apply_config(config.Config(), "all settings are back to their defaults")
    if value is None:
        print("usage: agent-awake config <key> <value>, or: agent-awake config reset", file=sys.stderr)
        return 2
    try:
        parsed = config.parse(key, value)
    except ValueError as exc:
        print(f"agent-awake: {exc}", file=sys.stderr)
        return 2
    refusal = why_not_closed_lid() if key == "closed_lid" and parsed else None
    if refusal:
        print(f"agent-awake: {refusal}", file=sys.stderr)
        return 1
    return apply_config(replace(settings, **{key: parsed}), f"{key} = {config.shown(parsed)}")


def apply_config(new: config.Config, done: str) -> int:
    old = config.load()
    config.save(new)  # first: a hook that runs meanwhile already goes by it
    try:
        if (new.keep_display_on, new.closed_lid) != (old.keep_display_on, old.closed_lid):
            engine.end_session(core.current())  # only a new session follows these
        if old.enabled and not new.enabled:
            timer.stop()  # or it would go on where it was when the user turns agent-awake on again
    except engine.LockBusy:
        config.save(old)
        print("agent-awake: busy, nothing changed; try again", file=sys.stderr)
        return 1
    engine.reconcile(core.current(), new_settings=True)
    if new.closed_lid != old.closed_lid:
        paths.wake_watchdog()  # it looks after the switch every other second, but only once it knows
    print(done)
    return 0


def main(argv: list[str]) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd == "hook":
        try:
            started = clock.process_started()
            hooks.handle_hook(args.agent, hooks.read_payload(), core.current(), args.event, started)
        except Exception as exc:  # a hook must never break the agent
            log(f"hook failed: {exc!r}")
        return 0
    if args.cmd == "watch":
        from . import watchdog

        watchdog.watch()
        return 0
    if args.cmd == "sweep":
        print(f"{engine.reconcile(core.current())} reason(s) to stay awake")
        return 0
    if args.cmd == "status":
        return print_status(args.json)
    if args.cmd == "history":
        return print_history(args.json)
    if args.cmd == "config":
        return change_config(args.key, args.value)
    if args.cmd == "lid-guard":
        return change_guard(args.action, args.prompt)
    if args.cmd == "timer":
        return change_timer(args.length)
    if args.cmd == "audit":
        from . import audit

        return audit.main(args.since)

    from . import installer

    try:
        if args.cmd == "install":
            chosen = args.agent or []
            return installer.install(chosen, args.dry_run, args.replace_other_copy)
        if args.agent:
            return installer.uninstall_agents(args.agent, args.dry_run)
        return installer.uninstall(args.dry_run)
    except installer.InstallError as exc:
        print(f"agent-awake: {exc}", file=sys.stderr)
        return 1


def console_main() -> None:
    sys.exit(main(sys.argv[1:]))
