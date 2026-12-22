#!/usr/bin/env bash
# run-closeout.sh -- top-level orchestrator for Skill 37 ZHC Closeout.
#
# PRD-2.8: GATED PIPELINE. Every step is a gate. The pipeline does not advance
# until each gate passes the 8.5 quality gate + delivery verification.
#
# Reads .workforce-build-state.json and walks through the 7-step pipeline:
#   1. Skill 32 (Command Center)
#   2. Infographic #1 (Workforce Structure) -- org-chart connector-tree ASSERTED
#   3. Infographic #2 (How Work Flows)
#   4. Celebration video (Gemini Omni / Veo fallback)
#   5.5. GHL media upload (conditional)
#   5. Notion page tree (9 sections)
#   6. Telegram delivery (6 paced messages) + delivery confirmation gate
#   6.5. n8n wire-up (optional, non-blocking)
#   7. Operator summary
#
# PRD-2.8 ADDITIONS vs prior versions:
#   • PRE-FLIGHT: validates KIE_API_KEY, NOTION_API_TOKEN, AND Telegram gateway
#     health (openclaw gateway status) before ANY generation. Fails LOUD at start.
#   • closeoutDeliverables: 7 explicit per-leg fields written as each step completes.
#   • Org-chart QC: qc-assert-org-chart-connector-tree.sh is INVOKED (not just
#     documented) after Step 2 to assert connector lines, not a card grid.
#   • n8n wiring step: wire-n8n-closeout.sh fires at Step 6.5 (soft-fail OK).
#   • Dedicated closeout resume cron registered at start (resume-closeout-cron.sh),
#     separate from the build-resume cron; self-removes on completion.
#   • Resume cron UUID written to state (.closeoutResumeUuid) for loop-registry.
#
# Idempotent -- each step skips if its target URL field is already set.
# All steps write state atomically. The dedicated closeout-resume cron fires
# every 15 min until all 7 closeoutDeliverables legs are done or waived.

set -u

# FIN-A / FIN-D: --redeliver re-sends stage one and any FINISHED stage-two item
# to a client whose closeout is not done, without regenerating anything.
ZHC_REDELIVER=0
for _zhc_arg in "$@"; do
  [[ "$_zhc_arg" == "--redeliver" ]] && ZHC_REDELIVER=1
done

# ---- durable jq resolution (2026-08-20, mirrors 23-ai-workforce-blueprint) ----
# The OpenClaw container image does not ship jq, and a jq installed with the
# distro package manager VANISHES on container recreate. ~/.openclaw is a
# persistent bind mount on container boxes, so a static jq kept at
# ~/.openclaw/bin/jq survives recreate. Cron shells lack the PATH entry that
# would reach it, so every closeout fire aborted "jq not found" on boxes whose
# jq lives only there. Prefer PATH's jq when present; otherwise fall back to
# the persistent copy. Prepending a PATH entry cannot change any filter's
# semantics, which is why this is done here rather than per-call.
if ! command -v jq >/dev/null 2>&1; then
  for _oc_jq_dir in "${HOME:-/root}/.openclaw/bin" /data/.openclaw/bin; do
    if [ -x "$_oc_jq_dir/jq" ]; then
      PATH="$_oc_jq_dir:$PATH"
      export PATH
      break
    fi
  done
  unset _oc_jq_dir
fi

# ---- platform detection (VPS first, Mac fallback) — via the shared resolver ----
# FIX (false-negative #3): the /data-else-HOME .openclaw detection is centralized
# in shared-utils/resolve-oc-root.sh so sibling ZHC scripts can never drift to
# different roots and read different .workforce-build-state.json copies. Falls
# back to the identical inline logic if the shared file is absent (older bundle).
_OC_ROOT_RESOLVER="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)/../../shared-utils/resolve-oc-root.sh"
# shellcheck source=/dev/null
[[ -f "$_OC_ROOT_RESOLVER" ]] && source "$_OC_ROOT_RESOLVER"
if declare -F resolve_oc_root >/dev/null 2>&1; then
  if _oc_root_resolved="$(resolve_oc_root)"; then
    OC_ROOT="$_oc_root_resolved"
  else
    echo "[run-closeout] no OpenClaw root found; aborting" >&2
    exit 1
  fi
elif [[ -d /data/.openclaw ]]; then
  OC_ROOT=/data/.openclaw
elif [[ -d "$HOME/.openclaw" ]]; then
  OC_ROOT="$HOME/.openclaw"
else
  echo "[run-closeout] no OpenClaw root found; aborting" >&2
  exit 1
fi

# One rule for the state file: WORKFORCE_BUILD_STATE_FILE, then ZHC_STATE_FILE,
# then WORKFORCE_BUILD_STATE_PATH, then this script's own default.
STATE_FILE="${WORKFORCE_BUILD_STATE_FILE:-${ZHC_STATE_FILE:-${WORKFORCE_BUILD_STATE_PATH:-${OC_ROOT}/workspace/.workforce-build-state.json}}}"
LOG_FILE="$OC_ROOT/workspace/.zhc-closeout.log"
SKILL_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# ---- env bootstrap: source THIS box's own credential stores (false-negative) --
# run-closeout.sh is launched detached (nohup, resume-workforce-build.sh:1129/
# resume-closeout-cron.sh) from a cron shell, which does not inherit whatever an
# interactive/login shell had exported. KIE_API_KEY / NOTION_API_TOKEN then read
# as EMPTY in the preflight below even when they are genuinely present and
# correct -- a documented false negative: the key was never missing, this
# process just never sourced the file holding it.
#
# Sources ONLY files rooted under THIS box's own already-resolved $OC_ROOT --
# never any other path, never an operator-side store, never a substitute value.
# Existing exported vars always win (never overwritten), so an operator-injected
# env (tests, an already-exported shell) is never clobbered. Presence is the
# only thing this changes; it never invents a value that was not already
# sitting in one of the client's own files. Mirrors the store list every other
# credential reader in this repo already agrees on (shared-utils/check-skill-
# prereqs.sh's oc_root-relative candidates; shared-utils/check-credential.sh's
# ENV-STORE tier) -- restricted here to the OC_ROOT-scoped subset, since this
# is a live-resolve site (the value is about to authenticate a paid API call),
# not a read-only presence report.
_zhc_source_env_file() {
  local f="$1" line key val
  [[ -f "$f" ]] || return 0
  while IFS= read -r line || [[ -n "$line" ]]; do
    [[ "$line" =~ ^[[:space:]]*(#.*)?$ ]] && continue
    [[ "$line" == export\ * ]] && line="${line#export }"
    key="${line%%=*}"
    key="${key//[[:space:]]/}"
    [[ "$key" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || continue
    # never clobber a value already exported into this process
    [[ -n "${!key:-}" ]] && continue
    val="${line#*=}"
    if [[ ${#val} -ge 2 && "${val:0:1}" == "${val: -1}" && ( "${val:0:1}" == '"' || "${val:0:1}" == "'" ) ]]; then
      val="${val:1:$(( ${#val}-2 ))}"
    fi
    export "$key=$val"
  done < "$f"
}
for _zhc_env_candidate in \
  "$OC_ROOT/secrets/.env" \
  "$OC_ROOT/workspace/.env" \
  "$OC_ROOT/.env" \
  "$OC_ROOT/service-env/ai.openclaw.gateway.env"; do
  _zhc_source_env_file "$_zhc_env_candidate"
done
unset -f _zhc_source_env_file

# ---- operator escalation destination — via the shared resolver (once) -------
# CO-MINGLING GUARD (v12.4.0): OPT-IN, no hardcoded chat. Resolved ONCE here so
# every escalation site below (QC gates, quality holds, org-chart failures, the
# provider smoke-test preflight, the operator success summary) answers "where
# does an operator alert go" the SAME way instead of each reimplementing its own
# fallback chain — several previously used a pure env-var read with no config-
# file lookup and no OPERATOR_HELP_CHAT_ID fallback, the exact defect that let a
# configured destination resolve empty. See shared-utils/operator-chat-id.sh.
# Two candidate paths (repo checkout, then a deployed box's skills/ layout) —
# same dual-candidate pattern used elsewhere in this file (the provider-smoke
# script lookup below) and in 22-notify-client-doc.sh.
for _oc_op_cand in \
  "$SKILL_DIR/../shared-utils/operator-chat-id.sh" \
  "$OC_ROOT/skills/shared-utils/operator-chat-id.sh"; do
  if [[ -f "$_oc_op_cand" ]]; then
    # shellcheck disable=SC1090
    source "$_oc_op_cand" 2>/dev/null || true
    break
  fi
done
# OPERATOR_CHAT_ID is now set (possibly empty) — every site below reads it.

log() {
  printf '%s [%-5s] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$1" "$2" >> "$LOG_FILE"
  printf '%s [%-5s] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$1" "$2"
}

state_get() {
  jq -r "$1 // empty" "$STATE_FILE" 2>/dev/null
}

# SK1-13: shared, concurrency-safe state_set (portable mkdir-mutex + stale-lock
# breaker) replaces the former unlocked jq->tmp->mv copy, so a resume-cron write
# can never lost-update a concurrent run-closeout write. See lib-closeout-state.sh.
# Usage unchanged: state_set '.field = value | .other = value'
# shellcheck source=lib-closeout-state.sh disable=SC1090,SC1091
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib-closeout-state.sh" || exit 1
COMPLETION_SCRIPT="$_WORKFORCE_STATE_DIR/workforce_completion.py"

now_iso() { date -u +%Y-%m-%dT%H:%M:%SZ; }

# GATE-CONSISTENCY FIX: interviewQc build-eligibility is `pass` OR
# `needs-review`, not `pass` alone. update-interview-state.sh's evidence gate
# already treats qc rc=0 (pass) and rc=2 (needs-review) as "the evidence
# supports completion" -- it writes interviewComplete=true and tells the
# client they are finished. resume-workforce-build.sh's own QC-resume gate
# (_qc_build_eligible(), same two-value case) and build-workforce.py
# (state["interviewQc"]["status"] not in ("pass", "needs-review")) already
# agree: a needs-review interview is build-eligible and the box builds fully
# through to buildCompletedAt. Before this fix, run-closeout.sh alone still
# demanded a strict `pass`, and nothing anywhere ever promotes
# needs-review -> pass. So a needs-review box built completely, then blocked
# FOREVER at closeoutStatus=blocked-qc-pending -- visible (not a silent
# stall) but still never delivered. Aligning this predicate with the other
# two build/QC gates closes that dead end; the QC notes still ride along as
# advisory (recorded in .interviewQc for the operator either way).
_qc_closeout_eligible() { workforce_interview_eligible status "${1:-}"; }

# FIN-1: a completion receipt satisfies the interview check. The receipt module is
# DONE-A's scripts/interview_receipt.py; when it is not installed yet this returns 1
# and every caller keeps today's rule (the dependency note in the build doc).
_zhc_receipt_ok() {
  local _mod=""
  for _c in "${SKILL_DIR%/*}/scripts/interview_receipt.py" \
            "$OC_ROOT/scripts/interview_receipt.py" \
            "$OC_ROOT/skills/scripts/interview_receipt.py"; do
    [[ -f "$_c" ]] && _mod="$_c" && break
  done
  [[ -n "$_mod" ]] || return 1
  # FAIL-CLOSED (supervisor-QC defect 1): the module is a LIBRARY with no
  # __main__, so "python3 <module> exists <state>" runs nothing and exits 0
  # for any input -- a bypass whenever the file merely exists. Import it as a
  # module instead and call exists()-for-real; broken import/args exit nonzero,
  # so a working invocation is green and EVERYTHING ELSE is red.
  python3 -c '
import sys
sys.path.insert(0, sys.argv[1])
import interview_receipt as r
sys.exit(0 if r.exists(state_path=sys.argv[2]) else 1)
' "$(dirname "$_mod")" "$STATE_FILE" >/dev/null 2>&1
}

# Record a leg that this run deliberately did not produce, with its reason.
# Mirrored into closeoutWaivedLegs under a namespaced token so the EXISTING
# operator summary (which already prints that list) names it, and so the final
# --closeout verification waives the leg instead of demanding it.
_zhc_skip_leg() {
  workforce_state_set "$STATE_FILE" --arg leg "$1" --arg why "$2" --arg tok "skip:$1" \
    '.closeoutSkippedLegs = (((.closeoutSkippedLegs // []) | map(select(.leg != $leg))) + [{"leg":$leg,"reason":$why}])
     | .closeoutWaivedLegs = (((.closeoutWaivedLegs // []) - [$tok]) + [$tok] | unique)' || true
}

# Direct operator notice for a quality hold (main sent one when an artifact was
# held; the rewrite dropped it). Operator-only, opt-in (no chat configured means
# no send), and never fatal. Sent when a hold FIRST lands and when it is finalized.
_zhc_operator_notice() {
  [[ -n "${OPERATOR_CHAT_ID:-}" ]] && command -v openclaw >/dev/null 2>&1 || return 0
  openclaw message send --channel telegram --target "$OPERATOR_CHAT_ID" \
    --message "$1 State: $STATE_FILE" >>"$LOG_FILE" 2>&1 || true
}

# DEC8 WS17-a(2): a box whose interview is complete but whose build never
# stamped buildCompletedAt (parked, or simply unfinished) used to log one line
# and exit, every run, for ever -- nobody was told. After ZHC_UNBUILT_NOTICE_HOURS
# (default 24) this tells the operator ONE line and the owner ONE plain-words
# line. Each is recorded in .unbuiltNotice.{operatorSentAt,ownerSentAt} only
# after the send succeeds, so a second run sends nothing and a failed send
# retries. Never fatal; never touches the build; no chat configured = log only.
_zhc_unbuilt_notice() {
  [[ "$(state_get '.interviewComplete')" == "true" ]] || return 0
  # I2: a hold stops the automatic owner line (closeout lessons 2026-12-21).
  # A roll (BFR_ROLL_TAG) sends nothing at all; every other hold skips only the
  # owner line -- the operator line is not a client message.
  local _hold="" _v
  if [[ -n "${BFR_ROLL_TAG:-}" ]]; then
    log "INFO" "unbuilt-notice: held (BFR_ROLL_TAG=${BFR_ROLL_TAG}) -- nothing sent"
    return 0
  fi
  [[ "${OC_ZHC_WELCOME:-1}" == "0" ]] && _hold="OC_ZHC_WELCOME=0"
  [[ -z "$_hold" && -n "${OWNER_SENDS_HOLD_REASON:-}" ]] && _hold="OWNER_SENDS_HOLD_REASON"
  _v="$(state_get '.ownerSendsHold')"
  case "$_v" in ""|false|null|0) ;; *) [[ -z "$_hold" ]] && _hold="ownerSendsHold" ;; esac
  _v="$(state_get '.zhcWelcomeHold')"
  case "$_v" in ""|false|null) ;; *) [[ -z "$_hold" ]] && _hold="zhcWelcomeHold" ;; esac
  [[ -n "$_hold" ]] && log "INFO" "unbuilt-notice: owner line held (${_hold}) -- operator line only"
  local _hrs="${ZHC_UNBUILT_NOTICE_HOURS:-24}" _now _ref _marker _parked="no" _m _age_h
  [[ "$_hrs" =~ ^[0-9]+$ ]] || _hrs=24
  _now="$(date -u +%s)"
  _marker="$OC_ROOT/workspace/.park/workforce-build.parked"
  # Earliest known moment the box was waiting: interview done, build started, or parked.
  _ref="$(jq -r '[(.interviewCompletedAt // empty), (.buildStartedAt // empty)]
    | map(tostring | sub("\\.[0-9]+"; "") | sub("(Z|[+-][0-9][0-9]:?[0-9][0-9])$"; "") | . + "Z" | (try fromdateiso8601 catch empty))
    | min // empty' "$STATE_FILE" 2>/dev/null)"
  if [[ -f "$_marker" ]]; then
    _parked="yes"
    _m="$(stat -c %Y "$_marker" 2>/dev/null || stat -f %m "$_marker" 2>/dev/null)"
    if [[ "$_m" =~ ^[0-9]+$ ]] && { [[ -z "$_ref" ]] || (( _m < _ref )); }; then _ref="$_m"; fi
  fi
  [[ "$_ref" =~ ^[0-9]+$ ]] || { log "INFO" "unbuilt-notice: no start time on record -- cannot measure the wait; no notice"; return 0; }
  _age_h=$(( (_now - _ref) / 3600 ))
  (( _age_h >= _hrs )) || return 0
  local _co _op_sent _ow_sent _chat _facts _owner_chat _owner_name
  # Same one reader the delivery step uses for the owner's name and chat.
  _facts="$(python3 -B "$SKILL_DIR/scripts/closeout_facts.py" "$STATE_FILE" --json 2>/dev/null || true)"
  _owner_chat="$(printf '%s' "$_facts" | jq -r '.ownerChat // empty' 2>/dev/null || true)"
  _owner_name="$(printf '%s' "$_facts" | jq -r '.ownerName // empty' 2>/dev/null || true)"
  [[ -n "$_owner_name" ]] || _owner_name="there"
  _co="$(state_get '.companyName')"; [[ -n "$_co" ]] || _co="this box"
  _op_sent="$(state_get '.unbuiltNotice.operatorSentAt')"
  _ow_sent="$(state_get '.unbuiltNotice.ownerSentAt')"
  if [[ -z "$_op_sent" ]]; then
    _chat="${OPERATOR_CHAT_ID:-}"
    if [[ -n "$_chat" ]] && command -v openclaw >/dev/null 2>&1 \
       && openclaw message send --channel telegram --target "$_chat" \
            --message "ZHC CLOSEOUT WAITING: ${_co} finished the interview ${_age_h}h ago but the build has not finished (buildCompletedAt unset, parked=${_parked}). Closeout cannot start until the build completes. State: $STATE_FILE" \
            >>"$LOG_FILE" 2>&1; then
      state_set ".unbuiltNotice = ((.unbuiltNotice // {}) + {\"operatorSentAt\": \"$(now_iso)\"})" || true
      log "INFO" "unbuilt-notice: operator told once (waiting ${_age_h}h, parked=${_parked})"
    else
      log "WARN" "unbuilt-notice: operator line not sent (no chat configured or send failed); will retry next run"
    fi
  fi
  if [[ -z "$_ow_sent" && -z "$_hold" ]]; then
    if [[ -n "$_owner_chat" && "$_owner_chat" != "0" ]] && command -v openclaw >/dev/null 2>&1 \
       && openclaw message send --channel telegram --target "$_owner_chat" \
            --message "Hi ${_owner_name}, your interview is complete, thank you. Your team is still being built, so your celebration and your dashboard are not ready yet. We are on it and will message you here as soon as it is finished." \
            >>"$LOG_FILE" 2>&1; then
      state_set ".unbuiltNotice = ((.unbuiltNotice // {}) + {\"ownerSentAt\": \"$(now_iso)\"})" || true
      log "INFO" "unbuilt-notice: owner told once"
    else
      log "WARN" "unbuilt-notice: owner line not sent (no owner chat or send failed); will retry next run"
    fi
  fi
  return 0
}

# A slot counts delivered only with a non-empty messageId (same rule the sender uses).
_zhc_slot_delivered() {
  jq -e --argjson n "$1" \
    '(.messagesDelivered // []) | any(.[]; (.n == $n) and ((.messageId // "") | tostring | length > 0))' \
    "$STATE_FILE" >/dev/null 2>&1
}

# Deliver whatever is ready. send-telegram-celebration.sh is slot-idempotent, so a
# later call sends only what has not landed yet. The sender's own closeoutStatus
# writes are rolled back here: the step matrix and the verified --closeout decide
# the real final status, never a half-filled pass of the sender.
# Every artifact the client must NOT receive: the live quality holds PLUS every
# hold that was finalized after the three-day loop. Finalizing removes a key from
# .qualityHeld (so the closeout stops blocking on it), but the artifact is still
# below the 8.5 mark and must never be delivered -- the sender's only quality
# block is this list, so the finalized keys have to ride along in it.
_zhc_held_all() {
  state_get '((.qualityHeld // []) + ((.closeoutFinalizedHolds // []) | map(.key)) | unique) | join(",")'
}

_zhc_stage_send() {
  local _why="$1" _rc=0 _s _r
  # Re-derived on EVERY send, never trusted from an earlier export.
  export ZHC_QUALITY_HELD="$(_zhc_held_all)"
  export ZHC_GHL_MEDIA_URL="$(state_get '.ghlMediaLibraryUrl')"
  _s=$(state_get '.closeoutStatus')
  _r=$(state_get '.closeoutFailureReason')
  # DEC9 order L6 ("Supplied sound if H3 is silent", decision 4). The H3 text and
  # image routes declare native_audio:false and the supplied clip is empty by
  # default, so a film rendered on those routes has no sound track. MEASURE the
  # local file before every send and, only when it is SILENT, mux the bundled
  # celebration clip under the picture (video copied, picture never re-encoded).
  # An audible film is left byte-untouched. This is the one funnel every send
  # goes through (stage one, stage two, --redeliver), so it covers old renders.
  # A silent film that cannot be given sound is named; it is never sent as if it
  # had sound.
  local _vl; _vl=$(state_get '.celebrationVideoLocalPath')
  if [[ -n "$_vl" && "$_vl" != "null" && -s "$_vl" ]]; then
    local _snd_out _snd_rc=0
    _snd_out="$(bash "$SKILL_DIR/scripts/ensure-celebration-sound.sh" "$_vl" 2>&1)" || _snd_rc=$?
    log "$( [[ "$_snd_rc" == 0 ]] && echo INFO || echo ERROR )" "delivery[$_why]: celebration sound: $_snd_out"
    if [[ "$_snd_out" == STATUS=silent* ]]; then
      log "ERROR" "delivery[$_why]: the celebration video has no audible sound and could not be given any; it must not be reported as having sound"
    fi
  fi
  # The sender must read the SAME state file this process resolved from the env.
  export ZHC_STATE_FILE="$STATE_FILE"
  log "INFO" "delivery[$_why]: running slot-idempotent sender"
  bash "$SKILL_DIR/scripts/send-telegram-celebration.sh" >>"$LOG_FILE" 2>&1 || _rc=$?
  workforce_state_set "$STATE_FILE" --arg s "${_s:-generating}" --arg r "$_r" \
    '.closeoutStatus = $s | (if $r == "" then del(.closeoutFailureReason) else .closeoutFailureReason = $r end)' \
    >>"$LOG_FILE" 2>&1 || true
  return "$_rc"
}
# FIX-S36-06: fail-soft Command Center card for the closeout ITSELF, keyed per
# client slug, so a stuck closeout is board-VISIBLE. The helper never fails the
# caller and never messages a client (no MC_API_TOKEN -> silent no-op). Callable
# even before $_lock_slug is computed (defaults the slug to "default").
cc_card() {
  local sub="${1:-}"; [[ "$#" -gt 0 ]] && shift
  local helper="$SKILL_DIR/scripts/cc-closeout-task.sh"
  [[ -n "$sub" && -f "$helper" ]] || return 0
  ZHC_CLOSEOUT_SLUG="${_lock_slug:-default}" \
  ZHC_CLOSEOUT_COMPANY="$(state_get '.companyName' 2>/dev/null)" \
    bash "$helper" "$sub" "$@" >>"$LOG_FILE" 2>&1 || true
}

# ---- preflight ----
if [[ ! -f "$STATE_FILE" ]]; then
  log "ERROR" "no state file at $STATE_FILE -- nothing to close out"
  exit 1
fi
if ! "$WORKFORCE_PYTHON" "$COMPLETION_SCRIPT" "$STATE_FILE" --has-identity >>"$LOG_FILE" 2>&1; then
  log "ERROR" "no client build identity yet -- nothing to close out; state left unchanged"
  exit 1
fi
for cmd in jq curl openclaw; do
  if ! command -v "$cmd" >/dev/null 2>&1; then
    log "ERROR" "preflight: missing required command: $cmd"
    state_set ".closeoutStatus = \"failed\" | .closeoutFailureReason = \"preflight: missing $cmd\""
    exit 1
  fi
done

# ---- G3-CLOSEOUT-LOCK: per-client concurrency guard (prevents 2-3x paid spend) ----
# run-closeout.sh is launched from TWO */15 paths: resume-closeout-cron.sh (which
# acquires .closeout-resume.lock at 124-135) AND resume-workforce-build.sh:802,
# which nohup-launches this script directly and BYPASSES that lock. Worse, even
# the cron's own lock is released the moment that short-lived parent shell exits,
# while the detached run-closeout child keeps running for the multi-minute paid
# window. With no lock OWNED by run-closeout.sh itself, two concurrent runs for the
# SAME client both observe an unset result-URL during that window and BOTH call
# KIE.AI image + Veo video -> 2-3x spend per closeout.
# This guard makes the lock the script's own, so it covers EVERY invocation path.
# Pattern mirrors resume-closeout-cron.sh:124-135 (touch + mtime-age staleness).
# Keyed on the CLIENT/company slug -- NOT global -- so different clients still run
# in parallel; only same-client double-fires are serialized.
ZHC_STALE_LOCK_MINUTES="${ZHC_STALE_LOCK_MINUTES:-20}"
_lock_slug="$(jq -r '.companySlug // .companyName // empty' "$STATE_FILE" 2>/dev/null \
  | tr '[:upper:]' '[:lower:]' | tr -cs 'a-z0-9' '-' | sed 's/^-*//; s/-*$//')"
[[ -z "$_lock_slug" ]] && _lock_slug="default"
RUN_CLOSEOUT_LOCK_FILE="$OC_ROOT/workspace/.run-closeout.${_lock_slug}.lock"
if [[ "${WORKFORCE_RUNNER_OWNER:-}" != "$PPID" ]]; then
  exec "$WORKFORCE_PYTHON" "$_WORKFORCE_STATE_DIR/workforce_state.py" run "$STATE_FILE.closeout-runner" bash "$0" "$@"
fi

# ---- PRD-2.15 (v12.3.12): EARLY interviewQc check (before API-key preflight) ----
# If the interview QC hasn't passed, refuse immediately - no point checking API keys
# for a closeout we're about to refuse. This is a cheap token-free read.
_early_qc=$(jq -r '.interviewQc.status // empty' "$STATE_FILE" 2>/dev/null || true)
_early_build_done=$(jq -r '.buildCompletedAt // empty' "$STATE_FILE" 2>/dev/null || true)
if [[ -n "$_early_build_done" && "$_early_build_done" != "null" ]] && ! _qc_closeout_eligible "$_early_qc" && ! _zhc_receipt_ok; then
  # QC script search (best-effort, non-fatal if absent)
  _EARLY_QC_SCRIPT=""
  for _cand in \
    "${SKILL_DIR%/*}/23-ai-workforce-blueprint/scripts/qc-interview-completion.py" \
    "$OC_ROOT/skills/23-ai-workforce-blueprint/scripts/qc-interview-completion.py" \
    "$HOME/.openclaw/skills/23-ai-workforce-blueprint/scripts/qc-interview-completion.py" \
    "/data/.openclaw/skills/23-ai-workforce-blueprint/scripts/qc-interview-completion.py"; do
    [[ -f "$_cand" ]] && _EARLY_QC_SCRIPT="$_cand" && break
  done
  if [[ -n "$_EARLY_QC_SCRIPT" ]]; then
    # --write-state is a flag; the state path goes via --state (the old positional
    # form was rejected by argparse and silently no-op'd this QC re-check).
    python3 "$_EARLY_QC_SCRIPT" --write-state --state "$STATE_FILE" >>"$LOG_FILE" 2>&1 || true
    _early_qc=$(jq -r '.interviewQc.status // empty' "$STATE_FILE" 2>/dev/null || true)
  fi
  if ! _qc_closeout_eligible "$_early_qc" && ! _zhc_receipt_ok; then
    # FIX (false-negative #2): distinguish a QC GAP from an actually-incomplete
    # interview. When the owner HAS completed the interview (interviewComplete
    # =true) but interviewQc has not yet passed, this is a QC-PENDING state, NOT
    # an incomplete interview — labeling it "blocked-interview-incomplete" sent
    # operators chasing a finished interview. The interviewQc HARD GATE itself is
    # unchanged (QC != pass still blocks closeout); ONLY the status label + prose
    # are corrected. buildCompletedAt is already set here, so the interview is
    # done as far as the build is concerned.
    _early_interview_complete=$(jq -r '.interviewComplete // false' "$STATE_FILE" 2>/dev/null || echo false)
    if [[ "$_early_interview_complete" == "true" ]]; then
      _early_block_status="blocked-qc-pending"
      _early_block_reason="interviewQc.status=${_early_qc} (not pass/needs-review) but interviewComplete=true - interview IS complete; QC verdict pending. Run qc-interview-completion.py to reach status=pass or needs-review. NOT an incomplete interview."
    else
      _early_block_status="blocked-interview-incomplete"
      _early_block_reason="interviewQc.status=${_early_qc} (not pass/needs-review) - refusing to close out an unverified interview."
    fi
    log "ERROR" "BLOCKED (interviewQc gate): $_early_block_reason"
    # SK1-12: pass client-derived strings via jq --arg, never string-interpolate
    # them into the jq program. _early_block_reason embeds .interviewQc.status
    # (state-file data); a value containing a double-quote or jq syntax would
    # otherwise corrupt the state write or inject into the filter.
    workforce_state_set "$STATE_FILE" --arg reason "$_early_block_reason" --arg status "$_early_block_status" \
      '.closeoutStatus = $status | .closeoutBlockReason = $reason' || true
    _TS_EARLY=$(now_iso)
    workforce_state_set "$STATE_FILE" --arg reason "$_early_block_reason" --arg since "$_TS_EARLY" \
      '.closeoutBlockers = (
        (.closeoutBlockers // [])
        | map(select(.class != "STUCK_QC_FAILED"))
        | . + [{"class":"STUCK_QC_FAILED","reason":$reason,"since":$since,"escalatedAt":null,"cleared":false}]
      )' || true
    # CO-MINGLING GUARD (v12.4.0): operator escalation is OPT-IN. NO hardcoded chat.
    # Resolved once, near the top of this file, via the shared resolver.
    _OP_CHAT="${OPERATOR_CHAT_ID:-}"
    if [[ -n "$_OP_CHAT" ]] && command -v openclaw >/dev/null 2>&1 && [[ "${ZHC_SKIP_TG_PREFLIGHT:-0}" != "1" ]]; then
      openclaw message send --channel telegram -t "$_OP_CHAT" \
        -m "🚨 ZHC BLOCKED [STUCK_QC_FAILED] interviewQc.status=${_early_qc} - closeout refused for $(jq -r '.companyName // empty' "$STATE_FILE" 2>/dev/null). State: $STATE_FILE" \
        >>"$LOG_FILE" 2>&1 || true
    fi
    exit 0  # never fail-hard; watchdog + resume cron drive it
  fi
fi

# ---- fresh run: drop last run's skip records so a key that has since been
# supplied clears its warning instead of leaving it in the summary for ever.
# Finalized holds ("quality-held:") are NOT cleared: those are reported once.
workforce_state_set "$STATE_FILE" \
  '.closeoutSkippedLegs = [] | .closeoutWaivedLegs = ((.closeoutWaivedLegs // []) | map(select(startswith("skip:") | not)))' || true

if [[ -z "${KIE_API_KEY:-}" ]]; then
  # FIN-2: only kie.ai items need kie.ai. Picture two and the video are skipped;
  # stage one (org chart is drawn locally, the announcement, the Command Center
  # link) and Notion still run. Reported in the operator summary.
  log "WARN" "preflight: KIE_API_KEY not set -- skipping kie.ai items (picture two, celebration video); everything else runs"
  _zhc_skip_leg "kie-ai" "KIE_API_KEY not set"
fi
if [[ -z "${NOTION_API_TOKEN:-}" ]]; then
  # FIN-3: only Notion needs the Notion token. Reported exactly like the
  # no-shared-parent-page waiver at the Notion step.
  log "WARN" "preflight: NOTION_API_TOKEN not set -- skipping Notion only; everything else runs"
  _zhc_skip_leg "notion" "NOTION_API_TOKEN not set"
fi

# PRD-2.8 / FIN-4: there is no Telegram gateway preflight here. The old one sent a
# real "closeout gateway test" message on EVERY fire, and could page the operator
# once per resume fire. The delivery step's own confirmed send
# (send-telegram-celebration.sh, slot-idempotent, messageId recorded in state) is
# the health proof of record: stage one must reach the person, so its success is
# exactly the check the spec asks for.

build_completed_at=$(state_get '.buildCompletedAt')
if [[ -z "$build_completed_at" || "$build_completed_at" == "null" ]]; then
  log "INFO" "buildCompletedAt not set yet -- Skill 23 not done; nothing to do"
  # DEC8 WS17-a(2): never exit silently forever on a finished interview whose
  # build is parked or unset for more than a day. Tell the operator once and the
  # owner once (plain words); a second run sends nothing.
  _zhc_unbuilt_notice
  exit 0
fi

# ---- PRD-2.15 (v12.3.12): interviewQc HARD GATE --------------------------------
# The schema's own TODO (build-state-schema.json:506): run-closeout.sh should
# gate on interviewQc.status != 'pass' before proceeding. This wires that gate.
# A premature/seeded buildCompletedAt can no longer slip a half-interview into
# a celebration (e.g. a client at 21/30 with no QC run = REFUSED, not silently ignored).
# Gate is placed BEFORE the expensive generation preflight (KIE/Notion/TG checks)
# so a stalled interview is surfaced immediately without requiring API keys.
_qc_status=$(state_get '.interviewQc.status')
if ! _qc_closeout_eligible "$_qc_status" && ! _zhc_receipt_ok; then
  # Try to (re)compute it autonomously before deciding
  _QC_SCRIPT=""
  for _cand in \
    "${SKILL_DIR%/*}/23-ai-workforce-blueprint/scripts/qc-interview-completion.py" \
    "$OC_ROOT/skills/23-ai-workforce-blueprint/scripts/qc-interview-completion.py" \
    "$HOME/.openclaw/skills/23-ai-workforce-blueprint/scripts/qc-interview-completion.py" \
    "/data/.openclaw/skills/23-ai-workforce-blueprint/scripts/qc-interview-completion.py"; do
    [[ -f "$_cand" ]] && _QC_SCRIPT="$_cand" && break
  done
  if [[ -n "$_QC_SCRIPT" ]]; then
    log "INFO" "interviewQc.status=${_qc_status} - running qc-interview-completion.py --write-state --state (best-effort)"
    # --write-state is a flag; the state path goes via --state (the old positional
    # form was rejected by argparse and silently no-op'd this QC re-check).
    python3 "$_QC_SCRIPT" --write-state --state "$STATE_FILE" >>"$LOG_FILE" 2>&1 || true
    _qc_status=$(state_get '.interviewQc.status')
    log "INFO" "interviewQc.status after inline QC run: ${_qc_status}"
  fi
fi
if ! _qc_closeout_eligible "$_qc_status" && ! _zhc_receipt_ok; then
  # FIX (false-negative #2): as in the early gate, a QC gap with a COMPLETE
  # interview (interviewComplete=true) is a QC-PENDING state, not an incomplete
  # interview. buildCompletedAt is already set (checked above), so the interview
  # finished. Correct the status label/prose; the QC hard gate is unchanged.
  _interview_complete=$(state_get '.interviewComplete')
  if [[ "$_interview_complete" == "true" ]]; then
    _block_status="blocked-qc-pending"
    _block_reason="interviewQc.status=${_qc_status} (not pass/needs-review) but interviewComplete=true - interview IS complete; QC verdict pending. Run qc-interview-completion.py and ensure status=pass or needs-review. NOT an incomplete interview."
  else
    _block_status="blocked-interview-incomplete"
    _block_reason="interviewQc.status=${_qc_status} (not pass/needs-review) - refusing to close out an unverified interview. Run qc-interview-completion.py and ensure status=pass or needs-review."
  fi
  log "ERROR" "BLOCKED: $_block_reason"
  state_set ".closeoutStatus = \"$_block_status\" | .closeoutBlockReason = \"$_block_reason\""
  # Write closeoutBlockers entry so the operator surface (fleet-stuck-clients.sh) shows it
  _TS=$(now_iso)
  state_set "
    .closeoutBlockers = (
      (.closeoutBlockers // [])
      | map(select(.class != \"STUCK_QC_FAILED\"))
      | . + [{\"class\":\"STUCK_QC_FAILED\",\"reason\":\"$_block_reason\",\"since\":\"$_TS\",\"escalatedAt\":null,\"cleared\":false}]
    )
  " || true
  # Escalate operator via Telegram (non-fatal). CO-MINGLING GUARD (v12.4.0):
  # operator escalation is OPT-IN. NO hardcoded chat — empty => skip the send.
  # Resolved once, near the top of this file, via the shared resolver.
  _OPERATOR_CHAT="${OPERATOR_CHAT_ID:-}"
  if [[ -n "$_OPERATOR_CHAT" ]] && command -v openclaw >/dev/null 2>&1 && [[ "${ZHC_SKIP_TG_PREFLIGHT:-0}" != "1" ]]; then
    openclaw message send --channel telegram -t "$_OPERATOR_CHAT" \
      -m "🚨 ZHC BLOCKED [STUCK_QC_FAILED] interviewQc.status=${_qc_status} - closeout refused for $(state_get '.companyName'). Verify interview + run QC. State: $STATE_FILE" \
      >>"$LOG_FILE" 2>&1 || true
  fi
  exit 0  # never fail-hard; watchdog + resume cron drive it
fi
log "INFO" "interviewQc.status=${_qc_status} - gate cleared (build-eligible: pass|needs-review)"

# ---- v10.x: ZHC-STANDARD PREFLIGHT (libraries must be REAL on disk) -------
# buildCompletedAt alone is not proof: an agent could have written it while the
# role/SOP libraries are empty/thin. Re-verify the disk substance via Skill 23's
# verify-zhc-standard.sh (the single source of truth) BEFORE generating ANY
# closeout artifact. If the role/SOP library is not substantive, REFUSE to
# close out and let the resume cron re-fire the library build - never deliver a
# celebration for an empty workforce.
ZHC_STD_SCRIPT=""
for cand in \
  "$OC_ROOT/skills/23-ai-workforce-blueprint/scripts/verify-zhc-standard.sh" \
  "$HOME/.openclaw/skills/23-ai-workforce-blueprint/scripts/verify-zhc-standard.sh" \
  "/data/.openclaw/skills/23-ai-workforce-blueprint/scripts/verify-zhc-standard.sh"; do
  [[ -f "$cand" ]] && ZHC_STD_SCRIPT="$cand" && break
done
if [[ -n "$ZHC_STD_SCRIPT" ]]; then
  bash "$ZHC_STD_SCRIPT" >> "$LOG_FILE" 2>&1
  ZHC_STD_RC=$?
  # v10.x HARD FLOOR: rc 3 = department floor not met ON DISK (fewer than the
  # mandatory + industry vertical-pack departments, minus explicit declines -
  # measured against real folders, NOT the build-state JSON). rc 4 = role library
  # not done, rc 5 = SOP library not done. ALL THREE block closeout so a
  # HEAVILY-REDUCED workforce (3-dept / 6-dept / a seeded
  # build-state fiction) can never reach a celebration. The resume cron keeps
  # driving (never-stop) until the floor is instantiated + the libraries fill.
  if [[ "$ZHC_STD_RC" == "3" ]]; then
    log "ERROR" "ZHC-standard preflight FAILED (rc=3): DEPARTMENT FLOOR NOT MET ON DISK. The mandatory + matched vertical-pack departments are not all present as real folders (and were not explicitly declined). REFUSING to close out a HEAVILY-REDUCED workforce. The resume cron will re-fire the department floor + the build."
    state_set ".closeoutStatus = \"blocked-floor-incomplete\" | .closeoutBlockReason = \"verify-zhc-standard rc=3 (department floor not met on disk)\""
    exit 0
  fi
  if [[ "$ZHC_STD_RC" == "4" || "$ZHC_STD_RC" == "5" ]]; then
    log "ERROR" "ZHC-standard preflight FAILED (rc=$ZHC_STD_RC): role/SOP library not substantive on disk. REFUSING to close out an empty workforce. The resume cron will re-fire the library build."
    state_set ".closeoutStatus = \"blocked-libraries-incomplete\" | .closeoutBlockReason = \"verify-zhc-standard rc=$ZHC_STD_RC (role/SOP library not substantive)\""
    exit 0
  fi
  if [[ "$ZHC_STD_RC" != "0" && "$ZHC_STD_RC" != "6" ]]; then
    state_set '.closeoutStatus = "blocked-workforce-verification"'
    exit 1
  fi
  log "INFO" "ZHC-standard preflight rc=$ZHC_STD_RC (department floor + libraries verified substantive enough to close out)"
else
  log "ERROR" "Required verifier unavailable: verify-zhc-standard.sh"
  state_set '.closeoutStatus = "blocked-verifier-missing"'
  exit 1
fi

# ZHC welcome for a NEW client (shared-utils/zhc_welcome): once, after the interview is complete and the
# build is verified with closeout done. The script gates, locks and keeps the once-only marker shared with
# the update path; a failed send is retried by the next closeout run. Never fatal. OC_ZHC_WELCOME=0 turns it off;
# a fleet roll (BFR_ROLL_TAG set) never messages a client either.
zhc_welcome_step() {
  [[ "${OC_ZHC_WELCOME:-1}" == "0" ]] && return 0
  [[ -n "${BFR_ROLL_TAG:-}" ]] && return 0
  command -v python3 >/dev/null 2>&1 || return 0
  # A copy or fixture run (state file outside this root) must never message a live owner.
  [[ "$STATE_FILE" == "$OC_ROOT/workspace/.workforce-build-state.json" ]] || return 0
  local _zw
  for _zw in "$SKILL_DIR/../shared-utils/zhc_welcome/zhc_welcome.py" \
             "$OC_ROOT/skills/shared-utils/zhc_welcome/zhc_welcome.py"; do
    [[ -f "$_zw" ]] || continue
    python3 "$_zw" --root "$OC_ROOT" start >>"$LOG_FILE" 2>&1 || log "WARN" "zhc-welcome returned non-zero (non-fatal)"
    return 0
  done
  return 0
}

# ---- already done: a finished box is never re-checked ----
# This sits ABOVE the wiring, routing and provider-smoke preflights on purpose.
# A box whose closeout is done/sent is finished; re-running those preflights on
# every resume fire spent live provider calls (a pong per attempt) to re-prove a
# decision already made. Verified completion + cleanup, then exit.
closeout_status=$(state_get '.closeoutStatus')
if [[ "$closeout_status" == "done" || "$closeout_status" == "sent" ]] && "$WORKFORCE_PYTHON" "$COMPLETION_SCRIPT" "$STATE_FILE" --closeout >>"$LOG_FILE" 2>&1; then
  "$WORKFORCE_PYTHON" "$SKILL_DIR/scripts/cleanup-closeout.py" "$STATE_FILE" >>"$LOG_FILE" 2>&1 || log "WARN" "Verified cleanup pending; recovery identity retained"
  log "INFO" "closeoutStatus=$closeout_status -- verified completion; cleanup retried"
  zhc_welcome_step
  exit 0
fi

# ---- FIN-D: --redeliver -- re-send only, never regenerate ------------------
# For a client whose closeout is anything other than done: re-sends stage one
# and any FINISHED stage-two item straight from what is already in state.
# It sits AFTER the build, interview-QC and department-floor gates and the
# already-done check, so it can never tell a client "your company is built" on a
# box that fails them. The
# sender is slot-idempotent, so running this twice sends nothing the second time.
if [[ "$ZHC_REDELIVER" -eq 1 ]]; then
  _rd_status=$(state_get '.closeoutStatus')
  if [[ "$_rd_status" == "done" || "$_rd_status" == "sent" ]]; then
    log "INFO" "redeliver: closeoutStatus=$_rd_status -- nothing to redeliver"
    exit 0
  fi
  if owner_sends_held; then
    log "WARN" "redeliver: OWNER SENDS HELD (${OWNER_SENDS_HOLD_REASON}) -- nothing sent"
    exit 0
  fi
  _rd_held="$(_zhc_held_all)"
  export ZHC_QUALITY_HELD="$_rd_held"
  _rd_waived=",$(state_get '.closeoutWaivedLegs // [] | join(",")'),"
  _rd_held_csv=",${_rd_held},"
  # A finished stage-two item is one whose artifact exists and is not held/waived.
  _rd_gate() { case "$_rd_held_csv" in *",$1,"*) printf 'held' ;; *) printf 'pass' ;; esac; }
  export ZHC_GATE_ORG_CHART="$(_rd_gate org_chart)"
  export ZHC_GATE_FLOW_DIAGRAM="$(_rd_gate flow_diagram)"
  export ZHC_GATE_CLOSEOUT_DOCS="$(_rd_gate closeout_docs)"
  _rd_video="pass"
  [[ "$_rd_held_csv" == *",celebration_video,"* ]] && _rd_video=held
  case "$_rd_waived" in *",celebration-video,"*) _rd_video=skipped ;; esac
  export ZHC_VIDEO_STATUS="$_rd_video"
  export ZHC_GHL_MEDIA_URL="$(state_get '.ghlMediaLibraryUrl')"
  log "INFO" "redeliver: re-sending stage one and finished stage-two items (no regeneration)"
  if _zhc_stage_send "redeliver"; then
    log "INFO" "redeliver: done"
  else
    log "WARN" "redeliver: at least one slot is still undelivered -- the resume cron retries it"
  fi
  exit 0
fi

# B5: HARD verify-wiring.sh precondition — wiring must be done before closeout
VERIFY_WIRING_SCRIPT=""
for _vw_cand in \
  "$OC_ROOT/skills/23-ai-workforce-blueprint/scripts/verify-wiring.sh" \
  "$HOME/.openclaw/skills/23-ai-workforce-blueprint/scripts/verify-wiring.sh" \
  "/data/.openclaw/skills/23-ai-workforce-blueprint/scripts/verify-wiring.sh"; do
  [[ -f "$_vw_cand" ]] && VERIFY_WIRING_SCRIPT="$_vw_cand" && break
done
if [[ -n "$VERIFY_WIRING_SCRIPT" ]]; then
  bash "$VERIFY_WIRING_SCRIPT" --all >> "$LOG_FILE" 2>&1
  VERIFY_WIRING_RC=$?
  if [[ "$VERIFY_WIRING_RC" != "0" ]]; then
    log "ERROR" "verify-wiring.sh preflight FAILED (rc=$VERIFY_WIRING_RC): one or more departments are not properly registered/reachable. REFUSING to close out an unwired workforce. The resume cron will re-fire wiring."
    state_set ".closeoutStatus = \"blocked-wiring-incomplete\" | .closeoutBlockReason = \"verify-wiring.sh rc=$VERIFY_WIRING_RC (registration/reachability not verified)\""
    exit 0
  fi
  log "INFO" "verify-wiring.sh preflight rc=$VERIFY_WIRING_RC (wiring verified)"
else
  log "ERROR" "Required verifier unavailable: verify-wiring.sh"
  state_set '.closeoutStatus = "blocked-verifier-missing"'
  exit 1
fi

# B6: HARD verify-routing.sh precondition — routing must be clean before closeout.
# A box with a broken routing defect (CEO builds inline instead of routing to departments)
# MUST NOT close out — the workforce is not operational. Wires apply-routing-fix.sh as
# the remediation path. Exit-0 on failure (same pattern as B5) so the resume cron re-fires.
# Skip via ZHC_SKIP_ROUTING_PREFLIGHT=1 in unit-test environments.
if [[ "${ZHC_SKIP_ROUTING_PREFLIGHT:-0}" != "1" ]]; then
  VERIFY_ROUTING_SCRIPT=""
  for _vr_cand in \
    "${SKILL_DIR%/*}/scripts/verify-routing.sh" \
    "$OC_ROOT/skills/scripts/verify-routing.sh" \
    "$HOME/.openclaw/skills/scripts/verify-routing.sh" \
    "/data/.openclaw/skills/scripts/verify-routing.sh" \
    "$OC_ROOT/scripts/verify-routing.sh" \
    "$OC_ROOT/onboarding/scripts/verify-routing.sh"; do
    [[ -f "$_vr_cand" ]] && VERIFY_ROUTING_SCRIPT="$_vr_cand" && break
  done
  # Fallback: search from onboarding dir peer-location
  if [[ -z "$VERIFY_ROUTING_SCRIPT" ]]; then
    _vr_peer="${SKILL_DIR%/*}/scripts/verify-routing.sh"
    [[ -f "$_vr_peer" ]] && VERIFY_ROUTING_SCRIPT="$_vr_peer"
  fi
  if [[ -n "$VERIFY_ROUTING_SCRIPT" ]]; then
    bash "$VERIFY_ROUTING_SCRIPT" >> "$LOG_FILE" 2>&1
    VERIFY_ROUTING_RC=$?
    if [[ "$VERIFY_ROUTING_RC" != "0" ]]; then
      # FIN-5: routing is a warning in the operator summary, not a block. Nothing
      # about the celebration needs routing to be clean; a defect is surfaced, and
      # the remediation path stays the same (apply-routing-fix.sh).
      log "WARN" "verify-routing.sh preflight rc=$VERIFY_ROUTING_RC: routing defect detected (CEO missing one or more routing-fix layers). Continuing (FIN-5: warning in the operator summary); fix with scripts/apply-routing-fix.sh."
      _zhc_skip_leg "routing" "verify-routing.sh rc=$VERIFY_ROUTING_RC (routing defect — run apply-routing-fix.sh)"
    else
      log "INFO" "verify-routing.sh preflight rc=$VERIFY_ROUTING_RC (routing verified clean)"
    fi
  else
    log "WARN" "verify-routing.sh not found -- routing check skipped (FIN-5: warning only)"
    _zhc_skip_leg "routing" "verify-routing.sh not installed (routing unchecked)"
  fi
fi

# B7: HARD provider-capability smoke test — run ON box with client's own keys.
# Detects: (a) live agent probe fail, (b) memory search throw, (c) multimodal
# enabled against a text-only embedding provider (the silent memory-death class).
# On failure: sets closeoutStatus=blocked-provider-mismatch + alerts operator.
# Skip via ZHC_SKIP_PROVIDER_SMOKE=1 in unit-test environments.
# Once per build: providerSmokeBuildId records the build whose provider health
# check already passed, so a resume fire for the SAME build never spends another
# live provider call. A new build id runs the check again.
if [[ "${ZHC_SKIP_PROVIDER_SMOKE:-0}" != "1" ]]; then
  PROVIDER_SMOKE_SCRIPT=""
  for _ps_cand in \
    "${SKILL_DIR%/*}/scripts/smoke-test-provider-capabilities.sh" \
    "$OC_ROOT/skills/scripts/smoke-test-provider-capabilities.sh" \
    "$HOME/.openclaw/skills/scripts/smoke-test-provider-capabilities.sh" \
    "/data/.openclaw/skills/scripts/smoke-test-provider-capabilities.sh" \
    "$OC_ROOT/scripts/smoke-test-provider-capabilities.sh" \
    "$OC_ROOT/onboarding/scripts/smoke-test-provider-capabilities.sh"; do
    [[ -f "$_ps_cand" ]] && PROVIDER_SMOKE_SCRIPT="$_ps_cand" && break
  done
  _smoke_build_id=$(state_get '.buildId')
  _smoke_passed_build=$(state_get '.providerSmokeBuildId')
  if [[ -n "$_smoke_build_id" && "$_smoke_passed_build" == "$_smoke_build_id" ]]; then
    log "INFO" "provider smoke already passed for buildId=$_smoke_build_id (providerSmokeBuildId) -- not running it again for this build"
  elif [[ -n "$PROVIDER_SMOKE_SCRIPT" ]]; then
    SMOKE_STATE_FILE="$STATE_FILE" \
    SMOKE_OPERATOR_CHAT_ID="${OPERATOR_CHAT_ID:-}" \
    bash "$PROVIDER_SMOKE_SCRIPT" >> "$LOG_FILE" 2>&1
    PROVIDER_SMOKE_RC=$?
    if [[ "$PROVIDER_SMOKE_RC" != "0" ]]; then
      # FIN-5: a failing provider probe is a WARNING in the operator summary, not
      # a block. The celebration does not depend on the probe; the operator gets
      # the mismatch named so the config still gets fixed (memorySearch et al).
      log "WARN" "smoke-test-provider-capabilities.sh rc=$PROVIDER_SMOKE_RC: provider capability mismatch or live probe failure. Continuing (FIN-5: warning in the operator summary); check the log and fix openclaw.json."
      _zhc_skip_leg "provider-probe" "smoke-test-provider-capabilities.sh rc=$PROVIDER_SMOKE_RC (capability mismatch or probe failure — fix memorySearch config)"
    else
      log "INFO" "smoke-test-provider-capabilities.sh preflight rc=$PROVIDER_SMOKE_RC (provider capabilities verified)"
      if [[ -n "$_smoke_build_id" ]]; then
        state_set ".providerSmokeBuildId = \"$_smoke_build_id\""
        log "INFO" "providerSmokeBuildId=$_smoke_build_id recorded -- the provider smoke runs once per build"
      else
        log "WARN" "buildId is absent from state -- providerSmokeBuildId not recorded; the provider smoke will run again on the next fire"
      fi
    fi
  else
    log "WARN" "smoke-test-provider-capabilities.sh not installed -- provider probe skipped (FIN-5: warning only)"
    _zhc_skip_leg "provider-probe" "smoke-test-provider-capabilities.sh not installed (provider probe unchecked)"
  fi
fi

closeout_status=$(state_get '.closeoutStatus')

# ---- transition pending → generating (idempotent) ----
if [[ "$closeout_status" != "generating" ]]; then
  state_set ".closeoutStatus = \"generating\" | .closeoutStartedAt = \"$(now_iso)\""
  log "INFO" "closeout started -- closeoutStatus transitioned to generating"
fi

# PRD-2.8: REGISTER the DEDICATED CLOSEOUT RESUME CRON (loop registry entry).
# This is a SEPARATE cron from workforce-build-resume (Skill 23). It fires every
# 15 min, checks all 7 closeoutDeliverables legs, and self-removes when done.
# Idempotent: skip if .closeoutResumeUuid is already set in state.
existing_cron_uuid=$(state_get '.closeoutResumeUuid')
if [[ -z "$existing_cron_uuid" || "$existing_cron_uuid" == "null" ]]; then
  RESUME_CRON_SCRIPT="$SKILL_DIR/scripts/resume-closeout-cron.sh"
  if [[ -f "$RESUME_CRON_SCRIPT" ]] && command -v openclaw >/dev/null 2>&1; then
    log "INFO" "registering dedicated closeout-resume cron (PRD-2.8 loop registry)"
    # FIX-XC-08a: use `--cron` (the real flag; `--schedule` DOES NOT EXIST and
    # fails registration) and `--no-deliver` so this */15 operator-plumbing cron
    # stays SILENT — on CLI 2026.6.8 `cron add --command` defaults to
    # delivery=announce, which would spam the client's chat 96×/day. --no-deliver
    # is feature-detected and dropped (with a no-flag retry) on older CLIs.
    closeout_cron_help="$(openclaw cron add --help 2>&1 || true)"
    closeout_no_deliver=()
    if printf '%s' "$closeout_cron_help" | grep -qE '(^|[[:space:]])--no-deliver([[:space:]]|$)'; then
      closeout_no_deliver=(--no-deliver)
    fi
    cron_register_output=$(openclaw cron add \
      --name "closeout-resume" \
      --cron "*/15 * * * *" \
      --command "bash $RESUME_CRON_SCRIPT" \
      "${closeout_no_deliver[@]}" \
      --json 2>>"$LOG_FILE" || true)
    if [[ -z "$cron_register_output" && ${#closeout_no_deliver[@]} -gt 0 ]]; then
      cron_register_output=$(openclaw cron add \
        --name "closeout-resume" \
        --cron "*/15 * * * *" \
        --command "bash $RESUME_CRON_SCRIPT" \
        --json 2>>"$LOG_FILE" || true)
    fi
    cron_uuid=$(printf '%s' "$cron_register_output" | jq -r '.uuid // .id // empty' 2>/dev/null || true)
    if [[ -n "$cron_uuid" && "$cron_uuid" != "null" ]]; then
      state_set ".closeoutResumeUuid = \"$cron_uuid\" | .closeoutResumeRegisteredAt = \"$(now_iso)\""
      log "INFO" "closeout-resume cron registered: uuid=$cron_uuid (loop-registry: resume-closeout-cron)"
    else
      log "WARN" "could not register closeout-resume cron (openclaw cron add returned no UUID) -- resume will fall back to workforce-build-resume cron"
    fi
  else
    log "WARN" "resume-closeout-cron.sh or openclaw CLI not found -- skipping cron registration"
  fi
else
  log "INFO" "closeout-resume cron already registered (uuid=$existing_cron_uuid) -- skipping re-registration"
fi

# ----------------------------------------------------------------------
# STEP 1 -- Command Center (FIN-6): READ the existing link, install nothing.
# ----------------------------------------------------------------------
# Through the 8-phase-inline era this step ran Skill 32's full installer. Any
# unfinished install deferred the whole closeout and nothing was delivered. Now
# the closeout only reads .commandCenterUrl and .commandCenterStatus: a finished
# install ships its link in the stage-one message; an unfinished one is NAMED in
# the message and left for the 15-minute build-resume job (resume-workforce-
# build.sh) to finish. Nothing here blocks a celebration.
cc_status=$(state_get '.commandCenterStatus')
_cc_url_step1=$(state_get '.commandCenterUrl')
if [[ "$cc_status" == "done" && -n "$_cc_url_step1" && "$_cc_url_step1" != "null" ]]; then
  log "INFO" "step=1 command-center: done -- link=$_cc_url_step1"
else
  log "WARN" "step=1 command-center: not finished (status=${cc_status:-<unset>}) -- the stage-one message says so; the 15-minute build-resume job finishes it"
  _zhc_skip_leg "command-center" "Command Center install not finished (status=${cc_status:-<unset>}) — the build-resume job continues it"
fi
# FIX-S36-06: land a card on the Command Center kanban the closeout just built,
# and move it to in_progress (pending -> generating). Fail-soft: never blocks.
cc_card start

# ----------------------------------------------------------------------
# v10.X.4: step-level idempotency.
#
# Through v10.X.3 each step that failed called fail_closeout() and exited
# immediately, which is what blocked Notion + Telegram on a prior client run
# even though Notion was buildable. Now each step has its own try/catch,
# records STEP_<NAME>_STATUS = ok|failed|skipped, and run-closeout continues
# regardless. At the end we evaluate the matrix:
#
#   * If Inf1 OR Inf2 OR Telegram failed  -> closeoutStatus = failed
#   * If only Notion and/or Video failed  -> closeoutStatus = partial
#                                            (with closeoutPartialArtifacts)
#   * If 5/6 or 6/6 succeed               -> closeoutStatus = done
#
# The telegram step itself adapts: if Video failed, slot 4 sends a text-only
# "celebration video deferred" message instead of skipping silently.
# ----------------------------------------------------------------------

# Common helpers for step-level idempotency.
run_step() {
  # run_step <name> <script> [args...]
  local name="$1"; shift
  local script="$1"; shift
  log "INFO" "step=$name: starting ($script $*)"
  if bash "$script" "$@"; then
    eval "STEP_${name}_STATUS=ok"
    log "INFO" "step=$name: ok"
  else
    eval "STEP_${name}_STATUS=failed"
    log "ERROR" "step=$name: failed (see log)"
  fi
}

# ----------------------------------------------------------------------
# THE 8.5 QUALITY GATE (MANDATORY) -- see QUALITY-GATE.md
#
# Systemic requirement: no closeout artifact (org chart, flow diagram, Notion
# closeout doc) may be delivered to the client until the running agent has
# RATED it 1-10 and it scores >= ZHC_QUALITY_MIN (default 8.5) AND passes its
# QC checks. Below the bar => iterate/regenerate and re-rate, up to
# ZHC_QUALITY_MAX_ATTEMPTS (default 3). If it still cannot pass, HOLD the
# artifact (do NOT deliver it) and flag for human review. NEVER ship subpar.
#
# The agent that runs this skill is the rater + QC. The artifact-generating
# scripts (generate-infographics.sh) are deterministic enough to regenerate;
# the rating itself is performed by the agent against the rubric in
# QUALITY-GATE.md. This block enforces the LOOP + HOLD mechanics so a subpar
# artifact can never silently flow into the delivery (Telegram / media library
# / GHL / Drive) step.
# ----------------------------------------------------------------------
ZHC_QUALITY_MIN="${ZHC_QUALITY_MIN:-8.5}"
ZHC_QUALITY_MAX_ATTEMPTS="${ZHC_QUALITY_MAX_ATTEMPTS:-3}"
# FIN-B: how many DAYS a held item keeps being retried before it is reported once
# and stops blocking. The 8.5 mark above is unchanged.
ZHC_HOLD_MAX_DAYS="${ZHC_HOLD_MAX_DAYS:-3}"

# rate_meets_gate <score> -> returns 0 if score >= ZHC_QUALITY_MIN
rate_meets_gate() {
  awk -v s="$1" -v min="$ZHC_QUALITY_MIN" 'BEGIN { exit !(s+0 >= min+0) }'
}

# read the agent-supplied rating for an artifact from the state file. The agent
# writes its honest 1-10 score (against the QUALITY-GATE.md rubric) plus a
# one-line justification into state before re-invoking the gate. Field shape:
#   .qualityRatings.<artifact> = { score: <num>, qc: "pass"|"fail", note: "..." }
# If unrated, returns empty so the gate forces a (re)generate+rate cycle.
gate_get_score() { state_get ".qualityRatings.${1}.score"; }
gate_get_qc()    { state_get ".qualityRatings.${1}.qc"; }

# generate_rate_gate <artifact-key> <step-name> <generator-script> [args...]
#
# Runs the artifact generator, then enforces the gate. Loop:
#   generate -> (agent rates+QCs into state) -> if score >= MIN AND qc==pass:
#   deliver-eligible; else iterate (regenerate) up to ZHC_QUALITY_MAX_ATTEMPTS.
# On exhaustion: mark the artifact HELD (qualityHeld[] += key) so the delivery
# steps skip it and the operator can review, rather than shipping below 8.5.
#
# Sets GATE_<STEPNAME>_RESULT = pass|held and STEP_<STEPNAME>_STATUS = ok|failed.
generate_rate_gate() {
  local key="$1"; shift
  local name="$1"; shift
  local script="$1"; shift

  local attempt=0 score qc gen_rc=0

  # Attempt count + last generator exit code are exported to the caller so a leg
  # that genuinely cannot land (video failing every attempt, Notion unable to
  # publish) can be WAIVED instead of blocking the closeout forever.
  eval "GATE_${name}_ATTEMPTS=0"
  eval "GATE_${name}_RC=0"

  # Supervisor-QC defect 4: a hold that has already been FINALIZED (the 3-day
  # quality loop below is exhausted, one operator summary is owed) must never
  # re-run the paid generator on the next closeout fire. Finalization removes
  # the key from .qualityHeld, so the held-list guard further down cannot see
  # it any more; .closeoutFinalizedHolds -- the ledger THIS finalize branch
  # writes -- is the authoritative record. Read it the same way the closeout
  # does (a key match on the ledger array) and skip-only, exactly like the
  # held items: GATE result stays "held" so the delivery steps and the final
  # verification keep treating the leg as not-produced, without spending the
  # paid backend again. The item is still named once in the operator summary.
  _zhc_fin_hold="$(state_get '.closeoutFinalizedHolds // [] | map(select(.key == "'"${key}"'")) | first // empty')"
  if [[ -n "$_zhc_fin_hold" ]]; then
    log "INFO" "gate[$key]: hold already finalized (at $(state_get '.closeoutFinalizedHolds // [] | map(select(.key == "'"${key}"'")) | first | .finalizedAt // empty')) -- skip-only, the paid generator is never re-run on a finalized hold"
    eval "GATE_${name}_RESULT=held"
    return 0
  fi
  # FIN-B (v12.7.0): a held item is retried ONCE A DAY for three days, then it is
  # listed once in the operator summary with its best score and stops blocking the
  # closeout. The 8.5 mark itself is unchanged. Prior behavior: "awaiting operator
  # review" forever, released by nobody.
  # Day accounting lives in .qualityHeldAttempts.<key>: "days" holds each UTC day
  # that generation actually ran (the first run counts), "best" the best score so
  # far. A retry is a run on a LATER day; a second fire on the same day is skipped
  # so the paid backend is never spent twice in one day.
  _zhc_hold_today="${ZHC_HOLD_TODAY:-$(date -u +%Y-%m-%d)}"
  _zhc_hold_days=$(jq -r --arg k "$key" '.qualityHeldAttempts[$k].days // [] | length' "$STATE_FILE" 2>/dev/null)
  [[ "$_zhc_hold_days" =~ ^[0-9]+$ ]] || _zhc_hold_days=0
  _zhc_hold_last=$(jq -r --arg k "$key" '.qualityHeldAttempts[$k].days // [] | last // empty' "$STATE_FILE" 2>/dev/null)
  _zhc_is_held=0
  state_get '.qualityHeld // [] | index("'"$key"'")' | grep -q '[0-9]' && _zhc_is_held=1
  if [[ "$_zhc_is_held" -eq 1 ]]; then
    if [[ "$_zhc_hold_days" -ge "$ZHC_HOLD_MAX_DAYS" ]]; then
      _zhc_hold_best=$(state_get ".qualityHeldAttempts.$key.best")
      log "ERROR" "gate[$key]: still below $ZHC_QUALITY_MIN after $_zhc_hold_days days of trying -- finalizing the hold (best score=${_zhc_hold_best:-unknown}); it is reported ONCE in the operator summary and no longer blocks the closeout"
      workforce_state_set "$STATE_FILE" --arg k "$key" --arg best "${_zhc_hold_best:-}" --arg note "quality-held:${key}@${_zhc_hold_best:-unknown}" \
        '.closeoutFinalizedHolds = (((.closeoutFinalizedHolds // []) | map(select(.key != $k))) + [{"key":$k,"bestScore":$best,"finalizedAt":(now|todate)}])
         | .closeoutWaivedLegs = (((.closeoutWaivedLegs // []) - [$note]) + [$note] | unique)
         | .qualityHeld = ((.qualityHeld // []) - [$k])' || true
      _zhc_operator_notice "Quality gate HOLD FINALIZED: closeout artifact '$key' stayed below $ZHC_QUALITY_MIN/10 for $_zhc_hold_days days (best score ${_zhc_hold_best:-unknown}). It is NOT delivered to the client and will not be."
      eval "GATE_${name}_RESULT=held"
      return 0
    fi
    if [[ "$_zhc_hold_last" == "$_zhc_hold_today" ]]; then
      log "WARN" "gate[$key]: held; already tried today ($_zhc_hold_today, day $_zhc_hold_days/$ZHC_HOLD_MAX_DAYS) -- waiting for tomorrow's retry"
      eval "GATE_${name}_RESULT=held"
      return 0
    fi
    log "INFO" "gate[$key]: held; daily retry $_zhc_hold_days->$((_zhc_hold_days + 1))/$ZHC_HOLD_MAX_DAYS today ($_zhc_hold_today)"
  fi

  # Record today's attempt up front (idempotent per day) so a crash mid-cycle
  # can never retry twice in one day.
  workforce_state_set "$STATE_FILE" --arg k "$key" --arg d "$_zhc_hold_today" \
    '.qualityHeldAttempts[$k].days = (((.qualityHeldAttempts[$k].days // []) - [$d]) + [$d])' || true

  while (( attempt < ZHC_QUALITY_MAX_ATTEMPTS )); do
    attempt=$((attempt + 1))
    log "INFO" "gate[$key]: generate attempt $attempt/$ZHC_QUALITY_MAX_ATTEMPTS ($script $*)"
    if bash "$script" "$@"; then
      eval "STEP_${name}_STATUS=ok"
    else
      gen_rc=$?
      eval "GATE_${name}_ATTEMPTS=$attempt"
      eval "GATE_${name}_RC=$gen_rc"
      eval "STEP_${name}_STATUS=failed"
      log "ERROR" "gate[$key]: generator failed on attempt $attempt (see log)"
      # a generator hard-failure is not a rating failure; let the step matrix
      # handle it. Stop the gate loop -- there is nothing to rate.
      eval "GATE_${name}_RESULT=held"
      workforce_state_set "$STATE_FILE" --arg k "$key" \
        '.qualityHeld = ((.qualityHeld // []) + [$k] | unique)' || true
      return 0
    fi
    eval "GATE_${name}_ATTEMPTS=$attempt"
    eval "GATE_${name}_RC=$gen_rc"

    # BUG B FIX (8.5 self-rating gate held artifacts): the rating used to depend
    # ENTIRELY on a human/agent writing .qualityRatings.<key> — so an UNATTENDED
    # run (resume cron's `nohup bash run-closeout.sh`) never got a rating, every
    # artifact stayed null, and was HELD silently forever. We now RUN a
    # deterministic rate+QC step that ALWAYS writes a real rating (pass or fail
    # with a reason) so the gate can RELEASE on pass or fail LOUD — never leave
    # .qualityRatings null with the artifact silently held. An agent that wants a
    # higher subjective bar can still overwrite this rating before this point.
    score=$(gate_get_score "$key")
    qc=$(gate_get_qc "$key")
    if [[ -z "$score" ]]; then
      RATE_SCRIPT="$SKILL_DIR/scripts/qc-rate-artifacts.sh"
      if [[ -f "$RATE_SCRIPT" ]]; then
        log "INFO" "gate[$key]: no agent rating present -- running deterministic rate+QC (qc-rate-artifacts.sh --key $key)"
        ZHC_STATE_FILE="$STATE_FILE" ZHC_LOG_FILE="$LOG_FILE" ZHC_QUALITY_MIN="$ZHC_QUALITY_MIN" \
          bash "$RATE_SCRIPT" --key "$key" --state "$STATE_FILE" >>"$LOG_FILE" 2>&1 || \
          log "WARN" "gate[$key]: qc-rate-artifacts.sh returned non-zero (see log)"
        score=$(gate_get_score "$key")
        qc=$(gate_get_qc "$key")
      else
        log "WARN" "gate[$key]: qc-rate-artifacts.sh not found at $RATE_SCRIPT -- cannot auto-rate"
      fi
    fi
    if [[ -z "$score" ]]; then
      log "ERROR" "gate[$key]: artifact STILL has no rating after deterministic rater (qualityRatings.$key null). FAILING LOUD: holding for human review rather than shipping unrated."
      eval "GATE_${name}_RESULT=held"
      state_set ".qualityHeld = ((.qualityHeld // []) + [\"$key\"] | unique) | .closeoutHoldReason = \"quality-gate: $key has no rating (auto-rater could not score it)\"" || true
      return 0
    fi

    if rate_meets_gate "$score" && [[ "$qc" == "pass" ]]; then
      log "INFO" "gate[$key]: PASS (score=$score >= $ZHC_QUALITY_MIN, qc=$qc) -- deliver-eligible"
      eval "GATE_${name}_RESULT=pass"
      state_set ".qualityHeld = ((.qualityHeld // []) - [\"$key\"])" || true
      return 0
    fi

    log "WARN" "gate[$key]: BELOW GATE (score=$score, min=$ZHC_QUALITY_MIN, qc=$qc) on attempt $attempt -- iterate + regenerate + re-rate"
    # clear the stale rating so the next loop forces a fresh self-rate
    state_set "del(.qualityRatings.${key})" || true
  done

  log "ERROR" "gate[$key]: could not reach $ZHC_QUALITY_MIN after $ZHC_QUALITY_MAX_ATTEMPTS attempts -- HOLDING (not delivering); retried once a day for $ZHC_HOLD_MAX_DAYS days, then reported once to the operator (FIN-B)"
  eval "GATE_${name}_RESULT=held"
  workforce_state_set "$STATE_FILE" --arg k "$key" --arg s "$score" --arg min "$ZHC_QUALITY_MIN" --arg tries "$ZHC_QUALITY_MAX_ATTEMPTS" \
    '.qualityHeld = ((.qualityHeld // []) + [$k] | unique)
     | .qualityHeldAttempts[$k].best = $s
     | .closeoutHoldReason = ("quality-gate: " + $k + " below " + $min + " after " + $tries + " attempts")' || true
  [[ "$_zhc_is_held" -eq 0 ]] && _zhc_operator_notice "Quality gate HOLD: closeout artifact '$key' could not reach $ZHC_QUALITY_MIN/10 after $ZHC_QUALITY_MAX_ATTEMPTS attempts. NOT delivered. It is retried once a day for $ZHC_HOLD_MAX_DAYS days."
  return 0
}

# Defaults so referencing an unset step does not trip set -u.
STEP_INF1_STATUS=skipped
STEP_INF2_STATUS=skipped
STEP_VISUAL_STATUS=skipped
STEP_VIDEO_STATUS=skipped
STEP_NOTION_STATUS=skipped
STEP_TELEGRAM_STATUS=skipped
GATE_INF1_RESULT=held
GATE_INF2_RESULT=held
GATE_VIDEO_RESULT=held
GATE_NOTION_RESULT=held


# ----------------------------------------------------------------------
# STEP 2 -- Infographic #1 (Workforce Structure) -- STAGE ONE, drawn locally.
# PRD-2.8: after the 8.5 quality gate passes, ASSERT the connector-tree
# requirement programmatically via qc-assert-org-chart-connector-tree.sh.
# This is NOT just documentation - it is a hard check.
# FIN-A: this step moved AHEAD of the kie.ai visual set: the org chart is drawn
# locally and free, so stage one never waits on a vendor.
# ----------------------------------------------------------------------
if [[ -n "$(state_get '.infographic1Url')" && "$(state_get '.infographic1Url')" != "null" && "$(gate_get_score org_chart)" != "" ]] && rate_meets_gate "$(gate_get_score org_chart)" && [[ "$(gate_get_qc org_chart)" == "pass" ]]; then
  log "INFO" "step=2 infographic-1: already done + gate-passed -- skipping"
  STEP_INF1_STATUS=ok
  GATE_INF1_RESULT=pass
else
  # RATE + QC + 8.5 GATE: generate the org chart, then the agent must self-rate
  # it 1-10 against the Org Chart rubric in QUALITY-GATE.md (visible connector
  # lines / true reporting tree is the #1 requirement) and QC it. Loops until
  # >= ZHC_QUALITY_MIN or HOLDS for human review. Below 8.5 is never delivered.
  generate_rate_gate org_chart INF1 "$SKILL_DIR/scripts/generate-infographics.sh" structure
fi

# PRD-2.8: ORG-CHART CONNECTOR-TREE ASSERTION (runs AFTER gate passes).
# The 8.5 gate alone is agent-self-rated. This is a PROGRAMMATIC assertion
# that the rendered HTML actually has connector lines (not a card grid).
# On failure: regenerate (clear gate score so the loop re-runs) then re-assert.
# If assertion still fails after ZHC_QUALITY_MAX_ATTEMPTS, HOLD the artifact.
if [[ "$GATE_INF1_RESULT" == "pass" ]]; then
  # ZHC_ORGCHART_QC_SCRIPT env override allows test harnesses to inject a stub.
  ORG_CHART_QC_SCRIPT="${ZHC_ORGCHART_QC_SCRIPT:-${SKILL_DIR}/scripts/qc-assert-org-chart-connector-tree.sh}"
  if [[ -x "$ORG_CHART_QC_SCRIPT" || -f "$ORG_CHART_QC_SCRIPT" ]]; then
    log "INFO" "step=2 org-chart connector-tree assertion (PRD-2.8)"
    ct_rc=0
    bash "$ORG_CHART_QC_SCRIPT" >>"$LOG_FILE" 2>&1 || ct_rc=$?
    if [[ "$ct_rc" -eq 0 ]]; then
      log "INFO" "step=2 org-chart connector-tree ASSERTED (pass)"
    elif [[ "$ct_rc" -eq 3 ]]; then
      # PRD-2.15 (v12.3.12): rc=3 means NO artifact (no HTML/PNG rendered - Playwright crash,
      # missing Chromium, or fresh-VPS). This is NOT inconclusive - it is a HARD operator-visible
      # HOLD. The prior "proceed on agent rating" was the exact silent failure mode that let a client
      # get a green while Playwright had never run. Changed from WARN+proceed to ERROR+escalate.
      _inf1_fail_reason="playwright-rc3: org-chart renderer returned no HTML/PNG artifact (Playwright crash or Chromium missing on this host)"
      log "ERROR" "step=2 org-chart rc=3 - NO artifact rendered. Classifying as HARD HOLD (not inconclusive). Reason: $_inf1_fail_reason"
      GATE_INF1_RESULT=held
      STEP_INF1_STATUS=failed
      state_set ".infographic1FailureReason = \"$_inf1_fail_reason\"" || true
      state_set ".closeoutLegStatus.org_chart = \"failed:playwright-missing\"" || true
      # Write closeoutBlockers entry
      _TS_INF=$(now_iso)
      state_set "
        .closeoutBlockers = (
          (.closeoutBlockers // [])
          | map(select(.class != \"org-chart-not-rendered\"))
          | . + [{\"class\":\"org-chart-not-rendered\",\"reason\":\"$_inf1_fail_reason\",\"since\":\"$_TS_INF\",\"escalatedAt\":\"$_TS_INF\",\"cleared\":false}]
        )
      " || true
      # Operator escalation. CO-MINGLING GUARD (v12.4.0): OPT-IN, no hardcoded chat.
      # Resolved once, near the top of this file, via the shared resolver.
      _OP_CHAT="${OPERATOR_CHAT_ID:-}"
      if [[ -n "$_OP_CHAT" ]] && command -v openclaw >/dev/null 2>&1 && [[ "${ZHC_SKIP_TG_PREFLIGHT:-0}" != "1" ]]; then
        openclaw message send --channel telegram -t "$_OP_CHAT" \
          -m "🚨 ZHC HOLD [org-chart-not-rendered] $(state_get '.companyName'): org-chart Playwright returned rc=3 (no artifact). Install Chromium or use ZHC_ORGCHART_FALLBACK=1. State: $STATE_FILE" \
          >>"$LOG_FILE" 2>&1 || true
      fi
    else
      log "ERROR" "step=2 org-chart connector-tree ASSERTION FAILED (rc=$ct_rc) -- card-grid anti-pattern detected. Clearing gate score so generate_rate_gate regenerates."
      # Clear the gate score to force a regeneration attempt
      state_set "del(.qualityRatings.org_chart)" || true
      GATE_INF1_RESULT=held
      STEP_INF1_STATUS=failed
      # Attempt one more regeneration cycle
      log "INFO" "step=2 re-running generate_rate_gate after connector-tree failure"
      generate_rate_gate org_chart INF1 "$SKILL_DIR/scripts/generate-infographics.sh" structure
      if [[ "$GATE_INF1_RESULT" == "pass" ]]; then
        ct_rc2=0
        bash "$ORG_CHART_QC_SCRIPT" >>"$LOG_FILE" 2>&1 || ct_rc2=$?
        if [[ "$ct_rc2" -eq 0 ]]; then
          log "INFO" "step=2 org-chart connector-tree ASSERTED on second attempt (pass)"
        else
          log "ERROR" "step=2 org-chart connector-tree still FAILS after second attempt -- HOLDING artifact for human review"
          GATE_INF1_RESULT=held
          state_set ".qualityHeld = ((.qualityHeld // []) + [\"org_chart_connector_tree\"] | unique)" || true
        fi
      fi
    fi
  else
    log "WARN" "step=2 qc-assert-org-chart-connector-tree.sh not found at $ORG_CHART_QC_SCRIPT -- connector-tree check skipped (install may be stale)"
  fi
fi

# PRD-2.8: write closeoutDeliverables.infographic1Url when this step passes
if [[ "$GATE_INF1_RESULT" == "pass" ]]; then
  inf1_url=$(state_get '.infographic1Url')
  state_set ".closeoutDeliverables.infographic1Url = \"$inf1_url\"" || true
fi

# ======================================================================
# STAGE ONE -- always, as soon as the build is done (FIN-A).
# "Your company is built", the org chart (drawn locally above, free), and the
# Command Center link. Needs only a finished build and a working Telegram send.
# The sender is slot-idempotent, so slots 3/4/5 (the stage-two items) simply go
# out on a later call as each one lands. --redeliver re-runs this same send.
# ======================================================================
STAGE1_DELIVERED=0
if owner_sends_held; then
  log "WARN" "OWNER SENDS HELD: ${OWNER_SENDS_HOLD_REASON} -- stage one NOT sent; closeout stops before delivery. Release: python3 <skills>/shared-utils/owner_sends_hold.py release $STATE_FILE"
  state_set ".closeoutOwnerSendsHeld = $(jq -Rn --arg r "$OWNER_SENDS_HOLD_REASON" '$r')" || true
  exit 0
fi
export ZHC_VIDEO_STATUS=skipped
export ZHC_GATE_ORG_CHART="$GATE_INF1_RESULT"
export ZHC_GATE_FLOW_DIAGRAM=held
export ZHC_GATE_CLOSEOUT_DOCS=held
export ZHC_QUALITY_HELD="$(_zhc_held_all)"
log "INFO" "STAGE ONE: delivering the announcement, the org chart and the Command Center link"
if _zhc_stage_send "stage-one"; then
  STAGE1_DELIVERED=1
  log "INFO" "STAGE ONE: all stage-one slots delivered"
else
  log "WARN" "STAGE ONE: at least one slot is not delivered yet -- stage two retries it and the operator summary names it"
fi
state_set ".closeoutStage1SentAt = \"$(now_iso)\"" || true

# ----------------------------------------------------------------------
# STAGE TWO -- best effort, each item alone (FIN-A).
# Picture two, the video, the Notion booklet; one follow-up message as each
# lands. A missing kie.ai key skips only the kie.ai items; a missing Notion
# token skips only Notion. Nothing here can take stage one back.
# ----------------------------------------------------------------------
_zhc_kie_ok=1
[[ -z "${KIE_API_KEY:-}" ]] && _zhc_kie_ok=0
_zhc_notion_ok=1
[[ -z "${NOTION_API_TOKEN:-}" ]] && _zhc_notion_ok=0
# Deliver whatever the last step produced, without regenerating anything.
_zhc_stage2_send() {
  _zhc_stage_send "$1" || log "WARN" "stage two[$1]: slot not delivered yet; it is retried on the next fire and named in the operator summary"
}

# ----------------------------------------------------------------------
# STEP 2.0 -- Visual Intelligence Set (PRD step 3, v12.6.0) -- kie.ai only.
# Generates image #1 (the org chart, already drawn locally above), picture two and
# the extra set. Restores infographic1Url afterwards so the free local org chart
# is never replaced by a paid image.
# ----------------------------------------------------------------------
VISUAL_INTEL_SCRIPT="$SKILL_DIR/scripts/generate-visual-intelligence.sh"
existing_vi_count=$(state_get '.visualIntelligenceUrls | length' 2>/dev/null || echo "0")
[[ -z "$existing_vi_count" || "$existing_vi_count" == "null" ]] && existing_vi_count=0
_vi_keep_inf1=$(state_get '.infographic1Url')
if [[ "$_zhc_kie_ok" -eq 0 ]]; then
  log "WARN" "step=2.0 visual-intelligence: KIE_API_KEY not set -- skipping kie.ai image set (reported in the operator summary)"
  STEP_VISUAL_STATUS=skipped
elif [[ "$existing_vi_count" -ge 3 ]]; then
  log "INFO" "step=2.0 visual-intelligence: already has $existing_vi_count images -- skipping"
  STEP_VISUAL_STATUS=ok
elif [[ -x "$VISUAL_INTEL_SCRIPT" || -f "$VISUAL_INTEL_SCRIPT" ]]; then
  log "INFO" "step=2.0 visual-intelligence: generating image set"
  if bash "$VISUAL_INTEL_SCRIPT" 2>>"$LOG_FILE"; then
    STEP_VISUAL_STATUS=ok
    log "INFO" "step=2.0 visual-intelligence: complete"
  else
    STEP_VISUAL_STATUS=failed
    log "WARN" "step=2.0 visual-intelligence: failed (non-critical -- individual infographic steps will run as fallback)"
  fi
  # The set writes infographic1Url for backward compat; keep the local one.
  if [[ -n "$_vi_keep_inf1" && "$_vi_keep_inf1" != "null" ]]; then
    workforce_state_set "$STATE_FILE" --arg u "$_vi_keep_inf1" '.infographic1Url = $u' || true
  fi
else
  log "WARN" "step=2.0 visual-intelligence: generate-visual-intelligence.sh not found -- falling back to individual infographic steps"
  STEP_VISUAL_STATUS=skipped
fi

# Write set-level deliverable to state
if [[ "$STEP_VISUAL_STATUS" == "ok" ]]; then
  vi_urls=$(state_get '.visualIntelligenceUrls')
  state_set ".closeoutDeliverables.visualIntelligenceUrls = $vi_urls" 2>/dev/null || true
fi

# ----------------------------------------------------------------------
# STEP 3 -- Infographic #2 (How Work Flows) -- STAGE TWO, kie.ai only.
# ----------------------------------------------------------------------
if [[ "$_zhc_kie_ok" -eq 0 ]]; then
  log "WARN" "step=3 infographic-2: KIE_API_KEY not set -- skipping picture two only (FIN-2)"
  STEP_INF2_STATUS=skipped
elif [[ -n "$(state_get '.infographic2Url')" && "$(state_get '.infographic2Url')" != "null" && "$(gate_get_score flow_diagram)" != "" ]] && rate_meets_gate "$(gate_get_score flow_diagram)" && [[ "$(gate_get_qc flow_diagram)" == "pass" ]]; then
  log "INFO" "step=3 infographic-2: already done + gate-passed -- skipping"
  STEP_INF2_STATUS=ok
  GATE_INF2_RESULT=pass
else
  # RATE + QC + 8.5 GATE: generate the flow diagram, then the agent must
  # self-rate it 1-10 against the Flow Diagram rubric in QUALITY-GATE.md
  # (industry-specific imagery, no gift box, branded) and QC it. Loops until
  # >= ZHC_QUALITY_MIN or HOLDS for human review. Below 8.5 is never delivered.
  generate_rate_gate flow_diagram INF2 "$SKILL_DIR/scripts/generate-infographics.sh" workflow
fi

# PRD-2.8: write closeoutDeliverables.infographic2Url when step passes
if [[ "$GATE_INF2_RESULT" == "pass" ]]; then
  inf2_url=$(state_get '.infographic2Url')
  state_set ".closeoutDeliverables.infographic2Url = \"$inf2_url\"" || true
fi
export ZHC_GATE_FLOW_DIAGRAM="$GATE_INF2_RESULT"

# ----------------------------------------------------------------------
# STEP 4 -- Celebration Video -- STAGE TWO, kie.ai only.
# ----------------------------------------------------------------------
if [[ "$_zhc_kie_ok" -eq 0 ]]; then
  log "WARN" "step=4 celebration-video: KIE_API_KEY not set -- skipping the video only (FIN-2)"
  STEP_VIDEO_STATUS=skipped
elif [[ -n "$(state_get '.celebrationVideoUrl')" && "$(state_get '.celebrationVideoUrl')" != "null" && "$(gate_get_score celebration_video)" != "" ]] && rate_meets_gate "$(gate_get_score celebration_video)" && [[ "$(gate_get_qc celebration_video)" == "pass" ]]; then
  log "INFO" "step=4 celebration-video: already done + gate-passed -- skipping"
  STEP_VIDEO_STATUS=ok
  GATE_VIDEO_RESULT=pass
else
  # FIX-S36-03: the celebration video previously ran through run_step with NO
  # rate gate — a garbled or dead-link video shipped "8.5-certified" with zero
  # verification. Route it through the SAME generate_rate_gate as the
  # infographics + Notion doc so it is deterministically rated (local container +
  # size, or remote HEAD reachability) and HELD (never delivered) when it fails
  # the 8.5 floor. The gate's held-list guard also prevents re-spending on the
  # paid Veo backend on every resume-cron re-entry.
  generate_rate_gate celebration_video VIDEO "$SKILL_DIR/scripts/generate-celebration-video.sh"
  # A gate HOLD means the generator succeeded but the artifact failed the floor;
  # surface that as a non-ok video status so slot 4 substitutes the text-only
  # "video deferred" message and the deliverable link below is NOT written.
  if [[ "${GATE_VIDEO_RESULT:-}" != "pass" && "$STEP_VIDEO_STATUS" == "ok" ]]; then
    STEP_VIDEO_STATUS=held
    log "WARN" "step=4 celebration-video: gate did not pass (result=${GATE_VIDEO_RESULT:-held}) -- delivering text-only; video HELD for review"
  fi
fi

# PRD-2.8: write closeoutDeliverables.celebrationVideoUrl ONLY when the video
# cleared the 8.5 gate (never register a held/dead video as a deliverable link).
if [[ "$GATE_VIDEO_RESULT" == "pass" ]]; then
  video_url=$(state_get '.ghlVideoPublicUrl // .celebrationVideoUrl')
  state_set ".closeoutDeliverables.celebrationVideoUrl = \"$video_url\"" || true
fi

# WF-080 (decision D-8): a video that failed every allowed attempt is WAIVED, not
# a permanent block. Record the leg so `--closeout` stops requiring it, and drop
# the quality hold so the step matrix can reach done. The operator summary
# reports the waived leg.
# The gate stops its loop on a generator hard-failure (it will not re-spend on a
# paid backend), so a vendor that keeps failing arrives here with ATTEMPTS=1 and
# a non-zero generator rc -- that rc IS the exhausted vendor attempt budget.
# ponytail: any hard generator failure waives the video for this closeout; the
# celebration video is regenerated only by a fresh closeout (clear the leg).
if [[ "${GATE_VIDEO_RESULT:-}" != "pass" && "$STEP_VIDEO_STATUS" != "ok" \
      && ( "${GATE_VIDEO_RC:-0}" != "0" || "${GATE_VIDEO_ATTEMPTS:-0}" -ge "$ZHC_QUALITY_MAX_ATTEMPTS" ) ]]; then
  log "WARN" "step=4 celebration-video: failed ${GATE_VIDEO_ATTEMPTS} attempts -- WAIVING the leg (closeout completes without the video; operator summary reports it)"
  state_set ".closeoutWaivedLegs = (((.closeoutWaivedLegs // []) + [\"celebration-video\"]) | unique) | .qualityHeld = ((.qualityHeld // []) - [\"celebration_video\"])" || true
fi
export ZHC_VIDEO_STATUS="$STEP_VIDEO_STATUS"
export ZHC_GATE_CLOSEOUT_DOCS=held

# ----------------------------------------------------------------------
# STEP 5.5 -- GHL media-library upload (conditional) -- v10.x
#
# Runs BEFORE the Notion step so the durable, public media URLs
# (.ghlInfographic1PublicUrl / .ghlInfographic2PublicUrl) are already in state
# when the permanent Notion document is built -- the document embeds those, never
# a generator's temporary link. Also runs before the Telegram step so the
# shareable media-library link (.ghlMediaLibraryUrl) is in state when the
# celebration messages are composed.
# Uploads the gate-passed closeout media (real local files only) to the client's
# Convert and Flow / GHL media library. Skips gracefully when GHL is absent or
# the LOCATION PIT does not verify. Never blocks closeout.
# ----------------------------------------------------------------------
if [[ -x "$SKILL_DIR/scripts/upload-ghl-media.sh" ]]; then
  bash "$SKILL_DIR/scripts/upload-ghl-media.sh" || log "WARN" "ghl-media upload step returned non-zero (non-fatal)"
fi

# FIN-A: the stage-two follow-up messages go out only now, AFTER the media-library
# upload, so each carries its durable "open it directly" link (the upload is a
# one-shot: a send before it loses the link for good). The sender reads the link
# from state on every call. Picture two and the video are each their own message.
_zhc_stage2_send "picture-two"
_zhc_stage2_send "video"

# ----------------------------------------------------------------------
# STEP 5 -- Notion Page Tree
# ----------------------------------------------------------------------
# NOTION PARENT-PAGE PROVISIONING (runs every closeout, idempotent): ensure a
# shared parent page is pinned BEFORE building, so an internal integration never
# hits "root-page-create-failed". No-op when already pinned; emits the one-time
# share instruction when nothing is shared. Self-heals boxes that onboarded
# before this fix shipped. Never blocks closeout.
_ENSURE_PARENT="$SKILL_DIR/scripts/ensure-notion-parent-page.sh"
if [[ "$_zhc_notion_ok" -eq 1 && -f "$_ENSURE_PARENT" ]]; then
  ZHC_STATE_FILE="$STATE_FILE" bash "$_ENSURE_PARENT" >>"$LOG_FILE" 2>&1 \
    || log "WARN" "step=5 notion: ensure-notion-parent-page.sh returned non-zero (non-fatal -- in-script resolution + fail-clear staging still apply)"
fi
if [[ "$_zhc_notion_ok" -eq 0 ]]; then
  # FIN-3: reported the same way the missing-parent-page waiver is below.
  log "WARN" "step=5 notion: NOTION_API_TOKEN not set -- skipping Notion only; everything else runs"
  STEP_NOTION_STATUS=skipped
  state_set ".closeoutLegStatus.notion = \"skipped:no-token\"" || true
elif [[ -n "$(state_get '.notionRootPageUrl')" && "$(state_get '.notionRootPageUrl')" != "null" && "$(gate_get_score closeout_docs)" != "" ]] && rate_meets_gate "$(gate_get_score closeout_docs)" && [[ "$(gate_get_qc closeout_docs)" == "pass" ]]; then
  log "INFO" "step=5 notion: already done + gate-passed -- skipping"
  STEP_NOTION_STATUS=ok
  GATE_NOTION_RESULT=pass
else
  # RATE + QC + 8.5 GATE: build the Notion closeout doc, then the agent must
  # self-rate it 1-10 against the Docs rubric in QUALITY-GATE.md (all 9 doctrine
  # sections, real client-specific content, no placeholders, DMAIC applied to
  # this client, AND every canonical + custom department represented -- cross-
  # checked against departments.json / build-state canonicalReconciliation) and
  # QC it. Loops until >= ZHC_QUALITY_MIN or HOLDS for human review. Below 8.5
  # is never delivered.
  generate_rate_gate closeout_docs NOTION "$SKILL_DIR/scripts/create-notion-closeout.sh"
fi

# PRD-2.8: write closeoutDeliverables.notionTreeUrl when notion step passes
if [[ "$GATE_NOTION_RESULT" == "pass" ]]; then
  notion_url=$(state_get '.notionRootPageUrl')
  state_set ".closeoutDeliverables.notionTreeUrl = \"$notion_url\"" || true
fi

# WF-090 (decision D-8): exit 2 is the ownership hold -- no client-owned page is
# shared with the integration, so the tree cannot be published (the booklet stays
# staged locally). Waive the leg instead of blocking the closeout forever, and
# drop the quality hold.
if [[ "${GATE_NOTION_RESULT:-}" != "pass" && "${GATE_NOTION_RC:-0}" -eq 2 ]]; then
  log "WARN" "step=5 notion: exited 2 (no verified client-owned parent page) -- WAIVING the leg (booklet stays staged; closeout completes without the Notion tree)"
  state_set ".closeoutWaivedLegs = (((.closeoutWaivedLegs // []) + [\"notion\"]) | unique) | .qualityHeld = ((.qualityHeld // []) - [\"closeout_docs\"])" || true
fi
# FIN-A: one follow-up message as this item lands.
export ZHC_GATE_CLOSEOUT_DOCS="$GATE_NOTION_RESULT"
_zhc_stage2_send "notion"

# ----------------------------------------------------------------------
# STEP 6 -- Telegram Delivery (stage two already covers slots 3/4/5; this pass
# retries any stage-one slot that has not landed yet and writes the deliverables).
# ----------------------------------------------------------------------
export ZHC_VIDEO_STATUS="$STEP_VIDEO_STATUS"
# v10.x: expose the GHL media-library shareable link to the Telegram step so it
# can include it in the closeout message sequence.
export ZHC_GHL_MEDIA_URL="$(state_get '.ghlMediaLibraryUrl')"
# 8.5 GATE enforcement on delivery: any artifact that did not clear the gate is
# HELD and must NOT be delivered to the client. Export the per-artifact gate
# results + the held list so the Telegram step skips held artifacts (it sends a
# "being finalized" placeholder for a held item instead of shipping subpar work).
export ZHC_GATE_ORG_CHART="$GATE_INF1_RESULT"
export ZHC_GATE_FLOW_DIAGRAM="$GATE_INF2_RESULT"
export ZHC_GATE_CLOSEOUT_DOCS="$GATE_NOTION_RESULT"
export ZHC_QUALITY_HELD="$(_zhc_held_all)"
if [[ -n "$ZHC_QUALITY_HELD" ]]; then
  log "WARN" "delivery: artifacts HELD by quality gate (not delivered): $ZHC_QUALITY_HELD"
fi
# OWNER-SENDS HOLD: nothing past this point may message the owner while held.
# The hold is durable (only owner_sends_hold.py release clears it), so the
# closeout stops here, records why, and exits 0; the resume paths re-check it.
if owner_sends_held; then
  log "WARN" "OWNER SENDS HELD: ${OWNER_SENDS_HOLD_REASON} -- celebration NOT sent; closeout stops before TELEGRAM. Release: python3 <skills>/shared-utils/owner_sends_hold.py release $STATE_FILE"
  state_set ".closeoutOwnerSendsHeld = $(jq -Rn --arg r "$OWNER_SENDS_HOLD_REASON" '$r')" || true
  exit 0
fi
_zhc_saved_pre_send=$(state_get '.closeoutStatus')
if _zhc_stage_send "final-pass"; then
  STEP_TELEGRAM_STATUS=ok
else
  STEP_TELEGRAM_STATUS=failed
fi
# STAGE_ONE_DELIVERED stays the honest stage-one record; the final-pass above
# retries any slot still missing and the operator summary names every one.
[[ "$STAGE1_DELIVERED" -eq 0 ]] && _zhc_slot_delivered 1 && STAGE1_DELIVERED=1

# PRD-2.8: write closeoutDeliverables.telegramSequenceSent and ccUrlDelivered
# after the Telegram step. These are written here (not in send-telegram-celebration.sh)
# so the single-source-of-truth state writes stay in run-closeout.sh.
if [[ "$STEP_TELEGRAM_STATUS" == "ok" ]]; then
  cc_url_state=$(state_get '.commandCenterUrl')
  cc_delivered="false"
  [[ -n "$cc_url_state" && "$cc_url_state" != "null" ]] && cc_delivered="true"
  state_set \
    ".closeoutDeliverables.telegramSequenceSent = true | .closeoutDeliverables.ccUrlDelivered = $cc_delivered" || true
fi

# PRD-FINAL-PACKAGE (v12.6.0) STANDING RULE:
# When a client's Command Center link exists, write that CC link into the
# client's AGENTS.md + TOOLS.md so every agent knows the CC URL.
_cc_url_for_write=$(state_get '.commandCenterUrl')
if [[ -n "$_cc_url_for_write" && "$_cc_url_for_write" != "null" && "$_cc_url_for_write" =~ ^https?:// ]]; then
  _agent_dir="${OC_ROOT}/agents/main"
  if [[ -d "$_agent_dir" ]]; then
    for _core_file in "$_agent_dir/AGENTS.md" "$_agent_dir/TOOLS.md"; do
      if [[ -f "$_core_file" ]]; then
        # Only write if CC URL is not already present in the file
        if ! grep -qF "$_cc_url_for_write" "$_core_file" 2>/dev/null; then
          _cc_block="
## Command Center
URL: $_cc_url_for_write
This is the client's live Command Center dashboard. Use this URL when the owner asks
for their dashboard link, when confirming closeout delivery, or when directing them
to check task status. Written by run-closeout.sh at closeout time.
"
          printf '%s\n' "$_cc_block" >> "$_core_file"
          log "INFO" "wrote commandCenterUrl to $_core_file (standing rule: CC link in AGENTS.md + TOOLS.md)"
        else
          log "INFO" "commandCenterUrl already in $_core_file -- skipping write"
        fi
      fi
    done
  else
    log "WARN" "agent dir $_agent_dir not found -- cannot write CC URL to AGENTS.md / TOOLS.md"
  fi
fi

# ----------------------------------------------------------------------
# STEP 6.5 -- n8n wire-up (PRD-2.8, optional, non-blocking)
# Notifies the client's n8n webhook that the ZHC build + closeout is complete.
# Runs AFTER Telegram delivery (the owner has their celebration already; n8n is
# operator plumbing). Failure marks .n8nStatus = "failed" (soft) and moves on.
# ----------------------------------------------------------------------
STEP_N8N_STATUS=skipped
N8N_WIRE_SCRIPT="$SKILL_DIR/scripts/wire-n8n-closeout.sh"
if [[ -f "$N8N_WIRE_SCRIPT" ]]; then
  run_step N8N "$N8N_WIRE_SCRIPT"
  STEP_N8N_STATUS="${STEP_N8N_STATUS:-skipped}"
fi

# ----------------------------------------------------------------------
# Finalize -- evaluate step matrix
# ----------------------------------------------------------------------
# FIN-A (v12.7.0): NOTHING BLOCKS ANYTHING ELSE. Only the delivery itself is
# critical -- if not one celebration message landed, there is nothing to report
# as a closeout. Every other leg (org chart, picture two, the video, Notion, the
# Command Center install, wiring/routing/provider warnings) is a soft item: it
# is named, the closeout ends "partial", and stage one stays delivered.
critical_failed=()
soft_failed=()
# WF-080/WF-090 (decision D-8): a leg recorded in closeoutWaivedLegs was
# deliberately NOT delivered. It is not a soft failure -- otherwise the matrix
# would write "partial" and exit before `--closeout` and the operator summary,
# and the closeout would stay partial forever, which is the very block the
# waiver exists to remove.
_waived_csv=",$(state_get '.closeoutWaivedLegs // [] | join(",")'),"
_is_waived_leg() { case "$_waived_csv" in *",$1,"*) return 0 ;; *) return 1 ;; esac; }
# Telegram: only critical when NO stage-one slot landed. A missing stage-two slot
# is retried on the next fire and named; it never un-delivers stage one.
if [[ "$STEP_TELEGRAM_STATUS" == "failed" ]] && ! _zhc_slot_delivered 1; then
  critical_failed+=("telegram")
fi
[[ "$STEP_INF1_STATUS"     == "failed" ]] && soft_failed+=("infographic-1")
[[ "$STEP_INF2_STATUS"     == "failed" ]] && soft_failed+=("infographic-2")
[[ "$STEP_VIDEO_STATUS"    == "failed" ]] && ! _is_waived_leg celebration-video && soft_failed+=("celebration-video")
[[ "$STEP_NOTION_STATUS"   == "failed" ]] && ! _is_waived_leg notion && soft_failed+=("notion")
[[ "${STEP_N8N_STATUS:-skipped}" == "failed" ]] && soft_failed+=("n8n")
# Visual intelligence set failure is soft -- the individual infographics serve as fallback
[[ "$STEP_VISUAL_STATUS"   == "failed" ]] && soft_failed+=("visual-intelligence-set")

# FIN-A: a leg this run deliberately did not PRODUCE (missing kie.ai key, missing
# Notion token, unfinished Command Center) is named here so the final status says
# "partial" and the operator summary lists it. WARNING legs (routing defect,
# provider probe) are NOT soft failures: they are
# reported in the operator summary and the closeout still reaches done. Nothing
# here can turn a delivered stage one back.
_skipped_json="$(state_get '.closeoutSkippedLegs // [] | map(.leg) | map(select(. != "routing" and . != "provider-probe"))')"
if [[ -n "$_skipped_json" && "$_skipped_json" != "null" && "$_skipped_json" != "[]" ]]; then
  while IFS= read -r _leg; do
    [[ -n "$_leg" ]] && soft_failed+=("$_leg")
  done < <(printf '%s' "$_skipped_json" | jq -r '.[]' 2>/dev/null)
fi

if (( ${#critical_failed[@]} > 0 )); then
  reason="critical-failed: $(IFS=,; echo "${critical_failed[*]}")"
  [[ ${#soft_failed[@]} -gt 0 ]] && reason="$reason; soft-failed: $(IFS=,; echo "${soft_failed[*]}")"
  # BUG A FIX: record the failed critical legs as named pending slots AND a
  # sticky closeoutCriticalFailed marker so the resume cron's ghost-closeout
  # guard can SEE this critical failure and refuse to self-stamp done over it.
  crit_json=$(printf '%s\n' "${critical_failed[@]}" | jq -R . | jq -s .)
  state_set ".closeoutStatus = \"failed\" | .closeoutFailureReason = \"$reason\" | .closeoutPendingSlots = $crit_json | .closeoutCriticalFailed = $crit_json | .closeoutCompletedAt = \"$(now_iso)\""
  log "ERROR" "closeout finalize: $reason"
  exit 1
elif (( ${#soft_failed[@]} > 0 )); then
  partial=$(printf '%s\n' "${soft_failed[@]}" | jq -R . | jq -s .)
  state_set ".closeoutStatus = \"partial\" | .closeoutPartialArtifacts = $partial | .closeoutPendingSlots = $partial | .closeoutCompletedAt = \"$(now_iso)\""
  log "WARN" "closeout finalize: partial -- soft-failed: ${soft_failed[*]}"
  # The operator summary names every skipped, held and waived item, so a partial
  # closeout must send it too (once; the script is idempotent via operatorSummarySentAt).
  [[ -n "${ZHC_OPERATOR_CHAT_ID:-}" ]] && export ZHC_OPERATOR_CHAT_ID
  if [[ -x "$SKILL_DIR/scripts/send-operator-summary.sh" ]]; then
    bash "$SKILL_DIR/scripts/send-operator-summary.sh" || log "WARN" "operator-summary step returned non-zero (non-fatal)"
  fi
  exit 0
else
  # ------------------------------------------------------------------
  # Phantom-closeout guard (v10.14.5).
  # A step can return ok while never having written its real artifact
  # (e.g. an upload helper that exits 0 on a soft error, or a telegram
  # send that logged but recorded zero delivered messages). Before we
  # are allowed to claim "done", assert the two load-bearing artifacts
  # actually exist in state:
  #   * infographic1Url is present and non-null
  #   * at least one telegram message was actually delivered
  #     (.messagesDelivered is a non-empty array)
  # If either is missing, record "partial" with a closeoutPartialReason
  # instead of falsely claiming a complete closeout.
  # ------------------------------------------------------------------
  guard_reasons=()

  inf1_url=$(state_get '.infographic1Url')
  if [[ -z "$inf1_url" || "$inf1_url" == "null" ]]; then
    guard_reasons+=("infographic1Url-missing")
  fi

  # Count ONLY messages that carry a real (non-empty) messageId -- a bare slot
  # record with status:"send-failed" must not satisfy the guard.
  delivered_count=$(state_get '(.messagesDelivered // []) | map(select((.messageId // "") | tostring | length > 0)) | length')
  if [[ -z "$delivered_count" || "$delivered_count" == "null" || "$delivered_count" == "0" ]]; then
    guard_reasons+=("telegram-no-messages-delivered")
  fi

  # SK1-18: an artifact HELD by the 8.5 quality gate must BLOCK "done". The step
  # matrix above only sees STEP_*_STATUS=="failed", but an artifact that
  # generated fine and then failed the gate keeps STEP_*_STATUS=ok while
  # GATE_*_RESULT=held and .qualityHeld lists it — so a sub-8.5 org chart / flow
  # diagram / notion doc / video could otherwise reach a "done" stamp. Force
  # partial while anything is held; the resume cron regenerates + re-rates, and
  # "done" becomes reachable only once .qualityHeld is empty (all passed).
  held_artifacts=$(state_get '.qualityHeld | join(",")')
  if [[ -n "$held_artifacts" ]]; then
    guard_reasons+=("artifacts-held-by-quality-gate:${held_artifacts}")
  fi

  if (( ${#guard_reasons[@]} > 0 )); then
    greason="phantom-closeout-guard: $(IFS=,; echo "${guard_reasons[*]}")"
    state_set ".closeoutStatus = \"partial\" | .closeoutPartialReason = \"$greason\" | .closeoutCompletedAt = \"$(now_iso)\""
    log "WARN" "closeout finalize: guard blocked done -- $greason"
    # FIN-B: the operator still gets the one summary (it is idempotent and names
    # every held/skipped item), otherwise a held artifact is invisible forever.
    [[ -n "${ZHC_OPERATOR_CHAT_ID:-}" ]] && export ZHC_OPERATOR_CHAT_ID
    if [[ -x "$SKILL_DIR/scripts/send-operator-summary.sh" ]]; then
      bash "$SKILL_DIR/scripts/send-operator-summary.sh" || log "WARN" "operator-summary step returned non-zero (non-fatal)"
    fi
    exit 0
  fi

  # ------------------------------------------------------------------
  # TELEGRAM DELIVERY CONFIRMATION GATE (anti-faking, the load-bearing layer).
  #
  # The phantom guard above only proves we *recorded* messageIds. It does NOT
  # prove the gateway actually delivered them -- `openclaw message send` can
  # exit 0 (and even hand back a messageId) while the message never reaches
  # Telegram (silent offset-corruption; fresh-VPS "scope upgrade pending
  # approval"). So before we may write closeoutStatus=done, cross-check every
  # required captured messageId against the gateway sent-registry via
  # verify-telegram-delivery.sh. If ANY required id is missing-and-recent (or a
  # required slot never produced an id), this FAILS the closeout with a
  # telegram-unconfirmed reason and the recurring resume cron retries -- we
  # never claim done on an unconfirmed delivery.
  # ------------------------------------------------------------------
  VERIFY_TG="$SKILL_DIR/scripts/verify-telegram-delivery.sh"
  if [[ -x "$VERIFY_TG" || -f "$VERIFY_TG" ]]; then
    if bash "$VERIFY_TG" >>"$LOG_FILE" 2>&1; then
      log "INFO" "closeout finalize: telegram delivery CONFIRMED against sent-registry"
    else
      tg_rc=$?
      # Pull the first unconfirmed slot for a precise reason string.
      bad_slot=$(state_get '.telegramDeliveryVerification.results | map(select(.required == true and (.verdict | startswith("fail")))) | (.[0].n // "?")')
      reason="telegram-unconfirmed: msg ${bad_slot} (verify rc=$tg_rc; messageId not present in gateway sent-registry)"
      state_set ".closeoutStatus = \"failed\" | .closeoutFailureReason = \"$reason\" | .closeoutCompletedAt = \"$(now_iso)\""
      log "ERROR" "closeout finalize: $reason -- resume cron will retry (never-stop)"
      exit 1
    fi
  else
    log "WARN" "closeout finalize: verify-telegram-delivery.sh not found at $VERIFY_TG -- cannot confirm delivery against registry; refusing to claim done"
    state_set ".closeoutStatus = \"failed\" | .closeoutFailureReason = \"telegram-unconfirmed: verifier missing\" | .closeoutCompletedAt = \"$(now_iso)\""
    exit 1
  fi

  # NOTE (v10.x): the GHL media-library upload now runs at STEP 5.5 (BEFORE the
  # Telegram step) so the shareable .ghlMediaLibraryUrl is in state in time to be
  # included in the client's celebration messages. It is no longer invoked here.

  # PRD-2.8: write any remaining closeoutDeliverables leg flags before done.
  # telegramSequenceSent and ccUrlDelivered were written in Step 6 above.
  # Ensure all fields are set. n8nWired is already set by wire-n8n-closeout.sh.
  final_n8n=$(state_get '.closeoutDeliverables.n8nWired // empty')
  if [[ -z "$final_n8n" || "$final_n8n" == "null" ]]; then
    # n8n was skipped (no N8N_WEBHOOK_URL) but field must be explicit
    state_set '.closeoutDeliverables.n8nWired = "skipped"' || true
  fi

  if ! "$WORKFORCE_PYTHON" "$COMPLETION_SCRIPT" "$STATE_FILE" --closeout >>"$LOG_FILE" 2>&1; then
    state_set '.closeoutStatus = "partial" | .closeoutPartialReason = "Required current verification remains pending"'
    # Still a partial closeout: the operator summary (once; idempotent) names every
    # warning, skipped and held item, so it is sent here too.
    [[ -n "${ZHC_OPERATOR_CHAT_ID:-}" ]] && export ZHC_OPERATOR_CHAT_ID
    if [[ -x "$SKILL_DIR/scripts/send-operator-summary.sh" ]]; then
      bash "$SKILL_DIR/scripts/send-operator-summary.sh" || log "WARN" "operator-summary step returned non-zero (non-fatal)"
    fi
    exit 0
  fi

  # ------------------------------------------------------------------
  # Operator success summary -- v10.x.
  # Sends the operator a single Telegram message (via the OpenClaw gateway) with
  # LINKS to every delivered artifact. CO-MINGLING GUARD (v12.4.0): OPT-IN only.
  # send-operator-summary.sh resolves env.vars.OPERATOR_ESCALATION_CHAT_ID (or
  # back-compat names) and SKIPS the send entirely if none is configured — a
  # client box that has not opted in never proactively messages an operator.
  #
  # WF-080/WF-090 (decision D-8): this now runs AFTER `--closeout` verified the
  # closeout, so the operator is never told "finished" for a closeout the state
  # does not agree is done -- and any waived leg is already recorded in state.
  # ------------------------------------------------------------------
  # Pass through an operator chat ONLY if one is already set in the environment
  # (do NOT bake in a personal chat id).
  [[ -n "${ZHC_OPERATOR_CHAT_ID:-}" ]] && export ZHC_OPERATOR_CHAT_ID
  if [[ -x "$SKILL_DIR/scripts/send-operator-summary.sh" ]]; then
    bash "$SKILL_DIR/scripts/send-operator-summary.sh" || log "WARN" "operator-summary step returned non-zero (non-fatal)"
  fi

  "$WORKFORCE_PYTHON" "$SKILL_DIR/scripts/cleanup-closeout.py" "$STATE_FILE" >>"$LOG_FILE" 2>&1 || log "WARN" "Verified closeout cleanup pending; recovery identity retained"

  # BUG A FIX: this is the VERIFIED done path (phantom guard + telegram-delivery
  # confirmation both passed above). Clear any sticky critical-failure marker /
  # pending slots from a prior failed attempt so the cron guard does not block a
  # genuinely-recovered closeout.
  # FIX-S36-06: move the closeout card to `review` BEFORE writing done — the
  # independent Command Center auto-scorer (never this script) promotes it to the
  # done column. Fail-soft.
  cc_card review
  log "INFO" "closeout complete -- closeoutStatus=done (PRD-2.8: all 7 closeoutDeliverables legs written + critical legs verified, resume cron removed)"
  zhc_welcome_step
  exit 0
fi
