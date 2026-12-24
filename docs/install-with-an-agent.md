# Install agent-awake with an agent

For people: paste this into your agent.

```text
Install agent-awake on this Mac: read https://raw.githubusercontent.com/iosyyy/agent-awake/main/docs/install-with-an-agent.md and follow it.
```

Everything below is for the agent.

## Steps

1. Check that this is a Mac and that `python3 --version` says 3.9 or later. If Python is missing, ask the user to run
   `xcode-select --install`, and stop until they have.
2. Get the code into a new folder, and stay in it:

   ```sh
   cd "$(mktemp -d)" && git clone --depth 1 https://github.com/iosyyy/agent-awake.git && cd agent-awake
   ```

3. Run `./bin/agent-awake install --dry-run`. It writes nothing. Tell the user in one or two sentences which files would
   change: the hook files of the agents it found, and one launchd job of their own user.
4. When the user agrees, run `./bin/agent-awake install`. Add `--agent NAME` for each agent if they
   do not want all of them; the names are in [agents.md](agents.md).
5. Run `~/.local/share/agent-awake/bin/agent-awake status` and report what it says under `installed`, `PROBLEM` and
   `TO DO`. The clone is not needed any more.

## Rules

- **Never trust the Codex hooks for the user**, neither by editing `config.toml` nor by starting Codex with a flag that
  skips the question. If `status` shows `TO DO`, ask the user to do it: `/hooks` in Codex, or Settings > Hooks in its app.
- Some other agents also show `TO DO`, with a command. Show it to the user and run it only if they agree.
- If `install` refuses, it has changed nothing. Show the user its message; do not work around it by editing hook files or
  deleting anything. "Another copy" means that hooks of an older setup are still there. Ask the user; if they agree, `--replace-other-copy`
  puts ours in their place. The older program and its launchd job stay, so tell the user about them.
- Do not use `sudo`, do not change `pmset`, and do not turn on `closed_lid` or run `lid-guard allow`. These are
  experimental and the user's own decision.
- To undo everything: `~/.local/share/agent-awake/bin/agent-awake uninstall`.
