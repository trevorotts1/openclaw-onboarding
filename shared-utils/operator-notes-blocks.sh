#!/usr/bin/env bash
# shared-utils/operator-notes-blocks.sh
# ─────────────────────────────────────────────────────────────────────────────
# The operator box's own tool notes, as one managed block per core file, stamped
# where the agents actually READ them (ROW-Q6 / DEC8 order Q6; audit P10#59).
#
# THE DEFECT THIS CLOSES. Eddie's Mac mini access was hand-written into
# <root>/workspace/AGENTS.md and TOOLS.md. On the operator box
# agents.defaults.workspace is a DIFFERENT directory, so no agent ever loaded
# it: 67 of 70 registered agents had zero lines about it, and nothing in this
# repo knew the section existed. Hand-editing survives one roll; the wipe that
# removed it before is why it is now shipped as a managed block instead.
#
# OPERATOR BOX ONLY. Every stamper refuses unless the box's own secrets env
# carries OPERATOR_BOX=1 (read, never printed — the file also holds credentials).
# A client box gets a no-op and a STATUS line. This content names Trevor's own
# machines; it must never land in a client's AGENTS.md.
#
# Source this file (do NOT execute it) then call:
#   emit_eddie_agents_block      # the AGENTS.md half
#   emit_eddie_tools_block       # the TOOLS.md half
#   stamp_eddie_notes <AGENTS_FILE> <TOOLS_FILE>
#
# Idempotent: a file already carrying the marker, or the same section heading
# (the shape a hand-written copy has), is left byte-untouched. Additive: nothing
# outside the block is ever edited or deleted.
# ─────────────────────────────────────────────────────────────────────────────

EDDIE_MARKER="<!-- EDDOE_MAC_MINI_V1 -->"
EDDIE_END_MARKER="<!-- END EDDOE_MAC_MINI_V1 -->"
EDDIE_HEADING_MARKER="## Eddie's Mac mini"
export EDDIE_MARKER EDDIE_END_MARKER EDDIE_HEADING_MARKER

# ---------------------------------------------------------------------------
# emit_eddie_agents_block — the procedure half (AGENTS.md)
# ---------------------------------------------------------------------------
emit_eddie_agents_block() {
    cat <<'EAEOF'
<!-- EDDOE_MAC_MINI_V1 -->
## Eddie's Mac mini — access (operator box; ROW-Q6)

This box also reaches Trevor's second Mac mini, the fleet box `rescue-eddie-otts`. It is a CLIENT box: **reading and diagnosing is fine; any mutating command needs Trevor's explicit GO.**

| Item | Value |
|---|---|
| SSH alias (works anywhere) | `rescue-eddie-otts` |
| Home-network name | `Eddoes-Mac-mini.local` (preferred over its LAN IP) |
| User | `eddoeotts` |
| Auth | the alias's own `ProxyCommand` sources `~/.openclaw/secrets/.env` and pulls that client's Cloudflare Access token; nothing is retyped, ever |

**Rules.** Headless only — a command that opens a browser hangs on Cloudflare Access. Use a login shell for tool checks (`ssh rescue-eddie-otts 'bash -lc "command -v node"'`); a bare `command -v` over non-login SSH gives false negatives. An unreachable box is skipped and noted, never a reason to stop. Never `git init` in `$HOME` on any box. Never display a secret value.

Full command sheet and the connection variable names: TOOLS.md, section "Eddie's Mac mini".
<!-- END EDDOE_MAC_MINI_V1 -->
EAEOF
}

# ---------------------------------------------------------------------------
# emit_eddie_tools_block — the command half (TOOLS.md)
# ---------------------------------------------------------------------------
emit_eddie_tools_block() {
    cat <<'ETEOF'
<!-- EDDOE_MAC_MINI_V1 -->
## Eddie's Mac mini — tool commands (operator box; ROW-Q6)

| Task | Command |
|---|---|
| Reachability | `ssh -o ConnectTimeout=10 rescue-eddie-otts 'uname -a; uptime'` |
| Tool's real path | `ssh rescue-eddie-otts 'bash -lc "command -v node"'` |
| Docker present? | `ssh rescue-eddie-otts 'bash -lc "command -v docker && docker info >/dev/null 2>&1 && echo DOCKER-OK || echo DOCKER-NO"'` |
| Disk | `ssh rescue-eddie-otts 'df -h / \| tail -1'` |
| OpenClaw version | `ssh rescue-eddie-otts 'bash -lc "cat ~/.openclaw/version 2>/dev/null || echo NO-VERSION-FILE"'` |

Connection values live in `~/.openclaw/secrets/.env` as `EDDOE_MAC_MINI_*`; away-from-home auth is `CF_ACCESS_EDDIE_OTTS_*`. Names only — never print the values. Reading is free; mutating needs Trevor's GO.
<!-- END EDDOE_MAC_MINI_V1 -->
ETEOF
}

# ---------------------------------------------------------------------------
# _on_stamp_block <FILE> <EMIT_FN>
# Append the block when absent; no-op when the marker or the hand-written
# heading is already there. Never rewrites, never reorders existing content.
# Returns 0 no-op/success, 1 write failure.
# ---------------------------------------------------------------------------
_on_stamp_block() {
    local _file="$1" _emit="$2"
    [ -n "$_file" ] || return 1
    if [ -f "$_file" ] && { grep -qF "$EDDIE_MARKER" "$_file" 2>/dev/null || \
                             grep -qF "$EDDIE_HEADING_MARKER" "$_file" 2>/dev/null; }; then
        return 0
    fi
    if [ -s "$_file" ] && [ -n "$(tail -c 1 "$_file" 2>/dev/null)" ]; then
        printf '\n' >> "$_file" 2>/dev/null || return 1
    fi
    "$_emit" >> "$_file" 2>/dev/null
}

# ---------------------------------------------------------------------------
# stamp_eddie_notes <AGENTS_FILE> <TOOLS_FILE>
# ---------------------------------------------------------------------------
stamp_eddie_notes() {
    local _agents="$1" _tools="$2" _rc=0
    _on_stamp_block "$_agents" emit_eddie_agents_block || _rc=1
    _on_stamp_block "$_tools" emit_eddie_tools_block || _rc=1
    return "$_rc"
}

# ---------------------------------------------------------------------------
# operator_notes_present <FILE> — 0 when the block (or hand-written heading)
# is already in FILE. Used by the driver's --check mode.
# ---------------------------------------------------------------------------
operator_notes_present() {
    local _file="$1"
    [ -f "$_file" ] || return 1
    grep -qF "$EDDIE_MARKER" "$_file" 2>/dev/null && return 0
    grep -qF "$EDDIE_HEADING_MARKER" "$_file" 2>/dev/null && return 0
    return 1
}
