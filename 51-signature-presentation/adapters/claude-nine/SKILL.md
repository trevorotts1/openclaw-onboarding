---
name: signature-presentation
description: Run the signature-presentation deck skill (Skill 51) from the claude-nine CLI in ANY cwd. Invokes bin/presentation, which runs the department's canonical door — no other path exists.
---

# Signature Presentation — claude-nine adapter

Invoke the packaged entry from any session cwd:

    ~/.claude-nine/skills/signature-presentation/bin/presentation \
        --run-dir <RUN_DIR> --slides slides.json --out out.pptx

(On boxes where the skill installs elsewhere, use that tree's
`bin/presentation` — the wrapper always resolves its own dir first. One skill
folder per host carries the plugin file: `signature-presentation`.)

`bin/presentation` sources the platform secrets with `set -a`, refuses if the
Presentations department is not materialized, and execs
`presentation-canonical-entry.sh` — the single sanctioned door — passing your
args through and returning its exit code.

## Starting a run with the new runner

The runner door lives at `scripts/runner/doors/claude.py`. Start the runner in
the background on the run folder; it reads the local router address this
session already uses (`ANTHROPIC_BASE_URL` in the claude-nine settings) and
sends every writing call straight to that router — a `ds/` DeepSeek Direct
model first, an OpenRouter model second. Never use helper agents for bulk
writing (prompt writing, slide copy, speech): each piece is one direct writer
call. Helper agents are only for a few judgment jobs.

Show the person where things stand:

- **Progress** — the short line the run folder gives you, the same line the card
  and the progress page show.
- **Decisions** — show each open question with the host's own question box when
  it is there. Always print the choices ("Type A, B or C.") and the decision
  page link under it; the printed choices are the fallback until the installed
  build confirms the question-box tool name (`AskUserQuestion`).
- **When nobody is typing** — a decision that opens while the session is idle
  or closed sends a system notification on the computer carrying the decision
  page link ("Your deck needs you. Tap to answer."). The link works with or
  without a session: the first answer wins, and every other place shows
  "Already answered: B."
- **Errors** — show the three-part plain message from the department's message
  file: what happened, what to do, and what happens next.

Notify (supervised relay, PRES-052): if `openclaw` is absent from PATH and
`PRESENTATION_NOTIFY_CMD` is unset, the wrapper exports the file-queue
transport (`working/outbox.jsonl` — typed rows: company/presentation/run/
task/stage/event id, revision, delivery state, lease, retry deadline,
acknowledgement). Supervise from job start, not at finish: poll the event
viewer while the engine runs —

    python3 ~/.claude-nine/skills/signature-presentation/bin/presentation-cli status --run-dir <RUN_DIR>

— which prints the run state, one progress line, every open question and the
newest error before final output. QUEUED IS NOT DELIVERED: a queued
row never certifies the client was notified — only a recorded acknowledgement
(local vs Command Center tracked separately) does. Transport readiness is
probed, never assumed from an installed executable: an installed-but-unready
OpenClaw gateway reports NOT READY. Use the requested local host channel by
default; never borrow Telegram credentials and never send to another client.
Set `PRESENTATION_NOTIFY_CMD` to override.

Methodology + gates: read `SKILL.md` at the skill root. The adapter changes
HOW you invoke, never WHAT the fail-closed gates enforce.
