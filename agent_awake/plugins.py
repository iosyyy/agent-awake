"""The files of our own: hook files for agents that read a whole directory of them, and small plugins for
agents that have no command hooks. A plugin only starts our command and never waits for it."""

from __future__ import annotations

import json

from . import __version__
from .agents import Agent

NOTE = "Written by `agent-awake install`, removed by `agent-awake uninstall`."

SEND_JS = """// {note}
import {{ spawn }} from "node:child_process"

// Tells agent-awake what this session does. Never waits, never throws.
const send = (event, session, cwd) => {{
  if (!session) return
  try {{
    const hook = spawn({command}, ["hook", "--agent", {agent}], {{ stdio: ["pipe", "ignore", "ignore"] }})
    hook.on("error", () => {{}})
    hook.stdin.on("error", () => {{}})
    hook.stdin.end(JSON.stringify({{ hook_event_name: event, session_id: String(session), cwd }}))
    hook.unref()
  }} catch {{}}
}}
"""

# OpenCode 1 and MiMo Code call server(), OpenCode 2 calls setup().
OPENCODE_JS = """
const WORDS = { "session.idle": "Stop", "session.error": "StopFailure", "session.deleted": "SessionEnd" }
const onEvent = (event, cwd) => {
  const data = event.properties ?? event.data ?? {}
  const busy = event.type === "session.status" && data.status?.type !== "idle"
  const word = busy ? "UserPromptSubmit" : WORDS[event.type]
  if (word) send(word, data.sessionID ?? data.info?.id, cwd)
}

export default {
  id: "agent-awake",
  async server({ directory }) {
    return {
      event: async ({ event }) => onEvent(event, directory),
      "tool.execute.after": async ({ sessionID }) => send("PostToolUse", sessionID, directory),
    }
  },
  async setup(ctx) {
    const cwd = ctx.location?.directory
    const stop = new AbortController()
    await ctx.session.hook("prompt", (event) => send("UserPromptSubmit", event.sessionID, cwd))
    await ctx.session.hook("context", (event) => send("PostToolUse", event.sessionID, cwd))
    await ctx.tool.hook("execute.after", (event) => send("PostToolUse", event.sessionID, cwd))
    void (async () => {
      try {
        for await (const event of ctx.event.subscribe({ signal: stop.signal })) onEvent(event, cwd)
      } catch {}
    })()
    return () => stop.abort()
  },
}
"""

PI_JS = """
export default function (pi) {
  const tell = (name, word) =>
    pi.on(name, (_event, ctx) => {
      send(word, ctx.sessionManager.getSessionId(), ctx.cwd)
    })
  tell("agent_start", "UserPromptSubmit")
  tell("tool_execution_end", "PostToolUse")
  tell("%s", "Stop")
  tell("session_shutdown", "SessionEnd")
}
"""

OPENCLAW_JS = """
export default {
  id: "agent-awake",
  name: "agent-awake",
  register(api) {
    const tell = (name, word) =>
      api.on(name, (event, ctx) => {
        send(word, ctx?.sessionKey ?? event?.sessionKey)
      })
    tell("after_tool_call", "PostToolUse")
    tell("session_end", "SessionEnd")
    // These two need the user's leave; without it OpenClaw skips them and a session counts for up to an hour.
    tell("llm_input", "UserPromptSubmit")
    tell("agent_end", "Stop")
  },
}
"""

HERMES_PY = '''"""{note}"""

import json
import subprocess

COMMAND = {command}
WORDS = {{
    "pre_llm_call": "UserPromptSubmit",
    "post_tool_call": "PostToolUse",
    "on_session_end": "Stop",
    "on_session_finalize": "SessionEnd",
}}


def _teller(word):
    def tell(session_id="", **_):
        """Tells agent-awake what this session does. Never waits for it, never fails."""
        if not session_id:
            return
        try:
            hook = subprocess.Popen(
                [COMMAND, "hook", "--agent", "hermes"],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            hook.stdin.write(json.dumps({{"hook_event_name": word, "session_id": str(session_id)}}).encode())
            hook.stdin.close()
        except OSError:
            pass

    return tell


def register(ctx):
    for name, word in WORDS.items():
        ctx.register_hook(name, _teller(word))
'''


def _json(document: dict) -> str:
    return json.dumps(document, indent=2, ensure_ascii=False) + "\n"


def _hook_file(agent: Agent) -> str:
    from .hookfiles import HOOK_TIMEOUT, hook_command, hook_entry

    if agent.id == "kiro":
        hooks: object = [
            {
                "name": f"agent-awake {event}",
                "trigger": event,
                "action": {"type": "command", "command": hook_command(agent.id, event)},
                "timeout": HOOK_TIMEOUT,
                "enabled": True,
            }
            for event in agent.events
        ]
        return _json({"version": "v1", "hooks": hooks})
    entries = {event: hook_entry(agent.id, event) for event in agent.events}
    if agent.id == "copilot":
        return _json({"version": 1, "hooks": {event: [entry] for event, entry in entries.items()}})
    return _json({"hooks": {event: [{"hooks": [entry]}] for event, entry in entries.items()}})


def _javascript(agent: Agent) -> str:
    from .hookfiles import launcher

    head = SEND_JS.format(note=NOTE, command=json.dumps(str(launcher())), agent=json.dumps(agent.id))
    body = {
        "opencode": OPENCODE_JS,
        "mimo": OPENCODE_JS,
        "pi": PI_JS % "agent_settled",
        "omp": PI_JS % "agent_end",
        "openclaw": OPENCLAW_JS,
    }[agent.id]
    return head + body


def render(agent: Agent, name: str, directory: str) -> str:
    """The content of one of the agent's own files. `directory` is where it will be."""
    from .hookfiles import launcher

    base = name.rsplit("/", 1)[-1]
    if base in ("agent-awake.json", "hooks.json"):
        return _hook_file(agent)
    if base.endswith(".js"):
        return _javascript(agent)
    if base == "__init__.py":
        return HERMES_PY.format(note=NOTE, command=json.dumps(str(launcher())))
    about = "Keeps the Mac awake while the agent works"
    if base == "plugin.yaml":
        return f'# {NOTE}\nname: agent-awake\nversion: "{__version__}"\ndescription: {about}\n'
    if base == "openclaw.plugin.json":
        return _json(
            {
                "id": "agent-awake",
                "name": "agent-awake",
                "description": about,
                "configSchema": {"type": "object", "additionalProperties": False},
            }
        )
    package = {"name": "agent-awake", "version": __version__, "description": about, "private": True, "type": "module"}
    if agent.id == "openclaw":
        return _json({**package, "openclaw": {"extensions": ["./index.js"]}})
    if base == "package.json":  # DeepSeek Harness: its own bridge runs our hooks.json
        bridge = "@deepseek-ai/dsh-hooks-claude-code"
        return _json(
            {**package, "dependencies": {bridge: "latest"}, "dsh": {"bundle": {"patch": "./cordis.patch.yml"}}}
        )
    row = {"id": "agent-awake", "name": "@deepseek-ai/dsh-hooks-claude-code"}
    config = json.dumps({"configPath": f"{directory}/hooks.json"})
    return f"# {NOTE}\n- insert:\n    - id: {row['id']}\n      name: '{row['name']}'\n      config: {config}\n"
