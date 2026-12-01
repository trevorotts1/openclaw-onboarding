# full-read-pin (Mac keeper)

Keeps the FULL-READ, NO-SKIP RULE as the first and the last block of every agent
AGENTS.md between onboarding rolls.

- `install-full-read-pin.sh` installs the user LaunchAgent `com.openclaw.full-read-pin`
  (no sudo). It regenerates `WatchPaths` from `pin-full-read-rule.py --list` on every run,
  so a newly registered agent workspace is watched after the next roll.
- The agent runs `pin-full-read-rule.py --all` on a change to a watched AGENTS.md and every
  300 seconds. A second run after its own write is a no-op, so the watch does not loop.
- To adopt an already-running keeper under its own label instead of running a second one:
  `FULL_READ_PIN_LABEL=<label> bash install-full-read-pin.sh`.
- VPS, Docker and Contabo boxes do not use this; they get the command cron
  `agents-md-full-read-pin` from `scripts/ensure-pipeline-crons.sh`.
- Log: `~/.openclaw/logs/full-read-pin.log`.
