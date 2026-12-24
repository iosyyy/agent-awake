# Security policy

agent-awake runs as you, on your Mac, every time your coding agent uses a tool. Its rules follow from that.

- **No root, unless you allow the lid guard.** Without it there is no privileged helper, no `sudoers` rule and no changed
  `pmset` setting. The [lid guard](docs/closed-lid.md#the-lid-guard-route-b-kept-small) is off until an administrator
  allows it in macOS's own password window; agent-awake never sees the password. It is one shell script, owned by root and
  run by launchd. It reads nothing but the age of one file in your home folder, and the only setting it changes is
  `pmset disablesleep`. So a program that runs as you can keep a Mac awake through it, and nothing else.
  `agent-awake lid-guard` prints all of it before you allow it.
- **Almost no network.** It opens no port and sends no telemetry. The command line tool makes no request. The app asks
  GitHub for the newest version number when you press *Check Now*, or once a day if you turn that on. If you turn on *An
  agent has no connection*, it also asks the service of a working agent once a minute whether it answers: a bare `HEAD`
  request without account or cookies.
- **It keeps little.** Lease files hold the session id, the agent's process id and program path, the ids of background
  processes, the name of the folder it works in, the kind of work in one word, whether it waits for you, and times. For the
  call it waits for there is a short fingerprint (part of a SHA-256) until you have answered. The log names sessions and processes too. A record of the
  last eight days holds which agent worked when, and when the Mac slept. Prompts, commands and results are not stored.
- **It changes files that are not its own**: the hook settings of the agents you choose, listed in
  [docs/agents.md](docs/agents.md). It backs each up first.
- **One optional setting changes the kernel's state.** `closed_lid`, off by default, turns on a system-wide switch that
  stops a closed MacBook from sleeping. The watchdog turns it off when nobody works, after
  the wait you may have set; a restart clears it.
- **Every session ends by itself** after 60 minutes at most. Only the watchdog or a hook renews it, and only
  while an agent works, one of its background tasks runs, a timer you started has not ended (24 hours at most), or
  the wait you set (30 minutes at most) is not over.
- **No other software** is downloaded, bundled or controlled.

## Supported versions

agent-awake is pre-1.0. Fixes go into the latest release and `main`.

## Reporting a vulnerability

Please report security problems privately through GitHub's
[private vulnerability reporting](https://github.com/iosyyy/agent-awake/security/advisories/new) (the repository's
**Security** tab → **Report a vulnerability**), not in a public issue.

Include what you found, how to reproduce it, the version or commit, and the impact you see. Leave out session ids and
transcripts.

You can expect an acknowledgement within 7 days, and an assessment with a plan within 30 days. Please give us a
reasonable time to fix the problem before you disclose it publicly.
