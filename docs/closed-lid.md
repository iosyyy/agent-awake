# Keeping a closed MacBook awake

Can agent-awake keep a MacBook awake with the lid closed and no external display, without a third-party app?

**Short answer:** not through anything Apple documents. There are two undocumented ways, and this
page explains what each costs. agent-awake uses the first, route A, when you turn on the `closed_lid` setting. It is off
by default and experimental: so far it has been tested against a simulated Mac only.

Written in December 2026 against macOS 27, Apple's published sources.

## Why an ordinary power assertion cannot do it

agent-awake keeps the Mac awake with a `PreventUserIdleSystemSleep` power assertion. Apple's header `IOPMLib.h` says about it:

> The system may still sleep for lid close, Apple menu, low battery, or other sleep reasons.

- The stronger public assertion, `PreventSystemSleep`, is marked deprecated since OS X 10.9.
- An assertion can be made to apply to a closed lid, but the power daemon accepts that only from programs holding a
  private Apple entitlement ([`PMAssertions.c`][pma], `kIOPMAssertOnLidCloseEntitlement`).

What Apple does describe is a closed MacBook with an external display, power and an external keyboard and mouse
([Apple Support][closed], written for two displays on M3 models).

The kernel decides like this ([`IOPMrootDomain.cpp`][root], simplified): a closed lid means sleep, unless the
closed-lid check is disabled, or an external display and the power adapter are both connected.

## Route A: the kernel's closed-lid switch, no root

The kernel's power object accepts a call that turns the closed-lid check off: `kPMSetClamshellSleepState`, selector 12
([`RootDomainUserClient.cpp`][client]). The number is in a public SDK header, the behaviour is not documented. In the
published source this call checks neither for root nor for an entitlement.

| | |
| --- | --- |
| Install | nothing extra, no password |
| Risk | Undocumented: any macOS update may change or remove it. It is one global switch with no owner, so two programs using it overwrite each other. The system's power daemon writes the same switch, for example when a docked Mac loses its display or its power, and may turn it back, so it has to be set again after such changes. |
| Undo | make the same call with `0`; a restart also clears it. With the lid shut, clearing it can put the Mac to sleep at once. |
| After a crash | **The switch stays on.** The kernel does not clear it when the program dies, so a closed Mac would stay awake until something resets it. A watchdog and a record on disk would have to guarantee that. |

[Agent Orchestrator][ao] (Apache-2.0) uses this route and documents its reasoning.

## Route B: `pmset disablesleep`, needs root

`sudo pmset -a disablesleep 1` turns system sleep off altogether. The option is missing from `man pmset`.

| | |
| --- | --- |
| Install | an administrator password, once, for a `sudoers` rule that allows exactly this command without a password; or a helper that runs as root. A helper registered the modern way (`SMAppService`) has to be signed with a certificate issued by Apple. |
| Risk | It blocks *all* sleep, including Sleep from the Apple menu. In the [kernel source][root] this check comes before the low-battery and overheating checks, so those may not put the Mac to sleep either. A `sudoers` rule lets every program of that user flip the setting. |
| Undo | `sudo pmset -a disablesleep 0`, then remove the rule or the helper |
| After a crash | **The setting stays on.** `pmset` stores it with the system-wide power settings. Reports differ on whether a restart clears it, so do not count on that. Check with `pmset -g`: the line `SleepDisabled` should show `0`. |

Several open-source tools use this route, for example [Insomnia][insomnia] and [double-shot][doubleshot] with a
`sudoers` rule, and [Macchiato][macchiato] and [adrafinil][adrafinil] with a helper.

### The lid guard: route B, kept small

Route A has a hole. When a display is plugged in or out while the lid is shut, the power daemon clears the switch and the
kernel goes to sleep in the same moment. Measured on a real MacBook: undocked while shut, it started to go to sleep
within the same millisecond and slept until the lid was opened; docked while shut, it started to and came back after some
seconds. No program can be faster, and an assertion that applies to a closed lid needs a private entitlement. The kernel
asks one thing earlier: whether sleep is disabled altogether.

So agent-awake can use route B for this, if an administrator allows it (`agent-awake lid-guard allow`, off by default). The
dangers in the table above shape it ([`lid_guard.py`](../agent_awake/lid_guard.py)):

- A shell script owned by root, not a `sudoers` rule. launchd starts it when the file `lid-request` changes, and it is not
  running otherwise. It reads only the age of that file.
- The watchdog writes the file every other second, and only while a session wants it and the lid is shut or an external
  display is connected. The script lets go when the file is gone or older than 30 seconds, so a crash of agent-awake
  ends it.
- Waiting for the lid is too late. The first version did: a lid was shut, the display unplugged 1.2 seconds later, and
  the script, started by the lid, took hold 24 seconds after that, because macOS was busy going to sleep. It still
  stopped the sleep, but the display and probably the network were off by then. After a display is unplugged the last
  request runs out by itself, so the lid can also be shut just after.
- The price: with a display connected and an agent at work or a timer running, choosing Sleep does nothing.
- The kernel's low-battery and overheating sleep is blocked, too, so the script checks both itself and lets go at 5% on
  battery and at critical heat. What it cannot read or understand counts as bad, too. agent-awake's own limits come
  first.
- A mark in `/var/db` is written before the setting goes on. launchd starts the script when the Mac starts and again when it
  fails; finding the mark without a fresh request, it turns the setting off.
- If somebody else has disabled sleep already, the script leaves that alone.

Left over: allowing sleep again does not by itself send a closed Mac to sleep; turning off route A's switch does, and
agent-awake does both when nobody works. The lid may be shut in the seconds between the end of the work and the moment the
guard lets go; the watchdog then turns the switch on and off once more, so that the kernel looks at the lid again. If agent-awake is killed right after a display was unplugged, before it set that
switch, the Mac only falls asleep when it has been idle for as long as your settings say.

## What agent-awake does with route A

A session must end even if agent-awake is killed. The power assertion keeps that promise: macOS drops it when its time is
up or its program is gone ([`hold.py`](../agent_awake/hold.py)). The kernel's switch does not, so it is an extra on top of
the session, with its own rules ([`closed_lid.py`](../agent_awake/closed_lid.py)):

- You turn it on yourself, and only with the watchdog installed.
- It is on only while a session runs: not at low battery, not at critical heat, not when nobody works (after
  `wait_minutes`, if set).
- A marker file is written before the switch goes on and removed after it is off. A hook, the watchdog or `uninstall`
  that finds the marker without a reason to stay awake turns the switch off. launchd restarts a watchdog that died.
- The watchdog sets it again every other second. macOS's power daemon writes the same switch
  ([`setClamshellSleepState`][pma]) and clears it when a display is unplugged and a few seconds after the lid was
  opened. Once a minute was not enough: on a real MacBook, shut 8 seconds after its display was unplugged, the Mac fell
  asleep.
- With an external display connected it is left alone. Turning such a switch off there has been
  seen to put the Mac to sleep. A switch of ours that is still on is turned off once the display is gone.
- When the last display is unplugged while the lid is shut, macOS puts one that does not exist in its place, and it is
  not the built-in one. Taken for an external display, it kept agent-awake from sending the Mac to sleep: that happened
  only after the usual idle time. It is told apart by its numbers, `CGDisplayVendorNumber` `0x756e6b6e` ("unkn") and
  `CGDisplayModelNumber` `0x76697274` ("virt"), read from the logs of one MacBook with macOS 27. Apple does not document
  them. If they are different elsewhere, the Mac still falls asleep later, as before.

What can still go wrong: if the watchdog is removed by hand (`launchctl bootout`) while the switch is on and no hook runs
afterwards, the switch stays on until the Mac restarts.

### How it is tested

[`scripts/simulate.py`](../scripts/simulate.py) runs the real program on a pretend Mac: ordinary sleep and closed lids,
batteries, heat, crashes, docking. It shows what agent-awake does if macOS behaves as described above. Whether it does is
for [`scripts/lid_test.py`](../scripts/lid_test.py) to show, with a real lid.

From a real MacBook so far: shut on battery without a display, with the switch on, it stayed awake (watched for four
seconds, until it was docked). The lid guard's script is tested with a fake `pmset`. Started by
a real launchd, it answered a new request within 1.5 seconds and a withdrawn one within 0.3, and after `SIGKILL` it let go
within 2.1. With the real setting it stopped a sleep that a real unplugged
display had begun (the kernel logged `System sleep prevented by kPMUserDisabledAllSleep`). In everyday use, holding
already when a display was unplugged with the lid shut, it kept the Mac awake. Shut without a display on battery, the Mac
stayed awake for 16 minutes until the agent was done, and was asleep 6 seconds later. The same end after a display was
unplugged with the lid shut is so far only simulated.

## How others keep a Mac awake

We read these before writing our own core. No code was copied.

| Project | What it does |
| --- | --- |
| Apple's [`caffeinate`][caffeinate] | a power assertion with a timeout after which macOS drops it. agent-awake makes the same call. |
| [KeepingYouAwake][kya] (MIT) | starts `caffeinate` |
| [macos-harness][harness] (MIT) | a power assertion from Python through `ctypes`, as we do |
| [Agent Orchestrator][ao] (Apache-2.0) | a power assertion, plus route A with a record on disk and a recovery job |

## Sources

Read from the source, not measured on a closed Mac: the kernel's lid rule, the missing privilege check in route A, and
the order of checks in route B.

- [xnu: `RootDomainUserClient.cpp`][client], [`IOPMrootDomain.cpp`][root]
- [PowerManagement: `PMAssertions.c`][pma]
- `IOKit/pwr_mgt/IOPMLib.h` and `IOPMLibDefs.h` in the macOS SDK; `man pmset`
- [Apple Support: dual monitors with the lid closed][closed]
- [Agent Orchestrator, ADR 0005][ao]

[client]: https://github.com/apple-oss-distributions/xnu/blob/main/iokit/Kernel/RootDomainUserClient.cpp
[root]: https://github.com/apple-oss-distributions/xnu/blob/main/iokit/Kernel/IOPMrootDomain.cpp
[pma]: https://github.com/apple-oss-distributions/PowerManagement/blob/main/pmconfigd/PMAssertions.c
[closed]: https://support.apple.com/en-us/117373
[caffeinate]: https://github.com/apple-oss-distributions/PowerManagement/tree/main/caffeinate
[kya]: https://github.com/newmarcel/KeepingYouAwake
[harness]: https://github.com/browser-use/macos-harness
[ao]: https://github.com/OrchestratorInc/agent-orchestrator/blob/main/docs/adr/0005-mobile-closed-lid-wake.md
[insomnia]: https://github.com/krishhgg/Insomnia
[doubleshot]: https://github.com/noahelhadedy/double-shot
[macchiato]: https://github.com/ObservedObserver/Macchiato
[adrafinil]: https://github.com/kageroumado/adrafinil
