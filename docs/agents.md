# Supported agents

`agent-awake install` sets up every agent it finds. `--agent NAME` picks one, `uninstall --agent NAME` takes one out.

**Tried** says whether the hooks have run inside the real program. The others are written from the documentation linked
here and tested against the events described there, with a pretend agent. If one of them does not work for you, please
open an issue with the version of the agent.

| Agent | `NAME` | What is changed or added | Tried | Source |
| --- | --- | --- | --- | --- |
| Claude Code | `claude` | `~/.claude/settings.json` | yes | [docs](https://code.claude.com/docs/en/hooks) |
| Codex | `codex` | `~/.codex/hooks.json` | yes | [docs](https://developers.openai.com/codex/hooks) |
| Gemini CLI | `gemini` | `~/.gemini/settings.json` | no | [docs](https://github.com/google-gemini/gemini-cli/blob/main/docs/hooks/reference.md) |
| Antigravity | `antigravity` | `~/.gemini/config/hooks.json` | no | [docs](https://antigravity.google/docs/hooks) |
| Copilot CLI | `copilot` | `~/.copilot/hooks/agent-awake.json` | no | [docs](https://docs.github.com/en/copilot/reference/hooks-configuration) |
| Cursor | `cursor` | `~/.cursor/hooks.json` | no | [docs](https://cursor.com/docs/hooks) |
| Grok Build | `grok` | `~/.grok/hooks/agent-awake.json` | no | [docs](https://docs.x.ai/build/features/hooks) |
| Kimi Code | `kimi` | `~/.kimi-code/config.toml`<br>`~/.kimi/config.toml` | no | [docs](https://github.com/MoonshotAI/kimi-code/blob/main/docs/en/customization/hooks.md) |
| Qwen Code | `qwen` | `~/.qwen/settings.json` | no | [docs](https://github.com/QwenLM/qwen-code/blob/main/docs/users/features/hooks.md) |
| Qoder | `qoder` | `~/.qoder/settings.json` | no | [docs](https://docs.qoder.com/extensions/hooks) |
| QoderWork | `qoderwork` | `~/.qoderwork/settings.json` | no | none found |
| QwenWork | `qwenwork` | `~/.QwenWorkCN/settings.json` | no | none found |
| CodeBuddy | `codebuddy` | `~/.codebuddy/settings.json` | no | [docs](https://www.codebuddy.ai/docs/cli/hooks) |
| WorkBuddy | `workbuddy` | `~/.workbuddy-ai/settings.json`<br>`~/.workbuddy/settings.json` | no | none found |
| Trae | `trae` | `~/.trae-cn/hooks.json` | no | none found |
| ZCode | `zcode` | `~/.zcode/cli/config.json` | no | [docs](https://zcode.z.ai/en/docs/hooks) |
| MiniMax Code | `minimax` | `~/.minimax/hooks.json` | no | [docs](https://agent.minimax.io/docs/llms.txt) |
| CodeWhale | `codewhale` | `~/.codewhale/config.toml` | no | [docs](https://github.com/Hmbown/CodeWhale/blob/main/docs/HOOKS.md) |
| Reasonix | `reasonix` | `~/.reasonix/settings.json` | no | [docs](https://github.com/esengine/DeepSeek-Reasonix/blob/main-v2/internal/hook/hook.go) |
| Kiro | `kiro` | `~/.kiro/hooks/agent-awake.json` | no | [docs](https://kiro.dev/docs/hooks/) |
| OpenCode | `opencode` | `~/.config/opencode/plugins/agent-awake.js` | no | [docs](https://opencode.ai/docs/plugins) |
| MiMo Code | `mimo` | `~/.config/mimocode/plugins/agent-awake.js` | no | [docs](https://github.com/XiaomiMiMo/MiMo-Code) |
| Pi | `pi` | `~/.pi/agent/extensions/agent-awake.js` | no | [docs](https://github.com/badlogic/pi-mono/blob/main/packages/coding-agent/docs/extensions.md) |
| OMP | `omp` | `~/.omp/agent/extensions/agent-awake.js` | no | [docs](https://github.com/can1357/oh-my-pi/blob/main/docs/extensions.md) |
| Hermes Agent | `hermes` | `~/.hermes/plugins/agent-awake/` | no | [docs](https://hermes-agent.nousresearch.com/docs/user-guide/features/plugins) |
| OpenClaw | `openclaw` | `~/.openclaw/extensions/agent-awake/` | no | [docs](https://docs.openclaw.ai/plugins/hooks) |
| DeepSeek Harness | `dsh` | `~/.dsh/agent-awake/` | no | [docs](https://github.com/deepseek-ai/deepseek-harness) |

For Trae, QoderWork, QwenWork and WorkBuddy we found no page of their maker that names the file. The locations are the ones
another open-source tool, Clawd on Desk, uses; none of its code is used here.

## One step that is yours

Some agents do not run a new hook or plugin until you say so. `agent-awake status` shows `TO DO` until then, and the menu
bar app leads you through it.

- **Codex:** Codex skips new or changed hooks until you trust them. Open Settings, then Hooks.
- **Hermes Agent:** Hermes loads a plugin once you enable it. Run this in Terminal: `hermes plugins enable agent-awake`
- **OpenClaw:** OpenClaw asks you before a plugin may see when a turn ends. Run this in Terminal: `openclaw config set plugins.entries.agent-awake.hooks.allowConversationAccess true && openclaw plugins enable agent-awake`
- **DeepSeek Harness:** Add the plugin to the profile you use. Run this in Terminal: `dsh plugin --profile web add ~/.dsh/agent-awake`

## Rules for all of them

- Only events that report something are used, never one that asks for permission: some agents stop a tool call when such
  a hook fails. Claude Code and Codex are the exception. They get `PreToolUse` too, where only exit code 2 blocks, and
  agent-awake always exits with 0. Claude Code also gets `PermissionRequest`, to show that it waits for you. Its hook runs
  in the background and prints nothing, which leaves the decision to you as if it were not there.
- An agent that starts our command from a plugin does not wait for it.
- Hooks that are switched off in a settings file stay off. `install` then says so and changes nothing.
- If an agent reports no end of a turn, its lease ends when the agent exits, or after 60 minutes without activity.

## Adding another

Describe it in `agent_awake/agents.py`; for most agents that is all. The tests in `tests/test_agents.py` go through the
whole list by themselves. Link the documentation you used in the table above.
