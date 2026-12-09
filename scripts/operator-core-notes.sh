#!/usr/bin/env bash
# scripts/operator-core-notes.sh
# ─────────────────────────────────────────────────────────────────────────────
# Put Trevor's operator-box notes (Eddie's Mac mini access) into the core files
# the agents actually LOAD, on the box that must have them, and nowhere else.
#
#   operator-core-notes.sh --check   # read-only; prints VERDICT and every gap
#   operator-core-notes.sh --apply   # stamp the blocks; idempotent
#
# VERDICT lines (last line of stdout, every mode):
#   OPERATOR-NOTES: STAMPED agents_file=<path> tools_file=<path>   (--apply wrote or already had them)
#   OPERATOR-NOTES: PRESENT agents_file=<path> tools_file=<path>   (--check: nothing to do)
#   OPERATOR-NOTES: MISSING agents_file=<path> tools_file=<path>   (--check: they must be stamped)
#   OPERATOR-NOTES: NOT-OPERATOR-BOX                               (client box: no-op, nothing written)
#   OPERATOR-NOTES: UNREADABLE <what>                              (fail-closed, never a pass)
#   OPERATOR-NOTES: FAILED <what>                                  (a write did not verify)
#
# WHY THIS EXISTS (DEC8 order Q6; audit row P10#59). The section was written by
# hand into <root>/workspace/AGENTS.md and TOOLS.md. agents.defaults.workspace
# on the operator box is a different directory, so no agent loaded it: measured
# 2026-12-09, 67 of 70 registered agents carried 0 lines about it. Hand-edits do
# not survive a wipe; this stamps a managed block (shared-utils/
# operator-notes-blocks.sh) into the canonical files the updater fans out to
# every registered agent workspace, so agents see it and the next roll keeps it.
#
# Exit: 0 --check found it present (or NOT-OPERATOR-BOX / STAMPED after --apply),
#       1 --check found it missing (the state that must fail a gate),
#       2 UNREADABLE / bad usage, 4 FAILED.
# Hermetic: reads the box it runs on; no network. Never prints a secret value —
# the operator marker is read as a boolean only.
# ─────────────────────────────────────────────────────────────────────────────
set -uo pipefail

MODE="${1:-}"
case "$MODE" in
  --check|--apply) ;;
  *) echo "usage: operator-core-notes.sh --check|--apply" >&2; exit 2 ;;
esac

if [ -f /data/.openclaw/openclaw.json ]; then
  OC_ROOT="/data/.openclaw"
else
  OC_ROOT="${HOME}/.openclaw"
fi
OC_JSON="$OC_ROOT/openclaw.json"
SELF_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# Persistent layout: driver delivered to <root>/scripts/, block library to
# <root>/skills/shared-utils/. Resolve beside driver first, then installed.
BLOCKS="$SELF_DIR/../shared-utils/operator-notes-blocks.sh"
if [ ! -f "$BLOCKS" ]; then
  for _ocn_blocks in "${OC_SKILLS_DIR:-$OC_ROOT/skills}/shared-utils/operator-notes-blocks.sh" \
                     "${OPENCLAW_ROOT:-$OC_ROOT}/skills/shared-utils/operator-notes-blocks.sh" \
                     "$HOME/.openclaw/skills/shared-utils/operator-notes-blocks.sh" \
                     "/data/.openclaw/skills/shared-utils/operator-notes-blocks.sh"; do
    if [ -f "$_ocn_blocks" ]; then BLOCKS="$_ocn_blocks"; break; fi
  done
  unset _ocn_blocks
fi

_verdict() { echo "OPERATOR-NOTES: $*"; }

# --- operator marker. This box is the box the section BELONGS to when either:
#     * OPERATOR_BOX=1 / IS_OPERATOR_BOX=1 (env, or the box's own secrets env), or
#     * the box's own secrets env carries any EDDOE_MAC_MINI_* connection name —
#       the section's own subject. Measured on the operator Mac 2026-12-09: it
#       holds EDDOE_MAC_MINI_NAME/_SSH_HOST/_SSH_IP/_SSH_KEY/_SSH_PORT/
#       _SSH_TARGET/_SSH_USER/_REMOTE_ALIAS and CF_ACCESS_EDDIE_OTTS_*, and does
#       NOT carry OPERATOR_BOX=1, so the marker-only rule would no-op on the one
#       box the order is about.
#   Names are only ever compared, never printed. A client box has neither signal
#   and gets a no-op.
_is_operator_box() {
  local f line name value
  case "${OPERATOR_BOX:-}${IS_OPERATOR_BOX:-}" in *1*|*true*|*TRUE*|*yes*) return 0 ;; esac
  for f in "$OC_ROOT/secrets/.env" "$OC_ROOT/.env"; do
    [ -f "$f" ] || continue
    while IFS= read -r line || [ -n "$line" ]; do
      line="${line#"${line%%[![:space:]]*}"}"
      case "$line" in ''|'#'*) continue ;; esac
      line="${line#export }"
      name="${line%%=*}"; value="${line#*=}"
      name="${name%"${name##*[![:space:]]}"}"
      case "$name" in
        EDDOE_MAC_MINI_*|CF_ACCESS_EDDIE_OTTS_*)
          return 0 ;;
        OPERATOR_BOX|IS_OPERATOR_BOX)
          value="${value%%#*}"; value="${value%"${value##*[![:space:]]}"}"
          case "$value" in 1|true|TRUE|yes|YES) return 0 ;; esac ;;
      esac
    done < "$f"
  done
  return 1
}

# --- canonical workspace: per-agent main override -> defaults.workspace -> <root>/workspace
_resolve_workspace() {
  python3 -I -B - "$OC_JSON" "$OC_ROOT" <<'PY' 2>/dev/null
import json, os, sys
cfg, root = sys.argv[1], sys.argv[2]
try:
    with open(cfg, encoding="utf-8") as fh:
        doc = json.load(fh)
except Exception:
    sys.exit(2)
agents = doc.get("agents") if isinstance(doc, dict) else None
ws = None
if isinstance(agents, dict):
    for key in ("entries", "list"):
        rows = agents.get(key)
        if isinstance(rows, dict):
            main = rows.get("main")
            if isinstance(main, dict) and main.get("workspace"):
                ws = main["workspace"]; break
        elif isinstance(rows, list):
            for row in rows:
                if isinstance(row, dict) and row.get("id") == "main" and row.get("workspace"):
                    ws = row["workspace"]; break
        if ws:
            break
    if not ws and isinstance(agents.get("defaults"), dict):
        ws = agents["defaults"].get("workspace")
if not ws:
    ws = os.path.join(root, "workspace")
print(os.path.expanduser(ws))
PY
}

if ! _is_operator_box; then
  _verdict "NOT-OPERATOR-BOX"
  exit 0
fi

[ -f "$BLOCKS" ] || { _verdict "UNREADABLE operator-notes-blocks.sh not in this bundle"; exit 2; }
WS="$(_resolve_workspace)"; _wrc=$?
if [ "$_wrc" -ne 0 ] || [ -z "$WS" ]; then
  _verdict "UNREADABLE workspace could not be resolved from $OC_JSON"
  exit 2
fi
AGENTS_FILE="$WS/AGENTS.md"
TOOLS_FILE="$WS/TOOLS.md"

# shellcheck source=/dev/null
. "$BLOCKS"

if [ "$MODE" = "--check" ]; then
  A=missing; T=missing
  operator_notes_present "$AGENTS_FILE" && A=present
  operator_notes_present "$TOOLS_FILE"  && T=present
  if [ "$A" = present ] && [ "$T" = present ]; then
    _verdict "PRESENT agents_file=$AGENTS_FILE tools_file=$TOOLS_FILE"
    exit 0
  fi
  _verdict "MISSING agents_file=$AGENTS_FILE($A) tools_file=$TOOLS_FILE($T)"
  exit 1
fi

# --apply: create the files when absent, stamp, then read back and verify.
mkdir -p "$WS" 2>/dev/null || true
: >> "$AGENTS_FILE" 2>/dev/null || { _verdict "FAILED cannot write $AGENTS_FILE"; exit 4; }
: >> "$TOOLS_FILE"  2>/dev/null || { _verdict "FAILED cannot write $TOOLS_FILE"; exit 4; }

if ! stamp_eddie_notes "$AGENTS_FILE" "$TOOLS_FILE"; then
  _verdict "FAILED stamp reported a write error"
  exit 4
fi
if ! operator_notes_present "$AGENTS_FILE" || ! operator_notes_present "$TOOLS_FILE"; then
  _verdict "FAILED read-back does not show the block"
  exit 4
fi
_verdict "STAMPED agents_file=$AGENTS_FILE tools_file=$TOOLS_FILE"
exit 0
