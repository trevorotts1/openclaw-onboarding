#!/usr/bin/env bash
# closeout-status.sh -- READ-ONLY. For the box it runs on, print where the
# closeout stopped: the status, WHICH CHECK blocked it, which deliverables
# exist, and when each one was sent to the owner.
#
# Answers the UNDETERMINED in the Dec 6 diagnosis section 6.5 ("see where each
# client stopped") WITHOUT running the closeout and WITHOUT writing anything.
#
# USAGE:
#   closeout-status.sh                 # this box
#   ZHC_STATE_FILE=/path closeout-status.sh   # an explicit state file
#
# OUTPUT (one stable line per fact; STATUS is the line to grep):
#   STATUS: blocked-floor-incomplete | check=verify-zhc-standard:department-floor | reason=...
#   DELIVERABLE  infographic-1  present  sent=2026-12-06T04:18:00Z
#   MESSAGE      slot 2  delivered  ts=2026-12-06T04:18:00Z  messageId=123
#
# EXIT: 0 printed; 2 no state file (and the paths that were checked).
#
# READ-ONLY CONTRACT: this script never writes the state file, never calls
# workforce_state_set, never sends. It only reads JSON with jq.

set -uo pipefail

# ---- durable jq resolution (same rule as run-closeout.sh) ----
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
command -v jq >/dev/null 2>&1 || { echo "[closeout-status] jq not found" >&2; exit 2; }

case "${1:-}" in
  --help|-h) sed -n '2,/^$/p' "$0" | head -40; exit 0 ;;
  "") ;;
  *) echo "[closeout-status] unknown argument: $1" >&2; exit 2 ;;
esac

# ---- platform detection via the shared resolver (identical inline fallback) ----
_OC_ROOT_RESOLVER="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)/../../shared-utils/resolve-oc-root.sh"
# shellcheck source=/dev/null
[[ -f "$_OC_ROOT_RESOLVER" ]] && source "$_OC_ROOT_RESOLVER"
if declare -F resolve_oc_root >/dev/null 2>&1; then
  OC_ROOT="$(resolve_oc_root)" || { echo "[closeout-status] no OpenClaw root found (checked a pinned root, /data/.openclaw, \$HOME/.openclaw)" >&2; exit 2; }
elif [[ -d /data/.openclaw ]]; then
  OC_ROOT=/data/.openclaw
elif [[ -d "$HOME/.openclaw" ]]; then
  OC_ROOT="$HOME/.openclaw"
else
  echo "[closeout-status] no OpenClaw root found (checked a pinned root, /data/.openclaw, \$HOME/.openclaw)" >&2
  exit 2
fi

STATE_FILE="${ZHC_STATE_FILE:-}"
STATE_SEARCHED=""
if [[ -z "$STATE_FILE" ]]; then
  if declare -F resolve_build_state_workspace >/dev/null 2>&1; then
    _ws="$(resolve_build_state_workspace)" && STATE_FILE="$_ws/.workforce-build-state.json"
    STATE_SEARCHED="${OC_BUILD_STATE_SEARCHED:-}"
  else
    for _c in "${OPENCLAW_WORKSPACE_PATH:-}" "$OC_ROOT/workspace" "$HOME/.openclaw/workspace" "/data/.openclaw/workspace"; do
      [ -n "$_c" ] || continue
      case " $STATE_SEARCHED " in *" $_c "*) continue ;; esac
      STATE_SEARCHED="${STATE_SEARCHED:+$STATE_SEARCHED }$_c"
      [ -f "$_c/.workforce-build-state.json" ] && STATE_FILE="$_c/.workforce-build-state.json" && break
    done
  fi
fi
if [[ -z "$STATE_FILE" || ! -f "$STATE_FILE" ]]; then
  echo "[closeout-status] no state file found; checked: ${STATE_SEARCHED:-$STATE_FILE}" >&2
  exit 2
fi

# ---- one jq read of every scalar fact (no writes, no subprocess besides jq) ----
# Field separator is \x1f (unit separator), NOT tab: bash treats IFS whitespace
# as collapsing, so adjacent tabs would silently shift every later field.
SEP=$'\x1f'
company_name=""; company_slug=""; status=""; reason=""; failure=""; partial_reason=""
started=""; completed=""; build_completed=""; qc_status=""; interview_complete=""
cc_url=""; inf1=""; inf1_local=""; inf2=""; video=""; video_local=""; notion=""; n8n=""
tg_verify=""; pending_slots=""; critical_failed=""
IFS="$SEP" read -r company_name company_slug status reason failure partial_reason \
  started completed build_completed qc_status interview_complete \
  cc_url inf1 inf1_local inf2 video video_local notion n8n \
  tg_verify pending_slots critical_failed < <(
  jq -r '[
    (.companyName // ""), (.companySlug // ""), (.closeoutStatus // "not-set"),
    (.closeoutBlockReason // ""), (.closeoutFailureReason // ""), (.closeoutPartialReason // ""),
    (.closeoutStartedAt // ""), (.closeoutCompletedAt // ""), (.buildCompletedAt // ""),
    (.interviewQc.status // ""), ((.interviewComplete // false) | tostring),
    (.commandCenterUrl // ""), (.infographic1Url // ""), (.infographic1LocalPath // ""),
    (.infographic2Url // ""), (.celebrationVideoUrl // ""), (.celebrationVideoLocalPath // ""),
    (.notionRootPageUrl // ""), (.closeoutDeliverables.n8nWired // "" | tostring),
    (.telegramDeliveryVerification.status // ""),
    ((.closeoutPendingSlots // []) | join(",")), ((.closeoutCriticalFailed // []) | join(","))
  ] | map(tostring | gsub("[\u001f\r\n\t]"; " ")) | join("\u001f")' "$STATE_FILE" 2>/dev/null
)

# ---- which OLD CHECK the status names (proof: "the status line names it") ----
check="none"
case "$status" in
  blocked-interview-incomplete)        check="interviewQc-gate:interview-incomplete" ;;
  blocked-qc-pending)                  check="interviewQc-gate:qc-pending" ;;
  blocked-floor-incomplete)            check="verify-zhc-standard:department-floor" ;;
  blocked-libraries-incomplete)        check="verify-zhc-standard:libraries" ;;
  blocked-workforce-verification)      check="verify-zhc-standard:verification" ;;
  blocked-verifier-missing)            check="verifier-missing" ;;
  blocked-wiring-incomplete)           check="verify-wiring" ;;
  blocked-routing-defect)              check="verify-routing" ;;
  blocked-provider-mismatch)           check="smoke-test-provider-capabilities" ;;
  failed)
    case "$failure" in
      preflight:*)           check="preflight:$(printf '%s' "$failure" | sed -n 's/^preflight: \([^ ]*\).*/\1/p')" ;;
      critical-failed*)      check="finalize:critical-legs" ;;
      telegram-unconfirmed*) check="telegram-delivery-confirmation" ;;
      phantom-closeout*)     check="phantom-closeout-guard" ;;
      *)                     check="finalize" ;;
    esac ;;
  pending|generating)
    if [[ -z "$build_completed" ]]; then
      check="build-not-complete"
    elif [[ -n "$qc_status" && "$qc_status" != "pass" && "$qc_status" != "needs-review" ]]; then
      check="interviewQc-gate:${qc_status}"
    else
      check="none:closeout-running"
    fi ;;
  partial)  check="none:soft-failed-legs" ;;
  done|sent) check="none:finished" ;;
  *)        check="unknown-status" ;;
esac
# DEC8 WS17 (row 30): the reason must belong to the status it is printed with.
# A `failed` run names its own closeoutFailureReason; a blocked-* run names its
# closeoutBlockReason. Before this, a box that failed on a preflight printed the
# check for that failure beside a stale block reason left by an earlier, cleared
# blocker (`S2: multimodal.enabled…`), so the record looked stopped by a check the
# finalization does not need. Neither value is changed; only the pairing is.
case "$status" in
  failed) reason_line="${failure:-${reason:-${partial_reason:- - }}}" ;;
  *)      reason_line="${reason:-${failure:-${partial_reason:- - }}}" ;;
esac
[[ -n "$reason_line" ]] || reason_line="-"

# DEC8 WS17-a(1): a status written BEFORE the newest run-closeout.sh on this box
# is a leftover of an older run, not today's stop. It is still printed (nothing is
# hidden or rewritten) but marked `STALE (from <date>)` so it is never read as
# current. "When the status was written" = closeoutCompletedAt, else
# closeoutStartedAt; with neither on record the age cannot be told and no label
# is added. The newest script is the newest mtime among the installed copies
# (this script's own folder, the box's skills folder, and ZHC_RUN_CLOSEOUT_PATHS,
# a colon-separated list the tests use).
stale_label=""
_status_ts="${completed:-$started}"
_status_epoch=""
if [[ -n "$_status_ts" ]]; then
  _status_epoch="$(jq -rn --arg t "$_status_ts" '$t | sub("\\.[0-9]+"; "") | sub("(Z|[+-][0-9][0-9]:?[0-9][0-9])$"; "") | . + "Z" | (try fromdateiso8601 catch empty)' 2>/dev/null)"
fi
if [[ "$_status_epoch" =~ ^[0-9]+$ ]]; then
  _newest=0
  _IFS_SAVE="$IFS"; IFS=":"
  # shellcheck disable=SC2206
  _cands=( "$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)/run-closeout.sh" \
           "$OC_ROOT/skills/37-zhc-closeout/scripts/run-closeout.sh" \
           "$HOME/.openclaw/skills/37-zhc-closeout/scripts/run-closeout.sh" \
           "/data/.openclaw/skills/37-zhc-closeout/scripts/run-closeout.sh" \
           ${ZHC_RUN_CLOSEOUT_PATHS:-} )
  IFS="$_IFS_SAVE"
  for _rc in "${_cands[@]}"; do
    [[ -f "$_rc" ]] || continue
    _mt="$(stat -c %Y "$_rc" 2>/dev/null || stat -f %m "$_rc" 2>/dev/null)"
    [[ "$_mt" =~ ^[0-9]+$ ]] && (( _mt > _newest )) && _newest="$_mt"
  done
  if (( _newest > _status_epoch )); then
    stale_label="STALE (from ${_status_ts%%T*})"
  fi
fi

echo "closeout-status: ${company_name:-<unnamed>} (${company_slug:-no-slug})"
echo "state file: $STATE_FILE"
if [[ -n "$stale_label" ]]; then
  echo "STATUS: ${status} | check=${check} | reason=${reason_line} | ${stale_label}"
  echo "NOTE: ${stale_label} -- this status is older than the newest run-closeout.sh on this box. It is a leftover of an earlier run, NOT today's stop."
  if [[ -z "$build_completed" ]]; then
    echo "TODAY: the build has not finished (buildCompletedAt is not set), so run-closeout.sh has nothing to close out yet."
  fi
else
  echo "STATUS: ${status} | check=${check} | reason=${reason_line}"
fi
echo "build completed: ${build_completed:--}   interviewQc: ${qc_status:--}   interviewComplete: ${interview_complete}"
echo "started: ${started:--}   completed: ${completed:--}"
[[ -n "$pending_slots" || -n "$critical_failed" ]] && \
  echo "pending legs: ${pending_slots:--}   critical failed: ${critical_failed:--}"
echo ""

# ---- messages: slot -> delivered/failed + ts (this is "when each was sent") ----
# Indexed arrays, not associative: macOS ships bash 3.2.
SLOT_STATE=(); SLOT_TS=(); SLOT_MID=()
for _i in 1 2 3 4 5 6 7; do SLOT_STATE[$_i]=""; SLOT_TS[$_i]="-"; SLOT_MID[$_i]="-"; done
while IFS="$SEP" read -r n st ts mid why; do
  [[ -z "$n" ]] && continue
  [[ "$n" =~ ^[1-7]$ ]] || continue
  if [[ "$st" == "failed" ]]; then SLOT_STATE[$n]="failed:${why:--}"; else SLOT_STATE[$n]="delivered"; fi
  SLOT_TS[$n]="$ts"; SLOT_MID[$n]="$mid"
done < <(jq -r '(.messagesDelivered // [])[] | select(type == "object") |
  [ (.n // ""), (if ((.messageId // "") | tostring | length) > 0 then "delivered" else "failed" end),
    (.ts // "-"), ((.messageId // "") | tostring), (.reason // "-") ]
    | map(tostring | gsub("[\u001f\r\n\t]"; " ")) | join("\u001f")' "$STATE_FILE" 2>/dev/null)

# ---- deliverables: exists? + the slot that carried it + when ----
lf() { [[ -n "$1" && "$1" != "null" ]] && echo present || echo missing; }
print_leg() { # name slot exists detail
  local state="never" ts="-"
  if [[ -n "${SLOT_STATE[$2]:-}" ]]; then state="${SLOT_STATE[$2]}"; ts="${SLOT_TS[$2]}"; fi
  printf 'DELIVERABLE  %-18s %-8s sent=%-22s %s @ %s\n' "$1" "$3" "$state" "$4" "$ts"
}

echo "deliverables:"
print_leg command-center 6 "$(lf "$cc_url")"               "url=${cc_url:--}"
print_leg infographic-1  2 "$(lf "${inf1:-$inf1_local}")"  "url=${inf1:--} local=${inf1_local:--}"
print_leg infographic-2  3 "$(lf "$inf2")"                 "url=${inf2:--}"
print_leg video          4 "$(lf "${video:-$video_local}")" "url=${video:--} local=${video_local:--}"
print_leg notion-doc     5 "$(lf "$notion")"               "url=${notion:--}"
n8n_show="missing"; [[ "$n8n" == "true" || "$n8n" == "skipped" ]] && n8n_show="present"
printf 'DELIVERABLE  %-18s %-8s %s\n' "n8n" "$n8n_show" "value=${n8n:--}"
echo ""

echo "messages sent to owner:"
if [[ -z "${SLOT_STATE[1]}${SLOT_STATE[2]}${SLOT_STATE[3]}${SLOT_STATE[4]}${SLOT_STATE[5]}${SLOT_STATE[6]}${SLOT_STATE[7]}" ]]; then
  echo "  none recorded (closeout has not reached the Telegram step)"
else
  for n in 1 2 3 4 5 6 7; do
    [[ -n "${SLOT_STATE[$n]:-}" ]] || continue
    printf '  slot %s  %-22s ts=%s  messageId=%s\n' "$n" "${SLOT_STATE[$n]}" "${SLOT_TS[$n]}" "${SLOT_MID[$n]}"
  done
fi
[[ -n "$tg_verify" ]] && echo "  delivery verification: $tg_verify"
echo ""

# ---- durable blockers (the operator surface the watchdog appends) ----
blockers="$(jq -r '(.closeoutBlockers // [])[] | select(.cleared != true) |
  "  \(.class // "?") since \(.since // "?") :: \(.reason // "-")"' "$STATE_FILE" 2>/dev/null)"
if [[ -n "$blockers" ]]; then
  echo "open blockers:"
  printf '%s\n' "$blockers"
else
  echo "open blockers: none"
fi

exit 0
