# Contributing

Thanks for helping. By taking part you agree to follow the [Code of Conduct](CODE_OF_CONDUCT.md). Security problems go
through [SECURITY.md](SECURITY.md), not public issues.

## Setup

You need a Mac and Python 3.9 or later. There is nothing to install at runtime; `ruff` is used for linting.

```sh
git clone https://github.com/iosyyy/agent-awake.git && cd agent-awake
python3 -m unittest discover -s tests -t .
ruff check . && ruff format --check .
python3 scripts/simulate.py     # sleep, closed lids and empty batteries on a pretend Mac
python3 scripts/e2e.py
./scripts/test_app.sh           # the menu bar app
./scripts/build_app.sh
```

The unit tests use a temporary home and a fake core. `scripts/e2e.py` also uses a temporary home, but really
keeps the Mac awake for a few seconds. Both leave your own setup alone. `scripts/e2e.py --launchd` starts a real launchd job
and is meant for CI machines.

## Rules the project keeps

- **A session must end by itself**, even if agent-awake is killed. See `agent_awake/hold.py`.
- **Hooks are fast and silent.** They run on every tool call, never print and never fail.
- **Standard library only**, and Python 3.9 stays supported: it is what Apple's Command Line Tools ship.
- **No root and no system settings** without an agreed design first. Read [docs/closed-lid.md](docs/closed-lid.md)
  before you change anything about closed lids: the kernel's switch must never stay on without a reason.
- **Tests never touch the real home** or an installed copy.
- **The app only shows and asks.** Every decision is made by the command line tool; the app reads `status --json`.
- **Changes to the panel come with pictures**: `cd app && swift run Snapshots /tmp/panel` draws every state.
- New settings and commands are agreed in an issue first.

## Another language for the app

Copy `app/Languages/zh-Hans.lproj` to a folder named after your language, such as `fr.lproj`, and translate the right side
of `Localizable.strings`. That is all: the app finds the folder by itself. `./scripts/test_app.sh` tells you what is
missing, and `cd app && swift run Snapshots /tmp/panel fr` draws every window in it.

A new text in the app goes through `tr("…")` and gets a line in every language; the same test checks that.

## Pull requests

1. Start from the latest `main`; one topic per pull request.
2. Add a test that fails without your change.
3. Run the commands above.
4. Add a line under "Unreleased" in [CHANGELOG.md](CHANGELOG.md) if users will notice. Keep `README.zh-CN.md` in step
   with `README.md`.
5. Say what you could not test, such as a real lid close, and on which Mac and macOS version you tested the rest.

Code, comments and docs are in English; `README.zh-CN.md` and the translations are the exceptions. Commits follow
[Conventional Commits](https://www.conventionalcommits.org/).
