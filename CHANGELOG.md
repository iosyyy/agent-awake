# Changelog

All notable changes to this project. Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/);
versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

The first public version, 0.1.0.

### Added

- Hooks for Claude Code and Codex that keep the Mac awake while at least one agent works.
- The same for 25 more agents, written from their documentation and not yet tried with the real programs; see
  [the list](docs/agents.md). `install --agent` and `uninstall --agent` pick single ones.
- Its own core on macOS power assertions, with nothing else to install. macOS ends a session by itself when its time is
  up or the program behind it is gone.
- [Instructions for an agent](docs/install-with-an-agent.md) that installs agent-awake for you.
- `status` says when Codex still skips the hooks because you have not trusted them.
- A watchdog that notices crashed agents and finished background commands.
- `install` and `uninstall` with `--dry-run`, backups and roll-back; `status`, `config`, `audit` and `sweep`.
- The lid guard, off until an administrator allows it (`lid-guard allow`, or in the app): a closed Mac also stays awake
  when a display is plugged in or out. A small script runs as root for it; see [how](docs/closed-lid.md).
  It is ready as soon as a display is connected, so the lid may be shut and the cable pulled in the same second.
- Settings: `enabled`, `keep_display_on`, `closed_lid`, `wait_minutes`, `low_battery_percent` and `only_while_charging`.
- `history`: what kept the Mac awake during the last days, and whether it slept meanwhile.
- `closed_lid` (experimental, off by default): also keeps a closed MacBook awake. Tested against a simulated Mac only.
- `scripts/simulate.py`: the real program on a pretend Mac, for sleep, lids, batteries and heat.
- A menu bar app, built from source: who is at work, a timer, a switch to turn it all off, and a settings window. It
  contains the command line tool and sets up your agents the first time you open it.
- The panel shows what every session is doing, and first those that wait for you; Claude Code tells when it needs an
  approval or an answer. Dozens of sessions are put together by project. It is made of the system's glass from macOS 26 on
  and can be light, dark or like the Mac.
- Notifications when an agent waits for you or cannot reach its service, and a summary when you come back (all off by default).
- A sound when you close the lid and the Mac stays awake (off until you choose one), and a shortcut to run when every agent is done.
- The app speaks English and Simplified Chinese. It follows the Mac, or what you choose in its settings.
- The app can look for a new version on GitHub, when you ask or once a day (off by default).
- `timer`: stay awake for a while without an agent.
- The session ends at low battery (10% unless you change it), or when macOS reports critical heat, and comes back when that is over.
- `status` shows the name of the folder each agent works in.
