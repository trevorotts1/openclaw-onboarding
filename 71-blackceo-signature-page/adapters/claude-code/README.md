# Claude Code Adapter

Evaluate the packaged skill against the current Claude Code runtime without redesigning the BlackCEO methodology.

1. Verify the current Claude Code skill-discovery mechanism in the local install.
2. If the normal local skills root is `~/.claude/skills`, use the safe installer:

```bash
python3 scripts/install_local.py --runtime claude-code --dry-run
python3 scripts/install_local.py --runtime claude-code
```

On Windows, run the same commands with `py scripts/install_local.py --runtime claude-code` (add `--dry-run` first).

3. Confirm that the runtime discovers the skill and can load references/assets/scripts.
4. Run `python3 tests/test_scripts.py` (the bundled PDF test needs Pillow: `python3 -m pip install --user Pillow` on macOS, `py -m pip install Pillow` on Windows).
5. Record any compatibility-only changes in the evaluation report.

Do not overwrite an existing target. Do not add credentials to the skill folder.

## Swarm spawn contract

How `scripts/swarm_runner.py` spawns one worker per item under Claude Code (the general contract lives in `references/runtime-adapters.md`, "Swarm spawn contract"):

- **Spawn mechanism.** One Claude Code subagent per item, spawned with the text of the rendered brief as its prompt. The runner's template (runtime name `claude-code`, overridable per host): `claude --print --session-id {session_uuid} {brief_text}`. The runner fills in both values itself, with no shell: `{brief_text}` is the brief's whole text, passed as one argument. Each subagent gets its own session and works only its item's expected outputs.
- **Session-id capture.** The runner makes a new random UUID for every start (a retry and a review too), passes it as `--session-id`, and stores that UUID per item as the session, whatever the subagent prints. Review stamping uses the reviewing subagent's stored session id.
- **Exit-status observation.** The runner observes the subagent process exit code directly: 0 finished, 2 transport failure, 3 validation or content failure, other nonzero treated as validation lane, timeout kill is the timeout lane.
- **Credential boundary.** Subagents inherit the environment of the Claude Code process the runner launched, which is the client's own environment on the client's own box. The adapter never injects another client's keys or the operator's personal credentials into a subagent.
- **swarm_mode declaration.** Runs under this adapter declare `swarm_mode: swarm` in `private/runner-state.json` when subagents actually spawned in parallel.
- **Sequential fallback.** Where isolated subagent spawning is unavailable (a harness build without subagent support, or the operator's choice), the runner declares the fallback in `private/runner-fallback.json` in the format `references/runtime-adapters.md` specifies, runs items one at a time through the same briefs and gate commands, and declares `swarm_mode: sequential-fallback`. Reviews performed by the same session that authored an item are stamped SELF-REVIEWED; the fallback never presents them as independent.
