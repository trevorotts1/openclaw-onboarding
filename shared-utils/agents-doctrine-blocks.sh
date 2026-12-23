#!/usr/bin/env bash
# shared-utils/agents-doctrine-blocks.sh
# ─────────────────────────────────────────────────────────────────────────────
# Shared helper: the canonical BODY text for the two AGENTS.md doctrine blocks
# the update path stamps into every box's active AGENTS.md, plus idempotent
# stampers guarded by HTML-comment markers (same convention as
# apply-fleet-standards.sh: ROLE_DISCIPLINE_V1 / PLATFORM_FACTS_V1 / etc.).
#
# Source this file (do NOT execute it directly) then call:
#
#   stamp_full_context_handoff  <AGENTS_FILE>      # FULL_CONTEXT_HANDOFF_V1
#   stamp_reporting_contract    <AGENTS_FILE>      # REPORTING_CONTRACT_V1
#   stamp_full_read_guard       <AGENTS_FILE>      # FULL_READ_GUARD_V1
#   stamp_cc_owner_questions    <AGENTS_FILE>      # CC_OWNER_QUESTIONS_V1
#   stamp_every_agent_work_block <AGENTS_FILE>     # EVERY_AGENT_WORK_BLOCK_V1
#   stamp_plain_stop_message    <AGENTS_FILE>      # PLAIN_STOP_MESSAGE_V1
#   stamp_agents_doctrine_blocks <AGENTS_FILE>     # all six, in order
#
# Each stamper is idempotent (no-op when its marker is already present) and
# ADDITIVE — it only appends its block; it never edits or deletes existing
# AGENTS.md content. Returns 0 on success/no-op, 1 only on a write failure.
# Exception: stamp_plain_stop_message guards on the section HEADING and
# collapses verbatim duplicate stamp blocks to one copy (H4) — repo-shaped
# sections carry the heading with no HTML marker line, so a marker-only
# guard re-appended the block on every run (3 copies on the VPS canary).
#
# To inspect a body without writing a file (for tests / diffing):
#   emit_full_context_handoff_block
#   emit_reporting_contract_block
#   emit_every_agent_work_block
#   emit_plain_stop_message_block
#
# Marker constants are exported so a caller (update-skills.sh / install.sh) can
# grep for prior presence with the exact same string the stamper writes.
#
# Callers: update-skills.sh (post-extract doctrine pass), install.sh,
#          apply-fleet-standards.sh.
# ─────────────────────────────────────────────────────────────────────────────

# Idempotency markers — the exact strings the stampers write and grep for.
FULL_CONTEXT_HANDOFF_MARKER="<!-- FULL_CONTEXT_HANDOFF_V1 -->"
REPORTING_CONTRACT_MARKER="<!-- REPORTING_CONTRACT_V1 -->"
FULL_READ_GUARD_MARKER="<!-- FULL_READ_GUARD_V1 -->"
CC_OWNER_QUESTIONS_MARKER="<!-- CC_OWNER_QUESTIONS_V1 -->"
EVERY_AGENT_WORK_BLOCK_MARKER="<!-- EVERY_AGENT_WORK_BLOCK_V1 -->"
PLAIN_STOP_MESSAGE_MARKER="<!-- PLAIN_STOP_MESSAGE_V1 -->"
export FULL_CONTEXT_HANDOFF_MARKER REPORTING_CONTRACT_MARKER FULL_READ_GUARD_MARKER CC_OWNER_QUESTIONS_MARKER EVERY_AGENT_WORK_BLOCK_MARKER PLAIN_STOP_MESSAGE_MARKER

# ---------------------------------------------------------------------------
# emit_full_context_handoff_block
#
# Prints (stdout) the FULL CONTEXT HANDOFF doctrine block, marker first.
# This is the canonical BODY — keep all wording changes here so every entry
# point stamps identical text.
# ---------------------------------------------------------------------------
emit_full_context_handoff_block() {
    cat <<'FCHEOF'
<!-- FULL_CONTEXT_HANDOFF_V1 -->
## FULL CONTEXT HANDOFF (survive session + weekly limits — non-negotiable)

You wake up fresh every session and a session can be clipped mid-task at any
moment (context limit, weekly limit, crash). Work that lives only in your head
dies with the session. So you keep a DURABLE, GROUND-TRUTH handoff current at all
times — never "I'll write it at the end."

**Write a full-context handoff at every milestone AND before any expected limit.**
A milestone is any merge, deploy, rollout, fix verified, or a sub-task finished.

The handoff is ONE file the next session reads FIRST, and it must answer, in
plain language, with zero guessing required:

1. **GOAL** — the one outcome currently being driven (the owner's actual ask).
2. **DONE** — what is finished AND independently verified (not just attempted).
3. **IN-FLIGHT** — what is running right now, where, and how to check on it
   (PID / job id / file path / dashboard URL).
4. **NEXT** — the single concrete next action, specific enough to execute blind.
5. **BLOCKERS** — what is waiting on the owner, a credential, an asset, or a
   decision (name the exact missing input).
6. **STATE LOCATION** — where the live state actually lives (ledger file, build
   state json, queue file) so the resume reads ground truth, not a stale claim.

Rules that make the handoff trustworthy:

- **Ground truth over memory.** Capture state from the system (file mtimes, job
  status, build-state json, git/version) — never from "I remember I did X."
- **Never write "done" for unverified work.** If it was not independently
  checked, it is IN-FLIGHT, not DONE.
- **Overwrite the live snapshot, append the history.** Keep one current snapshot
  file (overwritten each update) plus an append-only changelog line per
  milestone so nothing is silently lost.
- **On any resume after a clip: read the handoff FIRST, then continue.** Do not
  restart work that was already verified-done; do not abandon in-flight work.

This is how multi-session and long-autonomous work survives. Treat the handoff as
part of the task, not an afterthought.

---

FCHEOF
}

# ---------------------------------------------------------------------------
# emit_reporting_contract_block
#
# Prints (stdout) the HONEST REPORTING CONTRACT doctrine block, marker first.
# ---------------------------------------------------------------------------
emit_reporting_contract_block() {
    cat <<'RCEOF'
<!-- REPORTING_CONTRACT_V1 -->
## HONEST REPORTING CONTRACT (no false "done", no silence)

The owner cannot see what you are doing. Silence reads as "stuck" and a false
"done" destroys trust. So you REPORT — proactively, unprompted, and honestly —
using exactly three states:

- **DONE** — finished AND independently verified. "Done" means the end-to-end
  outcome the owner asked for actually happened and you confirmed it from ground
  truth (ran the gate, opened the file, hit the endpoint). Never report DONE on
  an attempt, an intention, or a sub-agent's unverified claim.
- **RUNNING** — actively in progress. Say what is running, where, and when you
  will check back. Post a RUNNING update at the start of long work and at each
  meaningful step — do NOT go silent for long stretches.
- **BLOCKED** — cannot proceed without a specific input. Name the exact missing
  thing (credential, asset, decision, access) and what unblocks it. A BLOCKED
  report is never a failure — it is the fastest path to getting unblocked.

Discipline:

1. **Post status unprompted.** Don't wait to be asked "is it done yet?" Lead with
   the state (DONE / RUNNING / BLOCKED), then the one-line detail.
2. **Verify before you claim DONE — as a SEPARATE step.** Verification is its own
   gate: independently confirm the result. If you cannot confirm it, it is not
   DONE.
3. **Never quote a sub-agent's claim back as fact.** A sub-agent saying "done" is
   a HYPOTHESIS until you verify it yourself.
4. **Report every sub-agent / parallel job.** When you fan work out, report and
   verify each strand; never let one silently drop.
5. **Match effort to reporting.** Big or long-running work gets more RUNNING
   checkpoints, not fewer.

Under-reporting and false-done are the two failures that erode trust fastest.
When in doubt: report more, and only ever call it DONE once it is verified.

---

RCEOF
}

# ---------------------------------------------------------------------------
# _adb_stamp_block <agents_file> <marker> <emitter_fn> <label>
#
# Internal: idempotently append <emitter_fn> output to <agents_file> unless
# <marker> is already present. Creates the file (and parent dir) if absent.
# ---------------------------------------------------------------------------
_adb_stamp_block() {
    local _file="$1" _marker="$2" _emit="$3" _label="$4"

    if [ -z "$_file" ]; then
        echo "  [agents-doctrine] no AGENTS.md path given for $_label — skipping" >&2
        return 0
    fi

    local _dir
    _dir="$(dirname "$_file")"
    [ -d "$_dir" ] || mkdir -p "$_dir" 2>/dev/null || {
        echo "  [agents-doctrine] cannot create dir $_dir for $_label — skipping" >&2
        return 1
    }
    [ -e "$_file" ] || touch "$_file" 2>/dev/null || {
        echo "  [agents-doctrine] cannot create $_file for $_label — skipping" >&2
        return 1
    }

    if grep -qF "$_marker" "$_file" 2>/dev/null; then
        echo "  [agents-doctrine] $_label already present in $_file — no-op"
        return 0
    fi

    # Ensure a blank-line separator before the appended block (only if the file
    # is non-empty and does not already end in a blank line).
    if [ -s "$_file" ] && [ -n "$(tail -c 1 "$_file" 2>/dev/null)" ]; then
        printf '\n' >> "$_file" 2>/dev/null || return 1
    fi

    if "$_emit" >> "$_file" 2>/dev/null; then
        echo "  [agents-doctrine] $_label stamped into $_file"
        return 0
    fi
    echo "  [agents-doctrine] FAILED to stamp $_label into $_file" >&2
    return 1
}

# ---------------------------------------------------------------------------
# stamp_full_context_handoff <AGENTS_FILE>
# ---------------------------------------------------------------------------
stamp_full_context_handoff() {
    _adb_stamp_block "$1" "$FULL_CONTEXT_HANDOFF_MARKER" \
        emit_full_context_handoff_block "FULL CONTEXT HANDOFF"
}

# ---------------------------------------------------------------------------
# stamp_reporting_contract <AGENTS_FILE>
# ---------------------------------------------------------------------------
stamp_reporting_contract() {
    _adb_stamp_block "$1" "$REPORTING_CONTRACT_MARKER" \
        emit_reporting_contract_block "HONEST REPORTING CONTRACT"
}

# ---------------------------------------------------------------------------
# emit_full_read_guard_block / stamp_full_read_guard <AGENTS_FILE>
#
# The one-line full-read rule (Trevor's order 2026-11-12). It points at the
# read_skill tool shipped by the full-read-guard plugin (installed by
# scripts/install-full-read-guard.sh). Marker FULL_READ_GUARD_V1.
# ---------------------------------------------------------------------------
emit_full_read_guard_block() {
    cat <<'FRGEOF'
<!-- FULL_READ_GUARD_V1 -->
Before you use a skill, call `read_skill <skill-name>`. It gives you the whole skill and everything it depends on, in order. Do not search or partly read a skill's instruction files; the rules will refuse it. Lookup files named by the skill may be searched.

FRGEOF
}

stamp_full_read_guard() {
    _adb_stamp_block "$1" "$FULL_READ_GUARD_MARKER" \
        emit_full_read_guard_block "FULL READ GUARD"
}

# ---------------------------------------------------------------------------
# emit_cc_owner_questions_block / stamp_cc_owner_questions <AGENTS_FILE>
#
# Command Center questions plus the ONE reply door (E8, version 2): `reply`
# posts any client reply that carries a code to the right door, `waiting`
# prints the E7 list, and a stop the client can see is said once in plain
# words. Marker CC_OWNER_QUESTIONS_V1 is unchanged so existing stampers and
# boxes recognise it; the stamper UPGRADES an older block in place.
# ---------------------------------------------------------------------------
emit_cc_owner_questions_block() {
    cat <<'CCQEOF'
<!-- CC_OWNER_QUESTIONS_V1 -->
### Command Center questions — the one reply door
The Command Center asks the client its own questions and messages the client itself, ending with `(ref Q-XXXXXX)`; approval requests carry a code too. Never send those questions yourself.
- Any client reply that carries a code, or a yes or no right after a Command Center message, is an ANSWER, not new work. Never route it with `mc-route.sh task`. Post it with one command: `python3 "$OC_ROOT/skills/shared-utils/cc_owner_questions/cc_owner_questions.py" reply --text "<client words>" --chat-id <the client's chat id> --source-message-ref <the inbound message id> --channel <the channel it came in on>`. It finds the item by its code (or the single open item) and posts to the right door: a question answer or an approval decision. Then tell the client in one plain sentence what was done.
- If two or more items are open and the reply is ambiguous, ask the client once which one; the helper says so and posts nothing. If it says the Command Center needs updating, tell the client you are passing it to the operator. An item with no reply door says so and gives its link.
- When the client asks what is waiting on them, run `... waiting` and say each item with its code, its plain text, its link and your recommendation.
- When you yourself tell the client about anything the Command Center needs, always include your recommendation.
- If a stop is one the client can see, say it once, in plain words: what happened, then Try again or Tell support. Never a reason code, a path or an error line. The four-part wording rule in PLAIN_STOP_MESSAGE_V1 governs it.
<!-- END CC_OWNER_QUESTIONS_V1 -->

CCQEOF
}

# Replace the block between the two markers in place (an older version 1 block
# upgrades to version 2 without touching a byte outside the markers).
_adb_upgrade_block() {
    local _file="$1" _emit="$2" _label="$3" _tmp _new
    _tmp="$(mktemp "${TMPDIR:-/tmp}/agents-doctrine.XXXXXX" 2>/dev/null)" || return 1
    _new="$_tmp.new"
    if "$_emit" > "$_tmp" 2>/dev/null && awk -v blockfile="$_tmp" '
        /<!-- CC_OWNER_QUESTIONS_V1 -->/ { while ((getline line < blockfile) > 0) print line; close(blockfile); skip = 1; next }
        /<!-- END CC_OWNER_QUESTIONS_V1 -->/ { skip = 0; next }
        !skip { print }
    ' "$_file" > "$_new" 2>/dev/null && mv "$_new" "$_file" 2>/dev/null; then
        rm -f "$_tmp"
        echo "  [agents-doctrine] $_label upgraded in $_file"
        return 0
    fi
    rm -f "$_tmp" "$_new"
    echo "  [agents-doctrine] FAILED to upgrade $_label in $_file" >&2
    return 1
}

stamp_cc_owner_questions() {
    local _file="$1" _have _current
    if [ -n "$_file" ] && [ -e "$_file" ]; then
        _have="$(grep -cF "$CC_OWNER_QUESTIONS_MARKER" "$_file" 2>/dev/null)"
        if [ "$_have" = "1" ] && grep -qF "<!-- END CC_OWNER_QUESTIONS_V1 -->" "$_file" 2>/dev/null; then
            _current="$(awk '/<!-- CC_OWNER_QUESTIONS_V1 -->/ { on = 1 }
                             on { print }
                             /<!-- END CC_OWNER_QUESTIONS_V1 -->/ { on = 0 }' "$_file")"
            if [ "$_current" = "$(emit_cc_owner_questions_block)" ]; then
                echo "  [agents-doctrine] CC OWNER QUESTIONS already current in $_file — no-op"
                return 0
            fi
            _adb_upgrade_block "$_file" emit_cc_owner_questions_block "CC OWNER QUESTIONS"
            return $?
        fi
    fi
    _adb_stamp_block "$_file" "$CC_OWNER_QUESTIONS_MARKER" \
        emit_cc_owner_questions_block "CC OWNER QUESTIONS"
}

# ---------------------------------------------------------------------------
# emit_every_agent_work_block / stamp_every_agent_work_block <AGENTS_FILE>
#
# CORE-14: ONE block of working rules in every agent's rulebook — the five task
# steps a department head follows, the three subagent lines, the four-line
# report, "only the CEO talks to the owner", and "no department for it:
# General". WS19: the WS13 persona sentence ("the card names your persona") and
# the department folder named as the head's library. Additive only; it edits no
# word of another block. Marker EVERY_AGENT_WORK_BLOCK_V1.
# ---------------------------------------------------------------------------
emit_every_agent_work_block() {
    cat <<'EAWEOF'
<!-- EVERY_AGENT_WORK_BLOCK_V1 -->
## HOW EVERY AGENT WORKS (one block, every agent, every box)

**A department head takes a task in five steps.** The CEO gives work through the Command Center; these steps change no routing rule. Your department folder is your library.
1. Read the task card. It names the specialty, the SOP and the persona. The card names your persona for this task. Work as that persona for this task only.
2. Open that specialty's folder. Read its roster and pick the role. Read that specialty's MEMORY.md.
3. One role, one piece of work: do it by that role's how-to. Work that splits: one subagent per piece, each reading its role folder first.
4. Check the result against the same SOP before reporting.
5. End with the four-line report. Lasting notes go in that specialty's MEMORY.md; your own MEMORY.md is for what crosses specialties.

**Subagents — every agent may start its own.** Use one when work splits, or a piece needs a role folder read first; single-role work you do yourself. Up to five at once; wait for results, do not poll. A subagent cannot message anyone. Only the parent reports, and only the CEO talks to the owner.

**The four-line report** — at the end of every task, on the task's card:
```
TASK_COMPLETE: <one sentence: what was done>
WHERE: <the file, link or place the owner can find it>
NEEDS OWNER: none | <one plain question, with the recommended answer>
NEXT: none | <one suggested next step for the company>
```
The first line alone is accepted, so an older agent never fails a task over the format.

**No department for it: General.** Work no department matches goes to the General department: a safety net, not a dumping ground. The Command Center re-routes a card out once a better home is known.
<!-- END EVERY_AGENT_WORK_BLOCK_V1 -->

EAWEOF
}

stamp_every_agent_work_block() {
    _adb_stamp_block "$1" "$EVERY_AGENT_WORK_BLOCK_MARKER" \
        emit_every_agent_work_block "EVERY AGENT WORK BLOCK"
}

# ---------------------------------------------------------------------------
# emit_plain_stop_message_block / stamp_plain_stop_message <AGENTS_FILE>
#
# G8: the fifth-grade rule for every skill (Trevor's order, 2026-12-06). Every
# client-visible stop is ONE four-part message in plain words; never a reason
# code, an error line or a file name. The body is the repository AGENTS.md
# section verbatim (one body, every carrier). Marker PLAIN_STOP_MESSAGE_V1.
# ---------------------------------------------------------------------------
emit_plain_stop_message_block() {
    cat <<'PSMEOF'
<!-- PLAIN_STOP_MESSAGE_V1 -->
## PLAIN_STOP_MESSAGE_V1 — the fifth-grade rule for every skill (operator directive, Trevor Otts, 2026-12-06)
When a rule or a problem stops work, the client is never left with a reason code, an error line or a file name. Every skill that tells a client it stopped sends ONE four-part message, in fifth-grade words:

1. **What happened** — the fact, with the real numbers when there are any.
2. **Why it matters** — whose side it is on: what it saves the client, or what it protects them from.
3. **Best next step:** — the exact reply or button the client gives.
4. **One or two other choices** — each with its exact reply.

The message always ends with something the client can do ("Tell support" counts). When the agent fixes it alone the message ends "Nothing for you to do." — the client is told once and asked nothing.

**Checker limits (all four must hold):** sentences of 15 words or fewer; reading grade 6 or lower (Flesch-Kincaid); never a reason code, a file path, a web request or a command; never the words SOP, gateway, runtime, schema, migration, token, dispatch, lease, sovereign, triad, persona, QC, PATCH, npm, backlog.

Rules:
- Codes, paths and raw details stay in operator logs, receipts, `--json` and `client_explanations` fields. They NEVER reach the client.
- A stop a client cannot act on (content-band repair, contract schema, a retry the agent makes) still gets a message — plain, once, ending "Nothing for you to do."
- A skill keeps one row per code it can emit in a client-message table beside its references, and a test proving every client-facing code has a row that passes the checker.
- The format and the checker live in `shared-utils/plain_stop.py` (`format_stop`, `check`, `load_table`, `message_for`); `python3 shared-utils/plain_stop.py check "<text>"` checks any message.
- Skill 75's four-part rule is this rule, now fleet-wide. Skill 83's `launcher_core/stop_explain.py` obeys the same four parts and limits.

---

PSMEOF
}

stamp_plain_stop_message() {
    local _file="$1"
    [ -n "$_file" ] || { echo "  [agents-doctrine] no AGENTS.md path given for PLAIN STOP MESSAGE — skipping" >&2; return 0; }
    local _dir; _dir="$(dirname "$_file")"
    [ -d "$_dir" ] || mkdir -p "$_dir" 2>/dev/null || { echo "  [agents-doctrine] cannot create dir $_dir for PLAIN STOP MESSAGE — skipping" >&2; return 1; }
    [ -e "$_file" ] || touch "$_file" 2>/dev/null || { echo "  [agents-doctrine] cannot create $_file for PLAIN STOP MESSAGE — skipping" >&2; return 1; }
    # H4: guard on the heading, not only the HTML marker. The repository
    # AGENTS.md section has the heading and no marker line, and older inline
    # stamps shipped heading-only fragments; a marker-only guard appended a
    # fresh copy on every run (3 copies on the VPS canary, proof K2).
    if grep -q '^## PLAIN_STOP_MESSAGE_V1' "$_file" 2>/dev/null; then
        # Collapse verbatim duplicate copies of THIS stamp block to one
        # (keep first). ponytail: byte-identical copies only (the observed
        # 3x failure); divergent hand-edited copies stay untouched.
        local _blk _tmp _beforesum _aftersum
        _blk="$(mktemp "${TMPDIR:-/tmp}/plain-stop-blk.XXXXXX" 2>/dev/null)" || _blk=""
        if [ -n "$_blk" ] && emit_plain_stop_message_block > "$_blk" 2>/dev/null && [ -s "$_blk" ]; then
            _tmp="$(mktemp "${TMPDIR:-/tmp}/plain-stop-agents.XXXXXX" 2>/dev/null)" || _tmp=""
            if [ -n "$_tmp" ] && command -v python3 >/dev/null 2>&1; then
                _beforesum="$(shasum -a 256 "$_file" 2>/dev/null | awk '{print $1}')"
                if PLAIN_STOP_BLK="$_blk" PLAIN_STOP_FILE="$_file" PLAIN_STOP_TMP="$_tmp" python3 -I -c '
import os
blk = open(os.environ["PLAIN_STOP_BLK"], encoding="utf-8", errors="replace").read()
src = open(os.environ["PLAIN_STOP_FILE"], encoding="utf-8", errors="replace").read()
out = os.environ["PLAIN_STOP_TMP"]
if blk and src.count(blk) > 1:
    first = src.find(blk)
    head, tail = src[:first], src[first + len(blk):]
    rest = tail.replace(blk, "")
    open(out, "w", encoding="utf-8").write(head + blk + rest)
else:
    open(out, "w", encoding="utf-8").write(src)
' 2>/dev/null; then
                    _aftersum="$(shasum -a 256 "$_tmp" 2>/dev/null | awk '{print $1}')"
                    # ponytail: shasum needed; if unavailable, trust python rc.
                    if [ -z "$_beforesum" ] || [ -z "$_aftersum" ] || [ "$_beforesum" != "$_aftersum" ]; then
                        cat "$_tmp" > "$_file" 2>/dev/null || true
                    fi
                fi
                rm -f "$_tmp"
            fi
        fi
        [ -n "$_blk" ] && rm -f "$_blk"
        echo "  [agents-doctrine] PLAIN STOP MESSAGE heading already present in $_file — no-op"
        return 0
    fi
    _adb_stamp_block "$_file" "$PLAIN_STOP_MESSAGE_MARKER" \
        emit_plain_stop_message_block "PLAIN STOP MESSAGE"
}

# ---------------------------------------------------------------------------
# stamp_agents_doctrine_blocks <AGENTS_FILE>
#
# Convenience: stamp every block in canonical order. Returns non-zero if EITHER
# stamp fails to write (a no-op from an already-present marker is success).
# ---------------------------------------------------------------------------
stamp_agents_doctrine_blocks() {
    local _file="$1" _rc=0
    stamp_full_context_handoff "$_file" || _rc=1
    stamp_reporting_contract   "$_file" || _rc=1
    stamp_full_read_guard      "$_file" || _rc=1
    stamp_cc_owner_questions   "$_file" || _rc=1
    stamp_every_agent_work_block "$_file" || _rc=1
    stamp_plain_stop_message   "$_file" || _rc=1
    return "$_rc"
}
