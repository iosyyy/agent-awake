"""Every coding agent we know: where its hooks live, what they are called there, and what they mean to us.

Paths, event names and units come from each agent's own documentation (docs/agents.md lists the sources).
Rules for every entry:
- Only events that report something. An event that decides about a tool call or a prompt is left out where
  the agent would block on a failed or silent hook, so a broken agent-awake can never stop an agent.
- `events` maps the agent's name for an event to the Claude Code name, which is what the rest of the code knows."""

from __future__ import annotations

from dataclasses import dataclass, field

GROUPS = "groups"  # JSON shared with others: {event: [{"hooks": [handler]}]}
FLAT = "flat"  # JSON shared with others: {event: [handler]}
TOML = "toml"  # TOML shared with others: one [[table]] per hook
FILES = "files"  # files of our own that the agent finds by itself


@dataclass(frozen=True)
class Agent:
    id: str
    title: str
    homes: tuple[tuple[str, str], ...]  # (environment variable that moves it, usual directory)
    file: str  # inside the home; for FILES the first of `files`
    style: str
    events: dict[str, str]
    container: tuple[str, ...] = ("hooks",)
    defaults: dict = field(default_factory=dict)  # top-level keys a new file needs
    switch: tuple[str, ...] = ()  # the key that must be true or the agent runs no hook at all
    unit: int = 1  # hook timeouts: 1 = seconds, 1000 = milliseconds
    timeout_key: str = "timeout"
    table: str = "hooks"  # TOML only
    files: tuple[str, ...] = ()
    plugin: bool = False  # our file runs inside the agent, so the parent of our process is the agent
    names: tuple[str, ...] = ()  # what its process is called
    session_env: str = ""  # agents that tell the session by environment instead of stdin
    folder_env: str = ""
    step: str = ""  # what only the user can do after the install
    step_done: tuple[str, str] = ("", "")  # (file pattern inside the home, text it holds once that is done)
    step_command: str = ""  # the command for that step; without one it is done in the agent's own app
    tried: bool = False  # used with the real program, not only written from its documentation


def _same(*names: str) -> dict[str, str]:
    return {name: name for name in names}


CLAUDE_EVENTS = _same(
    "UserPromptSubmit",
    "PreToolUse",
    "PermissionRequest",  # we stay silent, which leaves the decision to the user as if we were not there
    "PostToolUse",
    "PostToolUseFailure",
    "PreCompact",
    "Stop",
    "StopFailure",
    "Interrupt",
    "SessionEnd",
)
CODEX_EVENTS = _same("UserPromptSubmit", "PreToolUse", "PostToolUse", "PreCompact", "Stop", "Interrupt", "SessionEnd")
COMMON = _same("UserPromptSubmit", "PostToolUse", "Stop", "SessionEnd")
WITH_FAILURES = _same("UserPromptSubmit", "PostToolUse", "PostToolUseFailure", "Stop", "StopFailure", "SessionEnd")
MANY = _same("UserPromptSubmit", "PostToolUse", "PostToolUseFailure", "PreCompact", "Stop", "StopFailure", "SessionEnd")

_ALL = (
    Agent(
        "claude",
        "Claude Code",
        (("CLAUDE_CONFIG_DIR", "~/.claude"),),
        "settings.json",
        GROUPS,
        CLAUDE_EVENTS,
        names=("claude",),
        tried=True,
    ),
    Agent(
        "codex",
        "Codex",
        (("CODEX_HOME", "~/.codex"),),
        "hooks.json",
        GROUPS,
        CODEX_EVENTS,
        names=("codex",),
        step="Codex skips new or changed hooks until you trust them. Open Settings, then Hooks.",
        tried=True,
    ),
    Agent(
        "gemini",
        "Gemini CLI",
        (("", "~/.gemini"),),
        "settings.json",
        GROUPS,
        {
            "BeforeAgent": "UserPromptSubmit",
            "AfterTool": "PostToolUse",
            "PreCompress": "PreCompact",
            "AfterAgent": "Stop",
            "SessionEnd": "SessionEnd",
        },
        unit=1000,
        names=("gemini", "gemini-cli"),
    ),
    Agent(
        "antigravity",
        "Antigravity",
        (("", "~/.gemini/config"),),
        "hooks.json",
        FLAT,
        {"PreInvocation": "PostToolUse", "PostInvocation": "PostToolUse", "Stop": "Stop"},
        container=("agent-awake",),
        names=("antigravity", "agy"),
    ),
    Agent(
        "copilot",
        "Copilot CLI",
        (("COPILOT_HOME", "~/.copilot"),),
        "hooks/agent-awake.json",
        FILES,
        _same("UserPromptSubmit", "PostToolUse", "PostToolUseFailure", "PreCompact", "Stop", "SessionEnd"),
        timeout_key="timeoutSec",
        files=("hooks/agent-awake.json",),
        names=("copilot",),
    ),
    Agent(
        "cursor",
        "Cursor",
        (("", "~/.cursor"),),
        "hooks.json",
        FLAT,
        {
            "postToolUse": "PostToolUse",
            "postToolUseFailure": "PostToolUseFailure",
            "afterAgentThought": "PostToolUse",
            "preCompact": "PreCompact",
            "stop": "Stop",
            "sessionEnd": "SessionEnd",
        },
        defaults={"version": 1},
        names=("cursor", "cursor-agent"),
    ),
    Agent(
        "grok",
        "Grok Build",
        (("", "~/.grok"),),
        "hooks/agent-awake.json",
        FILES,
        MANY,
        files=("hooks/agent-awake.json",),
        names=("grok",),
    ),
    Agent(
        "kimi",
        "Kimi Code",
        (("KIMI_CODE_HOME", "~/.kimi-code"), ("", "~/.kimi")),
        "config.toml",
        TOML,
        WITH_FAILURES,
        names=("kimi", "kimi-code", "kimi-cli"),
    ),
    Agent("qwen", "Qwen Code", (("", "~/.qwen"),), "settings.json", GROUPS, MANY, names=("qwen", "qwen-code")),
    Agent("qoder", "Qoder", (("", "~/.qoder"),), "settings.json", GROUPS, MANY, names=("qoder", "qodercli")),
    Agent("qoderwork", "QoderWork", (("", "~/.qoderwork"),), "settings.json", GROUPS, COMMON, names=("qoderwork",)),
    Agent("qwenwork", "QwenWork", (("", "~/.QwenWorkCN"),), "settings.json", GROUPS, COMMON, names=("qwenwork",)),
    Agent(
        "codebuddy",
        "CodeBuddy",
        (("", "~/.codebuddy"),),
        "settings.json",
        GROUPS,
        {**COMMON, "PreCompact": "PreCompact"},
        names=("codebuddy",),
    ),
    Agent(
        "workbuddy",
        "WorkBuddy",
        (("", "~/.workbuddy-ai"), ("", "~/.workbuddy")),
        "settings.json",
        GROUPS,
        {**COMMON, "PreCompact": "PreCompact"},
        names=("workbuddy",),
    ),
    Agent(
        "trae",
        "Trae",
        (("", "~/.trae-cn"),),
        "hooks.json",
        GROUPS,
        _same("UserPromptSubmit", "PostToolUse", "Stop"),
        names=("trae", "trae cn"),
    ),
    Agent(
        "zcode",
        "ZCode",
        (("", "~/.zcode"),),
        "cli/config.json",
        GROUPS,
        _same("UserPromptSubmit", "PostToolUse", "PostToolUseFailure", "Stop"),
        container=("hooks", "events"),
        switch=("hooks", "enabled"),
        unit=1000,
        timeout_key="timeoutMs",
        names=("zcode",),
    ),
    Agent(
        "minimax",
        "MiniMax Code",
        (("MINIMAX_DATA_DIR", "~/.minimax"),),
        "hooks.json",
        GROUPS,
        COMMON,
        switch=("enabled",),
        names=("mcode", "minimax", "minimax code"),
    ),
    Agent(
        "codewhale",
        "CodeWhale",
        (("", "~/.codewhale"),),
        "config.toml",
        TOML,
        {
            "session_busy": "UserPromptSubmit",
            "tool_call_after": "PostToolUse",
            "pre_compact": "PreCompact",
            "session_idle": "Stop",
            "session_end": "SessionEnd",
        },
        timeout_key="timeout_secs",
        table="hooks.hooks",
        names=("codewhale",),
        session_env="DEEPSEEK_SESSION_ID",
        folder_env="DEEPSEEK_WORKSPACE",
    ),
    Agent(
        "reasonix",
        "Reasonix",
        (("REASONIX_HOME", "~/.reasonix"),),
        "settings.json",
        FLAT,
        WITH_FAILURES,
        unit=1000,
        names=("reasonix",),
    ),
    Agent(
        "kiro",
        "Kiro",  # the CLI (version 3), the IDE and Kiro Crew read the same directory
        (("", "~/.kiro"),),
        "hooks/agent-awake.json",
        FILES,
        COMMON,
        files=("hooks/agent-awake.json",),
        names=("kiro", "kiro-cli", "kiro-cli-chat"),
    ),
    Agent(
        "opencode",
        "OpenCode",
        (("", "~/.config/opencode"),),
        "plugins/agent-awake.js",
        FILES,
        {},
        files=("plugins/agent-awake.js",),
        plugin=True,
    ),
    Agent(
        "mimo",
        "MiMo Code",
        (("", "~/.config/mimocode"),),
        "plugins/agent-awake.js",
        FILES,
        {},
        files=("plugins/agent-awake.js",),
        plugin=True,
    ),
    Agent(
        "pi",
        "Pi",
        (("", "~/.pi/agent"),),
        "extensions/agent-awake.js",
        FILES,
        {},
        files=("extensions/agent-awake.js",),
        plugin=True,
    ),
    Agent(
        "omp",
        "OMP",
        (("", "~/.omp/agent"),),
        "extensions/agent-awake.js",
        FILES,
        {},
        files=("extensions/agent-awake.js",),
        plugin=True,
    ),
    Agent(
        "hermes",
        "Hermes Agent",
        (("HERMES_HOME", "~/.hermes"),),
        "plugins/agent-awake/plugin.yaml",
        FILES,
        {},
        files=("plugins/agent-awake/plugin.yaml", "plugins/agent-awake/__init__.py"),
        plugin=True,
        step="Hermes loads a plugin once you enable it. Run this in Terminal:",
        step_command="hermes plugins enable agent-awake",
        step_done=("config.yaml", "agent-awake"),
    ),
    Agent(
        "openclaw",
        "OpenClaw",
        (("", "~/.openclaw"),),
        "extensions/agent-awake/openclaw.plugin.json",
        FILES,
        {},
        files=(
            "extensions/agent-awake/openclaw.plugin.json",
            "extensions/agent-awake/package.json",
            "extensions/agent-awake/index.js",
        ),
        plugin=True,
        step="OpenClaw asks you before a plugin may see when a turn ends. Run this in Terminal:",
        step_command=(
            "openclaw config set plugins.entries.agent-awake.hooks.allowConversationAccess true"
            " && openclaw plugins enable agent-awake"
        ),
        step_done=("openclaw.json", "agent-awake"),
    ),
    Agent(
        "dsh",
        "DeepSeek Harness",
        (("DSH_HOME", "~/.dsh"),),
        "agent-awake/package.json",
        FILES,
        _same("UserPromptSubmit", "PostToolUse", "Stop"),
        files=("agent-awake/package.json", "agent-awake/cordis.patch.yml", "agent-awake/hooks.json"),
        names=("dsh",),
        step="Add the plugin to the profile you use. Run this in Terminal:",
        step_command="dsh plugin --profile web add ~/.dsh/agent-awake",
        step_done=("profiles/*/package.json", "agent-awake"),
    ),
)
AGENTS = {agent.id: agent for agent in _ALL}


def get(agent_id: str) -> Agent:
    return AGENTS[agent_id]


def title(agent_id: str) -> str:
    return AGENTS[agent_id].title if agent_id in AGENTS else agent_id
