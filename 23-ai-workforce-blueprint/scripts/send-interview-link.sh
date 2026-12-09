#!/usr/bin/env bash
# Verified public interview invitation through the OpenClaw gateway.
# Usage: send-interview-link.sh [--dry-run | --mint-only] [--resume] [--renew] [--allow-declared]
# --allow-declared (operator use) sends the link when the owner has DECLARED a
#   prior completion; without the flag that case stops with exit 3.
# --dry-run proves readiness ONLY: nothing is minted and nothing is sent, and
#   the output says exactly that (invitation=unproven delivery=not-attempted).
# --mint-only proves issuance through the real invitation route, then DISCARDS
#   the private ticket: a sanitized summary only, no message, no ledger entry.
#   This is the mode the installer's startability gate uses (item 04/10).
# --prove-only (DEC8 WS17) runs ONLY the public link proof
#   (prove-interview-link.sh, the phone-identity proof LINK-F established as the
#   one definition of "the link works") and exits with its code. No message is
#   minted, sent or written; a finished box may run it, because nothing about it
#   invites anyone. This is X-LINK (c): the proof a box can be asked for on demand.
# --renew (or FORCE=1) bypasses only accepted-send cooldown. Unknown delivery must be reconciled and is never retried automatically.
# Identity/origin: canonical workforce state plus matching MC_* compatibility env.
# OPENCLAW_DASHBOARD_URL is accepted only after exact authenticated readiness.
# Exit: 0 accepted/dry-run; 2 usage; 3 complete; 4 owner unresolved; 5 missing CLI;
# 6 pre-send rejection; 7 cooldown; 8 readiness/receipt pending; 9 delivery uncertain;
# 10 accepted but legacy ledger write failed (durable acceptance retained).
# No direct Telegram API and no silent chat invitation fallback.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

DRY_RUN=0
MINT_ONLY=0
RESUME_REQUESTED=0
ALLOW_DECLARED=0
PROVE_ONLY=0
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) DRY_RUN=1; shift ;;
    --mint-only) MINT_ONLY=1; shift ;;
    --prove-only) PROVE_ONLY=1; shift ;;
    --resume) RESUME_REQUESTED=1; shift ;;
    --allow-declared) ALLOW_DECLARED=1; shift ;;
    --renew) export FORCE=1; RESUME_REQUESTED=1; shift ;;
    -h|--help) sed -n '1,12p' "$0"; exit 0 ;;
    *) echo "Unknown arg: $1" >&2; exit 2 ;;
  esac
done

# The helper honours the documented ALLOW_DECLARED=1 channel. Export it only when
# the operator passed the flag, so DECLARED without the flag stays refused.
if [ "$ALLOW_DECLARED" -eq 1 ]; then export ALLOW_DECLARED=1; fi

# ── --prove-only (DEC8 WS17, X-LINK (c)) ──────────────────────────────────────
# One flag that runs the LINK-F public proof and NOTHING else: no readiness
# receipt is minted, no message is built, no owner chat is resolved, no ledger
# line is written, and a finished box is allowed to run it (nothing here invites
# anyone). It sits before the platform/state reads so it needs nothing but the
# proof script beside it; prove-interview-link.sh resolves the box's own state.
# Exit is the proof's own code: 0 PASS, 1..4 the failed step, 8 no start.
if [ "$PROVE_ONLY" -eq 1 ]; then
  PROOF="$SCRIPT_DIR/prove-interview-link.sh"
  if [ ! -f "$PROOF" ]; then
    echo "[send-interview-link] PROVE-ONLY: prove-interview-link.sh missing beside this script (looked at $PROOF)." >&2
    exit 8
  fi
  echo "[send-interview-link] PROVE-ONLY: public link proof only — no invitation is minted and no message is sent."
  bash "$PROOF"
  exit $?
fi

# Resolve the selected client using the installer platform contract, including
# custom workspace pins. An unrelated /data directory never overrides them.
PLATFORM_HELPER="$SCRIPT_DIR/../../platform/common.sh"
if [ ! -f "$PLATFORM_HELPER" ]; then PLATFORM_HELPER="$SCRIPT_DIR/../../../platform/common.sh"; fi
if [ ! -f "$PLATFORM_HELPER" ]; then
  echo "[send-interview-link] PENDING: selected-client platform helper missing." >&2
  exit 8
fi
source "$PLATFORM_HELPER"
oc_set_platform_paths || exit 8
WS="$OC_WORKSPACE_DEFAULT"
STATE_FILE="$WS/.workforce-build-state.json"
HANDOFF_FILE="$WS/company-discovery/interview-handoff.md"
LEDGER_FILE="$WS/company-discovery/.interview-link-sends.log"

# ── Read wording state; helper below rejects missing/invalid canonical state ───
read_state() {
  python3 - "$STATE_FILE" <<'PYEOF'
import json, sys
try:
    s = json.load(open(sys.argv[1]))
except Exception:
    s = {}
if not isinstance(s, dict): s = {}
complete = "1" if (s.get("interviewComplete") is True or s.get("buildCompletedAt")) else "0"
slug = str(s.get("companySlug") or s.get("interviewSessionId") or "").strip()
# buildType: absent or "legacy" -> legacy lane (today's wording, byte-identical);
# "standard-first" -> standard-first lane (day-one-link wording).
standard = "1" if s.get("buildType") == "standard-first" else "0"
print(f"{complete}|{slug}|{standard}")
PYEOF
}
STATE_OUT="$(read_state)"
IS_COMPLETE="${STATE_OUT%%|*}"
STATE_REST="${STATE_OUT#*|}"
SLUG="${STATE_REST%%|*}"
STANDARD_FIRST="${STATE_REST##*|}"
LANE="legacy"
if [ "$STANDARD_FIRST" = "1" ]; then
  LANE="standard-first"
fi

if [ "$IS_COMPLETE" = "1" ]; then
  echo "[send-interview-link] REFUSED: the interview is already complete — nothing to invite the owner to." >&2
  exit 3
fi

COMPLETION_READER="$SCRIPT_DIR/../../shared-utils/interview_completion.py"
if [ ! -f "$COMPLETION_READER" ]; then COMPLETION_READER="$SCRIPT_DIR/../../../shared-utils/interview_completion.py"; fi
COMPLETION_STATUS="$(python3 "$COMPLETION_READER" "$STATE_FILE" 2>/dev/null)" || COMPLETION_STATUS="UNKNOWN"
case "$COMPLETION_STATUS" in
  COMPLETE) echo "[send-interview-link] REFUSED: prior interview completion recorded." >&2; exit 3 ;;
  DECLARED)
    # A declared prior completion is the owner's word, not a finished interview:
    # an operator may send anyway (BU-35).
    if [ "$ALLOW_DECLARED" -eq 0 ]; then
      echo "owner declared a prior completion; pass --allow-declared to send anyway" >&2
      exit 3
    fi
    ;;
  INCOMPLETE) ;;
  *) echo "[send-interview-link] PENDING: completion scope/store unknown; no invitation sent." >&2; exit 8 ;;
esac

# Started = a handoff exists AND we have a slug to build the resume link with.
MODE="start"
if [ "$RESUME_REQUESTED" = "1" ] || { [ -f "$HANDOFF_FILE" ] && [ -n "$SLUG" ]; }; then
  MODE="resume"
fi

# ── Build the message (jargon-free; the link is the only instruction) ─────────
# Wording is lane-selected from build-state buildType:
#   legacy lane (buildType absent or "legacy")  -> today's wording, unchanged.
#   standard-first lane (buildType == "standard-first") -> day-one framing:
#   the owner's company already has its standard foundation, and the
#   interview tailors it (master plan section 3.2: "your company's standard
#   foundation is already set up — this conversation tailors it to you").
# The RESUME variants are lane-neutral (the interview is underway either way,
# so the "continue where you left off" wording is identical in both lanes).
FIRST_NAME="${CLIENT_FIRST_NAME:-there}"
HELPER="$SCRIPT_DIR/../../shared-utils/interview_invitation.py"
if [ ! -f "$HELPER" ]; then HELPER="$SCRIPT_DIR/../../../shared-utils/interview_invitation.py"; fi
if [ ! -f "$HELPER" ]; then
  echo "[send-interview-link] PENDING: verified invitation helper missing." >&2
  exit 8
fi
# Default is a public web invitation. Missing or unverified web readiness is
# pending, never silently replaced by a Telegram-native interview.
TMP_RESOLUTION="$(mktemp)"
TMP_MSG=""
trap 'rm -f "$TMP_RESOLUTION" "${TMP_MSG:-}"' EXIT
DASH="$(python3 "$HELPER" resolve --state "$STATE_FILE" --resolution-file "$TMP_RESOLUTION")" || exit 8
LINK="$DASH/interview"


TMP_MSG="$(mktemp)"
if [ -n "$LINK" ] && [ "$MODE" = "resume" ]; then
  cat > "$TMP_MSG" <<EOF
Welcome back, $FIRST_NAME — continue your AI Workforce Interview here: $LINK

{{INVITATION_VALIDITY}}
You can stop and return later. Any saved answers will resume after sign-in.

Keep this message. This same link opens your interview again on any phone or computer.
{{INVITATION_RECOVERY}}
EOF
elif [ -n "$LINK" ] && [ "$LANE" = "standard-first" ]; then
  cat > "$TMP_MSG" <<EOF
Hi $FIRST_NAME — your company is set up and ready for you to make it yours. It takes about 12 minutes: 15 short questions, most of them one tap. Start here: $LINK

{{INVITATION_VALIDITY}}
Answers are saved as you go. You can stop and return later.

Keep this message. This same link opens your interview again on any phone or computer.
{{INVITATION_RECOVERY}}
EOF
elif [ -n "$LINK" ]; then
  cat > "$TMP_MSG" <<EOF
Hi $FIRST_NAME — your company setup is ready. It takes about 12 minutes: 15 short questions, most of them one tap. Start here: $LINK

{{INVITATION_VALIDITY}}
Answers are saved as you go. You can stop and return later.

Keep this message. This same link opens your interview again on any phone or computer.
{{INVITATION_RECOVERY}}
EOF

fi

# ── Resolve the owner chat (operator-rejecting shared resolver) ───────────────
RESOLVER="$SCRIPT_DIR/../../shared-utils/resolve-owner-chat.sh"
if [ ! -f "$RESOLVER" ]; then
  # Repo-checkout layout fallback (scripts two levels under the repo root).
  RESOLVER="$SCRIPT_DIR/../../../shared-utils/resolve-owner-chat.sh"
fi
if [ ! -f "$RESOLVER" ]; then
  echo "[send-interview-link] FATAL: shared-utils/resolve-owner-chat.sh not found — cannot resolve the owner chat safely." >&2
  exit 4
fi
# shellcheck source=/dev/null
source "$RESOLVER"
# resolve_owner_chat_id implements the full S0→S1→S2 chain — INCLUDING the
# OPENCLAW_OWNER_CHAT_ID env pin — with operator-rejection on every source.
# Never pre-empt it with a raw env read: that would bypass the denylist.
CHAT_ID="$(resolve_owner_chat_id || true)"
if [ -z "$CHAT_ID" ]; then
  echo "[send-interview-link] FAILED: no non-operator owner chat id could be resolved (owner not paired / not in allowFrom). Nothing sent." >&2
  exit 4
fi
MASKED="…${CHAT_ID: -4}"

# Mint-only (item 10): prove the whole issuance path — same readiness receipt,
# same invitation route, same validator — with zero delivery. The ticket is
# discarded inside the helper; only its sanitized summary reaches this output.
if [ "$MINT_ONLY" -eq 1 ]; then
  echo "[send-interview-link] MINT-ONLY lane=$LANE mode=$MODE chat=$MASKED invitation=proving delivery=not-attempted"
  python3 "$HELPER" mint --state "$STATE_FILE" --target "$CHAT_ID"
  exit $?
fi

# Dry-run (item 10): readiness proof only. It used to print a full invitation
# preview while issuance was impossible, which read as success to a human and
# to a log scanner. It now says what it proved and what it did not.
if [ "$DRY_RUN" -eq 1 ]; then
  echo "[send-interview-link] DRY-RUN lane=$LANE mode=$MODE chat=$MASKED invitation=unproven delivery=not-attempted"
  echo "readiness-only proof: no invitation was minted and no message was sent."
  echo "----- preview only: enrollment is issued at send time -----"
  sed -e 's/{{INVITATION_VALIDITY}}/The link'"'"'s validity is stated in the message when the private sign-in link is issued./g' -e 's/{{INVITATION_RECOVERY}}/Recovery instructions depend on the issued link. Saved answers stay in place./g' "$TMP_MSG"
  echo "-------------------"
  exit 0
fi

# ── Prove the link from outside before anything reaches the client ───────────
# From now on this public proof is the ONLY accepted definition of "the link
# works" (a local pass has said "ready" for links no phone could open). It runs
# through the very public origin this message is about to carry, and on failure
# nothing is sent and the failed step is named once.
#
# DEC8 row H8: this proof used to run ONLY when the state carried a *verified*
# commandCenterPublicOrigin receipt. Every other box — the origin resolved from
# commandCenterUrl or CC_PUBLIC_URL — sent a link no outsider had ever opened.
# The order is that EVERY link is proven before it is sent, so the proof now
# runs for every send, against the same origin this message carries. Two more
# ways to send unproven are closed here: a missing proof script is a refusal
# (not a silent skip), and a proof that prints "FAILED step" is a failure even
# when its process still exits 0 (step 0 used to do exactly that).
PROOF="$SCRIPT_DIR/prove-interview-link.sh"
if [ ! -f "$PROOF" ]; then
  echo "[send-interview-link] REFUSED: prove-interview-link.sh missing beside this script (looked at $PROOF); the link cannot be proven, so nothing was sent." >&2
  exit 8
fi
if [ -z "$DASH" ]; then
  echo "[send-interview-link] REFUSED: no public origin to prove the link against; nothing was sent." >&2
  exit 8
fi
PROOF_OK=0
PROOF_RESULT="$(INTERVIEW_LINK_PROOF_FOR_SEND=1 bash "$PROOF" --state "$STATE_FILE" --origin "$DASH" --target "$CHAT_ID" --no-record 2>&1)" && PROOF_OK=1
if [ "$PROOF_OK" -ne 1 ] || printf '%s\n' "$PROOF_RESULT" | grep -qE 'FAILED step [0-9]+'; then
  FAILED_STEP="$(printf '%s\n' "$PROOF_RESULT" | grep -oE 'FAILED step [0-9]+' | head -1 || true)"
  echo "[send-interview-link] REFUSED: the public link proof failed (${FAILED_STEP:-step unknown}); nothing was sent." >&2
  printf '%s\n' "$PROOF_RESULT" >&2
  exit 8
fi

# Supported gateway contract + durable acceptance/uncertainty ledger. Owner chat
# comes exclusively from the existing operator-rejecting resolver above.
python3 "$HELPER" send --state "$STATE_FILE" --resolution-file "$TMP_RESOLUTION" --message-file "$TMP_MSG" \
  --target "$CHAT_ID" --ledger "$LEDGER_FILE" --mode "$MODE" --lane "$LANE"
