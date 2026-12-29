<h1 align="center">agent-awake</h1>

<p align="center">Claude Code 或 Codex 干活时让 Mac 保持唤醒，干完就恢复正常睡眠。</p>

<p align="center"><a href="README.md">English</a> · <b>简体中文</b></p>

给 agent 派了一个长任务，人走开了，Mac 却在中途睡着了。agent-awake 解决的就是这个问题。它接在 Claude Code 和 Codex 的
hook 上，知道一轮任务什么时候开始、什么时候结束：只要还有一个 agent 在干活，Mac 就不睡；最后一个停下来，就恢复正常睡眠。
不用手动开关。

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/panel-dark.png">
    <img alt="菜单栏面板：一个会话在等你批准，另外两个在干活" src="docs/images/panel-light.png" width="372">
  </picture>
</p>

它是一个可以单独使用的命令行小工具，另有一个可选的[菜单栏 app](#菜单栏-app)，能看到谁在干活，也能手动让 Mac 再醒一阵子。

## 支持哪些 agent

- **在真实程序里试过：** Claude Code、Codex。
- **按各家的文档写成，还没有在真实程序里试过：** Gemini CLI、Antigravity、Copilot CLI、Cursor、Grok Build、Kimi Code、Qwen Code、Qoder、QoderWork、QwenWork、CodeBuddy、WorkBuddy、Trae、ZCode、MiniMax Code、CodeWhale、Reasonix、Kiro、OpenCode、MiMo Code、Pi、OMP、Hermes Agent、OpenClaw、DeepSeek Harness。

[hook 装在哪里、依据是什么（英文）](docs/agents.md)。欢迎反馈第二组的使用情况。

## 用到了哪些软件

**不需要别的软件。** agent-awake 决定什么时候该保持唤醒，让 Mac 不睡的也是它自己的一个小程序
（[`hold.py`](agent_awake/hold.py)）。这个小程序向 macOS 申请“电源断言”（power assertion）：这是 Apple 公开提供的接口，
系统自带的 `caffeinate` 命令用的也是它。运行 `pmset -g assertions` 能按名字看到它。

| | Mac 会保持唤醒吗？ |
| --- | --- |
| 人走开了 | 会 |
| 合盖，接着外接显示器 | 由 macOS 决定，见[限制](#限制) |
| 合盖，没接外接显示器 | **不会**，除非打开 [`closed_lid`](#合盖)（实验性） |
| 在苹果菜单里选“睡眠” | 不会 |

第三种情况，macOS 没有公开的办法不睡
（[原因、出处，以及其他开源工具的做法，英文](docs/closed-lid.md)）。

命令行工具用 Python 写成，菜单栏 app 用 Swift 写成，都没有第三方依赖，不需要 root；不打开 `closed_lid` 就不改任何系统设置。
本项目与 Anthropic、OpenAI、Apple 没有关联。

## 安装

需要 macOS 和 Python 3.9 以上。Apple 命令行工具自带的 `python3` 就可以（`xcode-select --install`）。

**让 agent 替你装：** 把这句话粘贴给你的 agent。它会先告诉你要改什么，再安装。

```text
Install agent-awake on this Mac: read https://raw.githubusercontent.com/iosyyy/agent-awake/main/docs/install-with-an-agent.md and follow it.
```

**或者自己装：**

```sh
git clone https://github.com/iosyyy/agent-awake.git
cd agent-awake
./bin/agent-awake install --dry-run    # 只显示会改什么，不写入
./bin/agent-awake install
```

默认给找到的每个 agent 都装上；只装一个时加 `--agent claude`，要装几个就写几次。

**Codex：** 新加的或改过的 hook 要先信任才会生效：在 Codex 里运行 `/hooks`，或在它的 app 里打开“设置 › 钩子”。没信任之前，
`agent-awake status` 会显示 `TO DO`。Hermes Agent、OpenClaw 和 DeepSeek Harness 也各有
[一步要你自己做](docs/agents.md#one-step-that-is-yours)。

程序会复制到 `~/.local/share/agent-awake`，装完可以删掉克隆的目录。下文的 `agent-awake` 都指
`~/.local/share/agent-awake/bin/agent-awake`，也可以把这个 `bin` 目录加进 `PATH`。更新时拉取最新代码，再运行一次
`install`。

### 菜单栏 app

可选，需要 macOS 13 以上。目前没有现成的下载，要在克隆的目录里自己编译，大约一分钟，只需要命令行工具，不需要 Xcode。

```sh
./scripts/build_app.sh
open dist        # 把“Agent Awake”拖进“应用程序”
```

app 里自带命令行工具。第一次打开时，它会问你用哪些 agent，然后装好 hook。

- **点图标**打开面板：每个会话在做什么、计时、一个关掉 agent-awake 的总开关。右键打开短菜单。
- **在等你的会话排在最前面**，图标上也会多一个点。目前只有 Claude Code 会告诉我们它在等你批准或回答。会话超过 12 个时，面板按项目收起。
- **Settings…**（面板打开时按 ⌘,）里是其余的一切：今天是什么让 Mac 醒着、每个 agent 的开关、电量和合盖、通知、快捷键、
  开机启动、新版本，以及移除 agent-awake。
- **可以提醒你**，默认全关：有 agent 在等你、全部做完、agent 连不上它的服务，以及离开十分钟以上回来时给一份小结。
- **全部做完后**，可以运行“快捷指令” app 里你自己的一条指令。
- **合上盖子**而 Mac 会继续醒着时（`closed_lid`），可以响一声。默认不响，选一个声音才会响。
- 面板在 macOS 26 及以上用系统自带的玻璃，更早的系统用菜单那种模糊背景。
- **退出 app 不影响 agent**，它们干活时 Mac 照样不睡，计时也会继续。退出时 app 会问要不要把 agent-awake 一起关掉。
- app 有英文和简体中文两种语言，默认跟随系统，可以在设置窗口左下角的地球图标处切换。命令行工具和日志只有英文。
- 菜单栏放不下图标时，再打开一次 app，面板会出现在屏幕右上角。
- **新版本：** 点 *Check Now* 时，或你打开“每天检查一次”后，app 会向 GitHub 查询最新的版本号。它不会自己替换自己，新版本由你
  下载或编译。

### `install` 会改什么

| 位置 | 内容 |
| --- | --- |
| `~/.local/share/agent-awake/` | 程序、设置、状态和日志 |
| `~/.claude/settings.json` | 为 [hook](#hook) 一节列出的每个事件各加一条 |
| `~/.codex/hooks.json` | Codex 同上 |
| [其他 agent](docs/agents.md) | 在它们的设置文件里加 hook，或放一个我们自己的小文件、小插件 |
| `~/Library/LaunchAgents/agent-awake.watchdog.plist` | 看门狗，当前用户的 launchd 任务 |

你自己的 hook 原样保留。改动前会在原文件旁边备份（`settings.json.agent-awake-backup-<时间>`）。无法安全读懂的文件会拒绝
处理，不会擅自修复。中途某一步失败，前面的步骤会撤销；如果有哪步撤销不了，会告诉你。

## 使用

```console
$ agent-awake status
closed lid:  no (idle sleep only)
display:     may turn off
session:     52 min 10 s left; renewed while there is a reason
installed:   watchdog running; hooks in Claude Code, Codex
agent:       claude-3f0c pid=4321 working, active 12 s ago
```

| 命令 | 作用 |
| --- | --- |
| `agent-awake status [--json]` | 正在运行的会话、在干活的 agent、出现的问题 |
| `agent-awake timer 45m`（或 `4h`、`17:30`、`off`） | 没有 agent 时也保持唤醒一段时间，最长 24 小时（超过一小时需要看门狗在运行） |
| `agent-awake config` | 查看设置 |
| `agent-awake config <key> <value>` | 修改一项设置，立即生效；`config reset` 恢复默认值 |
| `agent-awake history [--json]` | 最近几天是什么让 Mac 醒着，期间有没有睡过 |
| `agent-awake audit [--since "YYYY-MM-DD HH:MM:SS"]` | 检查 Mac 是否在 agent-awake 改动会话后立刻睡了 |
| `agent-awake sweep` | 立即清理一次 |
| `agent-awake uninstall [--dry-run]` | 移除 `install` 加的所有东西 |

### 设置

存在上述目录的 `config.json` 里。

| 设置 | 默认值 | 含义 |
| --- | --- | --- |
| `enabled` | `true` | 设为 `false` 就关掉 agent-awake：agent 不再让 Mac 醒着。开始计时会重新打开它 |
| `keep_display_on` | `false` | 设为 `true` 时，屏幕也不会因闲置而关闭 |
| `closed_lid` | `false` | 设为 `true` 时，合上盖子也不睡，见下文 |
| `wait_minutes` | `0` | 最后一个 agent 干完后再等几分钟：0、5、15 或 30 |
| `low_battery_percent` | `10` | 电量降到多少就允许睡眠：5、10、20、30 或 50 |
| `only_while_charging` | `false` | 设为 `true` 时，用电池就允许 Mac 睡眠 |

想换掉 `~/.local/share/agent-awake` 这个目录，在 `install` 之前设置环境变量 `AGENT_AWAKE_HOME`。这个目录必须是新的，
或者里面只有 agent-awake 的文件。

### 合盖

```sh
agent-awake config closed_lid true
```

**实验性：目前只在模拟的 Mac 上测过。** 请先在你的 Mac 上运行 `python3 scripts/lid_test.py`。

agent 干活或计时进行时，agent-awake 会打开 macOS 内核里的一个开关，意思是“不要因为合盖而睡眠”。它不需要 root，但 Apple 没有
公开说明，系统更新后可能失效。

- **没有人干活时，开关马上关掉**（设了 `wait_minutes` 就等它过去），合着的 Mac 随即睡眠。电量低或严重过热时也一样，一分钟内生效。
- **agent-awake 被杀掉时，这个开关不会自己关。** 看门狗会关掉它，而 launchd 会重新启动看门狗，所以这项设置要求已安装看门狗。
  重启 Mac 也会清除。
- **接着外接显示器时** macOS 自己也用这个开关，所以 agent-awake 不去动它。合着盖子插拔显示器，即使 agent 在干活，Mac 也会睡。
  请先打开盖子再拔，等几秒后再合上。
- **合着盖子插拔显示器也不想让它睡**，先打开 `closed_lid`，再在 app 的 **设置 → 保持唤醒** 里点“允许…”，或者运行
  `agent-awake lid-guard allow`，macOS 会要一次管理员密码。之后只在 agent 干活或计时进行时、并且合着盖子或接着外接显示器时（拔掉后最多再留 30 秒），一个小脚本会以 root 身份用
  `pmset disablesleep` 关掉睡眠；这段时间里 Mac 怎样都不会睡，手动选“睡眠”也不行。agent-awake 被杀掉、电量到 5%、严重过热或 Mac
  重新开机时，它会自己恢复。先看内容：`agent-awake lid-guard`；收回：`agent-awake lid-guard remove`。
- 整台 Mac 只有这一个开关，不要同时使用其他保持唤醒 app 的合盖模式。

## 卸载

```sh
~/.local/share/agent-awake/bin/agent-awake uninstall
```

会移除 hook、看门狗和整个目录，并结束正在运行的会话。只删 agent-awake 自己加的 hook；安装后没再改过的文件会逐字节恢复原样。备份文件会留下，不需要时自行删除。

## 工作原理

```text
Claude Code ─┐ hook
             ├──────► 租约 ──► 一个会话 ──► hold.py：macOS 电源断言，60 分钟
Codex、… ────┘          ▲
                        │
                      看门狗
```

1. 你发出提示词时，以及每次工具调用前后，hook 会运行，写一个很小的“租约”文件：哪个 agent、哪个进程、刚刚还在活动。
   hook 是异步的，agent 不用等它。
2. 只要有有效的租约，就有一个会话让 Mac 保持唤醒。会话长 60 分钟，剩余不足 45 分钟时续期。
3. 一轮结束，对应的租约就删除。没有租约了，会话立即结束；设了 `wait_minutes` 就等它过去。
4. 看门狗负责 hook 看不到的情况，比如 agent 崩溃。租约变化或 agent 进程退出时它才醒来；此外，有 agent 干活时
   每分钟检查一次，没有时每五分钟一次。

如果 Claude Code 一轮结束时还有后台命令在跑，租约会保留到它们结束，最多两小时。

### hook

下面是 Claude Code 和 Codex 的；其他 agent 的写在 `agent_awake/agents.py` 里。

| 事件 | Claude Code | Codex | 作用 |
| --- | --- | --- | --- |
| `UserPromptSubmit`、`PreToolUse`、`PostToolUse`、`PreCompact` | 有 | 有 | agent 正在干活 |
| `Stop`、`Interrupt` | 有 | 有 | 这一轮结束 |
| `StopFailure` | 有 | – | 这一轮因出错结束 |
| `SessionEnd` | 有 | 有 | agent 被关闭 |

`Interrupt` 需要 Claude Code 2.1.335 以上。更早的版本会给出警告并忽略它；这时按 Esc 中断的那一轮，租约会留到 agent 退出或
满 60 分钟。

hook 只读取事件名、会话 id、工作文件夹的名字（不含路径），以及 Bash 调用是否在后台运行。为了显示会话在做什么，还会读取工具的名字，只记一个词，
比如 `command` 或 `edit`；为了认出问你的是哪一次调用，会记一小段它的指纹，你答复后就删掉。提示词、命令和结果既不保存也不发送。命令行工具不发起任何网络
请求；app 只有两种情况会联网：查询新版本，见[上文](#菜单栏-app)；以及你打开“Agent 连不上网络”之后，在 agent 干活时每分钟访问一次它的服务，
不带你的账号，也不带任何关于你的信息。

## 安全保证

- **一定会自己结束。** 每个会话都有固定的结束时间，最多 60 分钟，由 macOS 自己保证。agent-awake 崩溃、被杀掉或被删除，时间一到 Mac 就能睡。
  唯一的例外是可选的 [`closed_lid`](#合盖) 开关，它要由看门狗来关。
- **被遗忘的 agent 不算数。** 60 分钟没有活动的租约会被清掉，进程已经不在的也一样。
- **电量快用完或过热时会停下。** 用电池且电量降到 10%（可以改），或 macOS 报告严重过热时，即使 agent 在干活也会结束会话。接上电源
  或降温后，一分钟内自动恢复。
- **不影响其他 app。** 如果还有别的程序让 Mac 保持唤醒，两边互不干扰。
- **不会弄坏 agent。** hook 出错时只写一行日志，照常成功退出。
- **不需要 root**，不加 `sudoers` 规则，不改 `pmset` 设置；唯一的例外是你自己允许的 [`lid-guard`](#合盖)。

**合盖和发热：** 装在包里干活的 MacBook 会发烫，也很耗电。使用 `closed_lid` 时，请把合上的 Mac 放在通风的地方，最好接着
电源。

## 限制

- 从苹果菜单选“睡眠”时，即使 agent 在干活 Mac 也会睡。合盖也一样，除非打开了 `closed_lid`。Mac 醒来后，
  agent-awake 会接着工作。
- 接着外接显示器合盖时由 macOS 自己处理，
  [要求接电源以及外接键盘和鼠标](https://support.apple.com/en-us/117373)。
- Codex：一轮结束后还在跑的后台命令不会被跟踪。
- 单次工具调用超过 60 分钟、期间又没有其他活动时，租约会先到期，Mac 可能会睡。
- 状态按用户账户区分，看不到同一台 Mac 上其他用户的 agent。

## 排查问题

| 现象 | 检查什么 |
| --- | --- |
| Mac 还是会睡 | agent 干活时运行 `agent-awake status`。没有列出 agent，说明 hook 没运行：重启 agent；Codex 还要先信任 hook（没信任时 `status` 显示 `TO DO`）。 |
| 一合盖就睡 | 没打开 [`closed_lid`](#合盖) 时就是这样。已经打开的话，看 `agent-awake status` 里有没有 `PROBLEM`。 |
| 没有 agent 干活却一直不睡 | `agent-awake status` 会显示是不是 agent-awake；`pmset -g assertions` 会列出所有让 Mac 保持唤醒的程序。 |
| `install` 提示已有另一份 | 先移除另一份的 hook，否则两份会互相干扰。 |

日志在 `~/.local/share/agent-awake/log`。日志和看门狗的错误输出各自限制在 1 MB 左右。

## 参与贡献

见 [CONTRIBUTING.md](CONTRIBUTING.md)。安全问题请按 [SECURITY.md](SECURITY.md) 私下报告。改动记录见
[CHANGELOG.md](CHANGELOG.md)。

## 许可

[MIT](LICENSE)
