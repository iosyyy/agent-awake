<h1 align="center">agent-awake</h1>

<p align="center">
  Keeps a Mac awake while Claude Code, Codex or another coding agent is working, and lets it sleep again when they are done.
</p>

<p align="center">
  <a href="https://github.com/iosyyy/agent-awake/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/iosyyy/agent-awake/actions/workflows/ci.yml/badge.svg"></a>
  <a href="https://github.com/iosyyy/agent-awake/actions/workflows/codeql.yml"><img alt="CodeQL" src="https://github.com/iosyyy/agent-awake/actions/workflows/codeql.yml/badge.svg"></a>
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-blue.svg"></a>
  <img alt="macOS" src="https://img.shields.io/badge/macOS-only-lightgrey.svg">
  <img alt="Python 3.9+" src="https://img.shields.io/badge/python-3.9%2B-3776ab.svg">
</p>

<p align="center"><b>English</b> · <a href="README.zh-CN.md">Simplified Chinese</a></p>

You give a coding agent a long task, walk away, and the Mac goes to sleep halfway through. agent-awake prevents that.
It hooks into the agents you use, so it knows when a turn starts and ends. While at least one agent works, the Mac
stays awake. When the last one stops, normal sleep is back. There is nothing to switch on or off by hand.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/panel-dark.png">
    <img alt="The menu bar panel: one session waits for an approval, two more work" src="docs/images/panel-light.png" width="372">
  </picture>
</p>

It is a small command line tool that works by itself, plus an optional [menu bar app](#menu-bar-app) that shows who is
at work and lets you keep the Mac awake for a while yourself.

## Supported agents

- **Tried with the real program:** Claude Code, Codex.
- **Written from each agent's documentation, not yet tried with the real program:** Gemini CLI, Antigravity, Copilot CLI, Cursor, Grok Build, Kimi Code, Qwen Code, Qoder, QoderWork, QwenWork, CodeBuddy, WorkBuddy, Trae, ZCode, MiniMax Code, CodeWhale, Reasonix, Kiro, OpenCode, MiMo Code, Pi, OMP, Hermes Agent, OpenClaw, DeepSeek Harness.

[Where the hooks go, and the sources](docs/agents.md). Reports about the second group are very welcome.

## What it uses

**No other software.** agent-awake decides when the Mac should stay awake, and its own small program
([`hold.py`](agent_awake/hold.py)) keeps it awake. That program asks macOS for a *power assertion*: the public interface
Apple provides for this, and the one its own `caffeinate` command uses. `pmset -g assertions` lists it by name.

| | Does the Mac stay awake? |
| --- | --- |
| You walk away | yes |
| Lid closed, external display attached | macOS decides, see [Limits](#limits) |
| Lid closed, no external display | **no**, unless you turn on [`closed_lid`](#closed-lid) (experimental) |
| You choose Sleep in the Apple menu | no |

macOS offers no public way to stay awake in the third case ([why, with sources](docs/closed-lid.md), and how other
open-source tools do it).

The tool is Python and the menu bar app is Swift, both without dependencies. It needs no root and changes no system
setting, unless you turn on `closed_lid`. This project is not affiliated with Anthropic, OpenAI or Apple.

## Install

You need macOS and Python 3.9 or later. The `python3` from Apple's Command Line Tools is fine
(`xcode-select --install`).

**Let your agent do it:** paste this into your agent. It shows you what would change before it installs.

```text
Install agent-awake on this Mac: read https://raw.githubusercontent.com/iosyyy/agent-awake/main/docs/install-with-an-agent.md and follow it.
```

**Or do it yourself:**

```sh
git clone https://github.com/iosyyy/agent-awake.git
cd agent-awake
./bin/agent-awake install --dry-run    # shows every change, writes nothing
./bin/agent-awake install
```

This sets up every agent it finds. Use `--agent claude` for just one of them; repeat it for more.

**Codex:** new or changed hooks do nothing until you trust them: run `/hooks` in Codex, or open Settings › Hooks in its app.
`agent-awake status` shows `TO DO` until you have. Hermes Agent, OpenClaw and DeepSeek Harness also have
[one step of their own](docs/agents.md#one-step-that-is-yours).

The installed copy lives in `~/.local/share/agent-awake`, so you can delete the clone afterwards. The examples below
write `agent-awake` for `~/.local/share/agent-awake/bin/agent-awake`; add that `bin` directory to your `PATH` if you
like. To update, pull and run `install` again.

### Menu bar app

Optional, for macOS 13 or later. There is no download yet: you build it from the clone, which takes about a minute and
needs only the Command Line Tools.

```sh
./scripts/build_app.sh
open dist        # drag "Agent Awake" into Applications
```

The app contains the command line tool. The first time you open it, it asks which agents you use and installs the hooks.

- **Click the icon** for the panel: what every session is doing, a timer, and a switch that turns agent-awake off. A right
  click opens a short menu.
- **Sessions that wait for you come first**, and the icon gets a dot. So far only Claude Code tells when it needs an
  approval or an answer. With more than a dozen sessions the panel puts them together by project.
- **Settings…** (⌘, in the panel) has everything else: what kept the Mac awake today, single agents, battery and lid,
  notifications, keyboard shortcuts, opening at login, new versions, and removing agent-awake.
- **It can speak up**, all of it off until you turn it on: when an agent waits for you, when all are done, when an agent
  cannot reach its service, and with a short summary when you come back after ten minutes or more.
- **When every agent is done** it can run one of your own shortcuts from the Shortcuts app.
- **When you close the lid** and the Mac will stay awake (`closed_lid`), it can play a sound. Off until you choose one.
- The panel is made of the system's glass on macOS 26 and later, and of the blur of its menus before that.
- **Quitting the app changes nothing about agents**; they still keep the Mac awake, and a timer keeps running. The app
  asks whether you want to turn agent-awake off too.
- The app speaks English and Simplified Chinese. It follows your Mac; the globe at the bottom of the settings changes it.
  The command line tool and the log stay English.
- If the menu bar has no room for the icon, open the app again: the panel then appears at the top right.
- **New versions:** the app can ask GitHub for the newest version number, when you press *Check Now* or once a day if you
  turn that on. It does not replace itself; you download or build the new one.

### What `install` changes

| Where | What |
| --- | --- |
| `~/.local/share/agent-awake/` | the program, its settings, state and log |
| `~/.claude/settings.json` | one hook entry for each event listed under [Hooks](#hooks) |
| `~/.codex/hooks.json` | the same for Codex |
| [other agents](docs/agents.md) | hooks in their settings file, or a small file or plugin of our own |
| `~/Library/LaunchAgents/agent-awake.watchdog.plist` | the watchdog, a launchd job of your user |

Your own hooks are kept as they are. Each file is backed up next to the original first
(`settings.json.agent-awake-backup-<time>`). A file that cannot be read safely is refused, not repaired. If a step fails,
the steps before it are undone, and you are told if one could not be.

## Use

```console
$ agent-awake status
closed lid:  no (idle sleep only)
display:     may turn off
session:     52 min 10 s left; renewed while there is a reason
installed:   watchdog running; hooks in Claude Code, Codex
agent:       claude-3f0c pid=4321 working, active 12 s ago
```

| Command | What it does |
| --- | --- |
| `agent-awake status [--json]` | running session, working agents, problems |
| `agent-awake timer 45m` (or `4h`, `17:30`, `off`) | stay awake for a while without an agent, for 24 hours at most (more than an hour needs the watchdog) |
| `agent-awake config` | show the settings |
| `agent-awake config <key> <value>` | change one; it applies at once. `config reset` brings back the defaults |
| `agent-awake history [--json]` | what kept the Mac awake during the last days, and whether it slept meanwhile |
| `agent-awake audit [--since "YYYY-MM-DD HH:MM:SS"]` | did the Mac sleep right after agent-awake changed something? |
| `agent-awake sweep` | run one clean-up pass now |
| `agent-awake uninstall [--dry-run]` | remove everything `install` added; with `--agent NAME` only the hooks of that agent |

### Settings

They are stored in `config.json` in the directory above.

| Setting | Default | Meaning |
| --- | --- | --- |
| `enabled` | `true` | `false` turns agent-awake off: agents no longer keep the Mac awake. Starting a timer turns it on again |
| `keep_display_on` | `false` | `true` also stops the display from turning off when idle |
| `closed_lid` | `false` | `true` also keeps a closed MacBook awake, see below |
| `wait_minutes` | `0` | stay awake this long after the last agent is done: 0, 5, 15 or 30 |
| `low_battery_percent` | `10` | let the Mac sleep at this charge: 5, 10, 20, 30 or 50 |
| `only_while_charging` | `false` | `true` lets the Mac sleep whenever it runs on battery |

Set `AGENT_AWAKE_HOME` before `install` to use another directory than `~/.local/share/agent-awake`. It must be
new, or hold nothing but agent-awake's files.

### Closed lid

```sh
agent-awake config closed_lid true
```

**Experimental: tested against a simulated Mac only.** Try `python3 scripts/lid_test.py` on yours first.

While an agent works or a timer runs, agent-awake turns on a switch in the macOS kernel that says "do not sleep because
the lid is shut". It needs no root, but Apple does not document it, so a macOS update may break it.

- **As soon as nobody works, the switch goes off** (after `wait_minutes`, if you set that), and a closed Mac falls
  asleep. The same happens at low battery and
  at critical heat, within a minute.
- **The switch does not end by itself** when agent-awake is killed. The watchdog, which launchd starts again, turns it
  off; that is why the setting needs an installed watchdog. A restart clears it too.
- **With an external display** macOS uses the same switch itself, so agent-awake leaves it alone. If you unplug the
  display while the lid is shut, or plug one in, the Mac goes to sleep, even if an agent works. Open the lid first, unplug,
  wait a few seconds, then close it. Or allow the lid guard:

  ```sh
  agent-awake lid-guard         # what it is, word for word
  agent-awake lid-guard allow   # needs closed_lid; macOS asks for an administrator's password
  agent-awake lid-guard remove
  ```

  The app has the same under **Settings → Staying Awake**. A small script then turns sleep off (`pmset disablesleep`)
  while agent-awake wants the Mac awake *and* the lid is shut or an external display is connected (it has to be ready
  before you unplug), and for up to 30 seconds more. During that time the Mac does not sleep for any reason, not
  even when you choose Sleep. It ends by itself when agent-awake is killed, at 5% battery, at critical heat and when the
  Mac starts ([details](docs/closed-lid.md#the-lid-guard-route-b-kept-small)).
- It is one switch for the whole Mac. Do not use the closed-lid mode of another keep-awake app at the same time.

## Uninstall

```sh
~/.local/share/agent-awake/bin/agent-awake uninstall
```

This removes the hooks, the watchdog and the directory, and ends the running session. Only agent-awake's own hook
entries are taken out; a file you have not edited since comes back byte for byte. The backups stay, so delete them when
you no longer want them.

## How it works

```text
Claude Code ─┐ hooks
             ├──────► leases ──► a session ──► hold.py: a macOS power assertion, 60 minutes
Codex, … ────┘          ▲
                        │
                    watchdog
```

1. A hook runs when you send a prompt and around every tool call. It writes a small *lease* file: this agent, this
   process, active now. The hooks are asynchronous, so the agent does not wait for them.
2. While there is a live lease, a session keeps the Mac awake. It lasts 60 minutes and is renewed when less than 45
   are left.
3. When a turn ends, its lease goes away. With no lease left, the session ends at once, or
   after `wait_minutes`.
4. The watchdog covers what hooks cannot see, such as an agent that crashed. It sleeps until a lease changes or an
   agent process exits. Otherwise it looks once a minute while an agent works, and every five minutes when none does.

If Claude Code leaves background commands running when its turn ends, the lease stays until they finish, for at most
two hours.

### Hooks

These are the ones for Claude Code and Codex; those of the others are in `agent_awake/agents.py`.

| Event | Claude Code | Codex | Effect |
| --- | --- | --- | --- |
| `UserPromptSubmit`, `PreToolUse`, `PostToolUse`, `PreCompact` | yes | yes | the agent is working |
| `Stop`, `Interrupt` | yes | yes | the turn ended |
| `StopFailure` | yes | – | the turn ended with an error |
| `SessionEnd` | yes | yes | the agent was closed |

`Interrupt` needs Claude Code 2.1.335 or later. Older versions ignore it with a warning; there, a turn you interrupt
with Esc keeps its lease until the agent exits or 60 minutes pass.

The hooks read the event name, the session id, the name of the working folder (not its path) and, for Bash calls,
whether the command runs in the background.
To show what a session is doing, they also read the name of the tool and keep one word, such as `command` or `edit`. To tell
which call you were asked about, they keep a short fingerprint of it until you have answered.
Prompts, commands and results are neither stored nor sent anywhere. The tool makes no network requests. The app makes
some in two cases only: to look for a new version, see [above](#menu-bar-app), and, if you turn on *An agent has no
connection*, once a minute to the service of an agent while it works, without your account or anything about you.

## Safety

- **It always ends by itself.** Every session has a fixed end, 60 minutes away at most, that macOS itself enforces. If
  agent-awake crashes, is killed or is deleted, the Mac can sleep again when that time is up. The one
  exception is the optional [`closed_lid`](#closed-lid) switch, which the watchdog has to turn off.
- **A forgotten agent does not count.** A lease with no activity for 60 minutes is dropped, and so is the lease of a
  process that no longer exists.
- **It stops before the battery is empty or the Mac too hot.** At 10% on battery (you can change that), or when macOS
  reports critical heat, the session ends although agents work. It comes back by itself, within a minute, once the
  charger is connected or the Mac has cooled down.
- **Other apps are left alone.** If another program keeps your Mac awake too, neither gets in the way of the other.
- **It never breaks the agent.** A hook that fails writes a line to the log and exits successfully.
- **No root**, no `sudoers` entry, no `pmset` setting, unless you allow the [lid guard](#closed-lid).

**Closed lids and heat:** a MacBook working in a bag gets hot and drains its battery. If you use
`closed_lid`, keep the closed Mac somewhere with air around it, ideally on power.

## Limits

- Choosing Sleep from the Apple menu puts the Mac to sleep even while an agent works. So does closing the lid, unless
  `closed_lid` is on. When the Mac wakes up, agent-awake carries on.
- With an external display attached, a closed MacBook is handled by macOS, which
  [asks for power and an external keyboard and mouse](https://support.apple.com/en-us/117373).
- Background commands that outlive a turn are tracked for Claude Code only.
- A single tool call that runs for more than 60 minutes with no other activity outlives its lease, and the Mac may
  sleep.
- The state is per user account. Other users' agents on the same Mac are not seen.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| The Mac still sleeps | `agent-awake status` while an agent works. No agent listed means the hooks do not run: restart the agent, and for Codex trust the hooks (`status` shows `TO DO`). |
| It sleeps when the lid closes | Expected, unless [`closed_lid`](#closed-lid) is on. If it is, look for `PROBLEM` in `agent-awake status`. |
| It stays awake with no agent working | `agent-awake status` shows whether it is agent-awake. `pmset -g assertions` lists every program that holds the Mac awake. |
| `install` says another copy is present | Remove the other copy's hooks first, or two copies would work against each other. |

The log is `~/.local/share/agent-awake/log`. It and the watchdog's error output are capped at about 1 MB each.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Report security problems privately, as described in [SECURITY.md](SECURITY.md).
Changes are listed in [CHANGELOG.md](CHANGELOG.md).

## License

[MIT](LICENSE)
