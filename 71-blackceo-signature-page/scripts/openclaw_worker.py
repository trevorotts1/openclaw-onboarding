"""How this box's OpenClaw starts one worker session (swarm_runner.py and visual_repair.py ask here).

From OpenClaw 2026.8.1, `openclaw agent --local` refuses to start while the box's Gateway runs, and
`openclaw agent exec` (new in that same version) runs beside it, in a session of its own. An older
OpenClaw has no `exec`; there `--local` still runs beside the Gateway. Neither sends to a chat.
"""
import subprocess

EXEC = "/usr/bin/env OPENCLAW_SESSION_ID=%s openclaw agent exec --message-file {brief}"
LOCAL = "openclaw agent --local --session-id %s --message-file {brief}"
TOO_OLD = "this box's OpenClaw is too old to start a page worker; update OpenClaw to 2026.8.1 or newer"


class TooOld(Exception):
    pass


def command(session):
    """The command for this box's OpenClaw; `session` is the placeholder that names the session.
    An older OpenClaw answers this question with the help of plain `agent`."""
    try:
        asked = subprocess.run(["openclaw", "agent", "exec", "--help"], text=True, capture_output=True,
                               stdin=subprocess.DEVNULL, timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        return EXEC % session  # no answer: the start itself then says what is wrong
    if asked.returncode or "agent exec" in asked.stdout:
        return EXEC % session
    if "--local" in asked.stdout and "--message-file" in asked.stdout:
        return LOCAL % session
    raise TooOld(TOO_OLD)
