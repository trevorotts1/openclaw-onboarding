#!/usr/bin/env bash
# 65-rescue-receiver/wire.sh — idempotent box-side wiring for the RR receiver.
# RR-E15a: the every-2-minute pick-up job is RETIRED. This script never
# registers it. On every install and update pass it REMOVES an existing one by
# exact name only (rescue-rr-box-poll, legacy rescue-rangers-poll) through the
# engine's guarded removal, and keeps the two sending-leg jobs (the 5-minute
# re-send rr-escalate-flush and the daily rr-intake-auth-check). The removal
# never depends on the enrollment store or on rescue-poll.sh existing, and runs
# whenever the openclaw command is found.
#
# RR-027 credential hygiene: enrollment values are PARSED out of the store
# with the SHARED dotenv parser (shared-utils/rescue-env.sh) — this script
# no longer executes the store as shell and no longer exports it (`set -a;
# . file` put every credential in the file into this process's exported
# env, inherited by every child from `cron list` onward). Only the two
# required enrollment values are read, into NON-exported variables; nothing
# else in the store is touched. Malformed config fails visibly (rc from the
# parser, reason on stderr) instead of a silent empty value.
#
# RR-028 readiness + reconciliation (shared-utils/rr-readiness.sh):
#   * The cron is no longer "present or not" by a text grep. It is reconciled
#     (duplicates removed, command/schedule/enabled/delivery flags compared)
#     and then READ BACK before anything is reported.
#   * This script reports an EXPLICIT readiness state with an explicit reason:
#     UNENROLLED / ENROLLED_PENDING / SCHEDULED / VERIFIED (see the engine).
#   * Version-independent by construction: reconciliation reads NO version
#     marker (not ONBOARDING_VERSION, not a `.wired-<version>` sentinel), so
#     the verdict is identical across a software version change and a cron an
#     operator removed is reconciled again on the next pass.
#
# EXIT CODE CONTRACT — this is the INSTALLER's claim, and it is about WIRING:
#   0  files installed / box correctly not enrolled; reconciliation ran and the
#      readiness line states exactly what was and was not proven
#   1  a retryable wiring/config failure: malformed enrollment store, no
#      openclaw CLI, or a cron mutation command that itself failed
# It NEVER means "receiver ready": that claim needs a safe test claim receipt
# in the intended runtime (`rr-readiness.sh --probe`).
#
# WHICH RECONCILE OUTCOMES ARE NON-ZERO (RR-028 review M-2). The reconciler's
# return code is mapped deliberately, not by fall-through:
#   3 readback unavailable  -> 1  NOTHING WAS PROVEN. This script cannot say the
#                                  cron exists, so it must not report success.
#                                  Includes `store_unconfirmed`: only the
#                                  gateway store shows the job and the CLI's own
#                                  listing could not be read (RR-028 re-review
#                                  Z-1 — a store alone never proves readiness).
#   4 desired job not proven -> 1  the ladder ran (or the add was invisible) and
#                                  the readback still does not show the job —
#                                  including `add_not_read_back`. This is the
#                                  exact failure RR-028 exists to end; a roll
#                                  that printed ✓ here would green-light a box
#                                  with no cron at all. Also: `store_diverged`
#                                  (the gateway store contradicts the CLI's own
#                                  listing, so neither licenses a write) and
#                                  `duplicate_protected`/`replace_protected`
#                                  (a stray readiness may not delete: it is
#                                  operator-disabled, or visible only in the
#                                  store). All of these mutate nothing.
#   5 openclaw CLI unresolved -> 1 (unchanged, retryable)
#   7 a mutation command failed -> 1 (unchanged, retryable)
#   6 tombstoned / disabled by owner -> 0  DELIBERATELY ZERO. Nothing failed and
#                                  nothing was attempted: the operator's own
#                                  signal is being respected, which is the
#                                  documented success of this path, not an
#                                  error. A tombstone or an operator-disabled
#                                  job must not turn a fleet roll red forever.
#   8 visibility insufficient -> 0  DELIBERATELY ZERO. The fail-closed refusal:
#                                  no mutation was attempted and none is
#                                  claimed, so there is no wiring failure to
#                                  report — the readiness line carries the
#                                  honest `cron_state_unverifiable`. Treating it
#                                  as retryable would make every roll warn on a
#                                  box whose CLI simply cannot see disabled jobs.
# Any other code is unexpected and is treated as a failure (1), never as success.
set -u

_RECONCILE_ONLY=0
for _arg in "$@"; do
  [ "$_arg" = "--reconcile-only" ] && _RECONCILE_ONLY=1
done

_OCROOT=""
[ -d /data/.openclaw ] && _OCROOT="/data/.openclaw"
[ -z "$_OCROOT" ] && [ -d "$HOME/.openclaw" ] && _OCROOT="$HOME/.openclaw"

# RRX-042: every way this installer can finish is written to one small file,
# so "the roll was green" can never again be the only record of a box that has
# no job collecting answers. Best effort: it never changes the exit code.
_wire_status() {   # _wire_status <true|false|unknown> <reason>
  [ -n "${_OCROOT:-}" ] || return 0
  command -v python3 >/dev/null 2>&1 || return 0
  mkdir -p "$_OCROOT/state/rr-receiver" 2>/dev/null || return 0
  python3 -c 'import json,os,sys,tempfile,time
path, reg, reason, root = sys.argv[1:5]
section = None
for cand in (os.path.join(root, "workspace", "AGENTS.md"),):
    try:
        with open(cand, encoding="utf-8") as fh:
            section = any(line.startswith("## Escalate to Rescue Rangers") for line in fh)
    except OSError:
        section = None
doc = {"schema": "rrx-042/wire-status/1", "at": int(time.time()),
       "poll_registered": {"true": True, "false": False}.get(reg), "reason": reason,
       "escalation_section": section}
fd, tmp = tempfile.mkstemp(prefix=".new-", dir=os.path.dirname(path))
with os.fdopen(fd, "w", encoding="utf-8") as fh:
    json.dump(doc, fh, sort_keys=True); fh.write("\n")
os.chmod(tmp, 0o600); os.replace(tmp, path)
' "$_OCROOT/state/rr-receiver/wire-status.json" "$1" "$2" "$_OCROOT" 2>/dev/null || true
}

# Locate the shared helper beside the skills tree (installed copy) or beside
# this script in the repo tree (repo-side runs / self-tests). Sourced, never
# executed; it defines only functions and exports nothing.
_SHARED_HELPERS=""
for _cand in "$_OCROOT/skills/shared-utils/rescue-env.sh" \
             "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/shared-utils/rescue-env.sh" \
             "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../shared-utils/rescue-env.sh"; do
  [ -n "$_cand" ] && [ -f "$_cand" ] && { _SHARED_HELPERS="$_cand"; break; }
done
[ -n "$_SHARED_HELPERS" ] || { echo "65-rescue-receiver: shared-utils/rescue-env.sh not found (required helper missing)" >&2; _wire_status false shared_helper_missing; exit 0; }
# shellcheck disable=SC1090
. "$_SHARED_HELPERS"

# RR-028 requirement 6: the ONE host/container descriptor owns the runtime
# identity. Sourced from the SAME shared-utils bundle; when it is absent the
# runtime stays UNRESOLVED and the readiness report says so instead of guessing
# (a receipt from an unnamed runtime could never verify anything anyway).
_SHARED_DIR="$(cd "$(dirname "$_SHARED_HELPERS")" && pwd)"
if [ -f "$_SHARED_DIR/oc-env-descriptor.sh" ]; then
  # shellcheck disable=SC1090
  . "$_SHARED_DIR/oc-env-descriptor.sh"
fi

[ -n "$_OCROOT" ] || { echo "65-rescue-receiver: no openclaw root; nothing to wire" >&2; exit 0; }
_SECRETS="$_OCROOT/secrets/.env"
_POLL="$_OCROOT/skills/65-rescue-receiver/rescue-poll.sh"
if command -v ocd_target >/dev/null 2>&1; then
  # Only the parts the reconciler needs: root, platform, the ONE exact
  # service/container target, and the state DB. Deliberately NOT ocd_init —
  # that also resolves the gateway PORT (which can shell a live
  # `openclaw gateway status`), and a wiring pass has no use for a port.
  if [ -z "${OC_CONFIG_ROOT:-}" ]; then OC_CONFIG_ROOT="$_OCROOT"; fi
  ocd_root || true
  ocd_platform
  ocd_target
  ocd_state_db || true
fi

# RR-E15a: neither the store nor the pick-up script gates this pass any more.
# The store is read when it exists; the retirement never needs either file.
_STORE_OK=0
[ -f "$_SECRETS" ] && _STORE_OK=1
if [ "$_STORE_OK" = "0" ]; then
  echo "65-rescue-receiver: enrollment store not present ($_SECRETS); enrollment read skipped" >&2
fi

# Parse ONLY the required enrollment values — never the whole store, never
# an execution, never an export. rc=2 file missing/unreadable, rc=1/3
# malformed lines (fail visibly per RR-027).
RR_RECEIVER_URL=""
RR_BOX_TOKEN=""
RR_BOX_SLUG=""
_rc_url=0; _rc_tok=0; _rc_slug=0
if [ "$_STORE_OK" = "1" ]; then
  RR_RECEIVER_URL=$(rescue_env_get "$_SECRETS" RR_RECEIVER_URL); _rc_url=$?
  RR_BOX_TOKEN=$(rescue_env_get "$_SECRETS" RR_BOX_TOKEN); _rc_tok=$?
  RR_BOX_SLUG=$(rescue_env_get "$_SECRETS" RR_BOX_SLUG); _rc_slug=$?
fi
case "$_rc_url$_rc_tok$_rc_slug" in
  *2*)
    echo "65-rescue-receiver: secrets store unreadable ($_SECRETS) — poll cron NOT registered" >&2
    _wire_status false secrets_unreadable
    exit 0
    ;;
esac
if [ "$_rc_url" = 3 ] || [ "$_rc_tok" = 3 ] || [ "$_rc_slug" = 3 ] \
   || [ "$_rc_url" = 1 ] || [ "$_rc_tok" = 1 ] || [ "$_rc_slug" = 1 ]; then
  # malformed store lines OR missing required value: both fail visibly.
  # Absence keeps the historical unenrolled behavior (dark, no cron);
  # malformed lines are a NEW visible failure with the reason already on
  # stderr from the parser (line numbers named, values never printed).
  if [ "$_rc_url" = 3 ] || [ "$_rc_tok" = 3 ] || [ "$_rc_slug" = 3 ]; then
    echo "65-rescue-receiver: malformed enrollment config in $_SECRETS (see rescue-env lines above)" >&2
    _wire_status false enrollment_malformed
    exit 1
  fi
fi
# Enrollment values must NOT be in this process's environment when ANY child
# runs: RR-027 pins that no `openclaw` child ever sees the store's token, and
# this process itself is such a child's parent — every `cron list`/`cron rm`
# the retire pass below shells inherits nothing. The values are existence-checked
# HERE into a name-only summary, then dropped from the environment before the
# first CLI invocation.
_MISSING_ENROLL=""
[ -n "${RR_RECEIVER_URL:-}" ] || _MISSING_ENROLL="$_MISSING_ENROLL RR_RECEIVER_URL"
[ -n "${RR_BOX_TOKEN:-}" ]    || _MISSING_ENROLL="$_MISSING_ENROLL RR_BOX_TOKEN"
[ -n "${RR_BOX_SLUG:-}" ]     || _MISSING_ENROLL="$_MISSING_ENROLL RR_BOX_SLUG"
_MISSING_ENROLL="${_MISSING_ENROLL# }"
unset RR_RECEIVER_URL RR_BOX_TOKEN RR_BOX_SLUG
# RR-028 requirement 4: slug AND token AND URL must all RESOLVE before a cron is
# registered. Registering a poller for a box the poll itself would dark-exit
# (rescue-poll.sh requires all three) is a false success, so the wiring gate is
# the same set the poll enforces.
_NAME="rescue-rr-box-poll"
_LEGACY_NAME="rescue-rangers-poll"
# RR INTAKE AUTH SELF-CHECK (daily). Separate leg, separate cron, separate name.
# The poll cron above covers the RETURN leg. Nothing covered the ESCALATION
# INTAKE, so a box whose RESCUE_RANGERS_WEBHOOK_SECRET went stale after an
# operator-side rotation 401s silently for as long as nobody escalates.
_AUTH_NAME="rr-intake-auth-check"
_AUTH_CHECK="$_OCROOT/skills/65-rescue-receiver/rr-intake-auth-check.sh"
# Off-peak and on an odd minute so a fleet-wide roll does not put every box on
# the intake at the same second.
_AUTH_CRON="23 7 * * *"
# The updater invokes installers with a stripped environment; on Mac boxes
# /opt/homebrew/bin is NOT on that PATH, so `command -v openclaw` fails even
# though the CLI exists. Fall back to the standard install locations before
# giving up (a hard exit here withholds the .wired sentinel forever).
_OC_BIN=""
if command -v openclaw >/dev/null 2>&1; then
  _OC_BIN="openclaw"
elif [ -x /opt/homebrew/bin/openclaw ]; then
  _OC_BIN="/opt/homebrew/bin/openclaw"
elif [ -x /usr/local/bin/openclaw ]; then
  _OC_BIN="/usr/local/bin/openclaw"
elif [ -x "$HOME/.local/bin/openclaw" ]; then
  _OC_BIN="$HOME/.local/bin/openclaw"
fi
# The CLI is a node script with a `#!/usr/bin/env node` shebang. Under the
# updater's stripped PATH, `env` cannot resolve node even when the CLI path
# is absolute — so prepend the CLI's own directory (where the toolchain's
# node symlink lives) to PATH before invoking it.
case "$_OC_BIN" in
  */*) _BIN_DIR="${_OC_BIN%/*}"; [ -d "$_BIN_DIR" ] && PATH="$_BIN_DIR:$PATH";;
esac

# ---------------------------------------------------------------------------
# _cron_count NAME  -> sets _CRON_N (exact-name matches) and _CRON_IDS.
#
# Reads `cron list --json --all`: without --all a job an operator DISABLED is
# hidden, so it looked absent and was re-added as a duplicate on every roll. A
# disabled job counts as present and is never re-enabled or re-added. Exact name
# match on parsed JSON (node, then python3). When NEITHER can read the list the
# answer is UNKNOWN (_CRON_N=-1), never a grep guess: the function then returns
# success so every caller does nothing. `--all` can print nothing at all, so an
# empty answer retries without it.
# ---------------------------------------------------------------------------
_cron_count() {
  _CRON_N=0; _CRON_IDS=""; _CRON_DEF=""
  # Ask the gateway for ONLY the jobs matching this name (--query), so the answer
  # stays far below the CLI page size (200) however many jobs the box holds. An
  # unfiltered list on a box with >200 jobs is a first page that can omit a job
  # that exists, and the job was re-added on every roll (Beverly Sanders: 24
  # copies). A CLI without --query falls back to the unfiltered list, and a page
  # that says more exist (hasMore / total) is UNKNOWN below, never "absent".
  _cc_json="$("$_OC_BIN" cron list --json --all --query "$1" 2>/dev/null)"
  [ -n "$_cc_json" ] || _cc_json="$("$_OC_BIN" cron list --json --query "$1" 2>/dev/null)"
  [ -n "$_cc_json" ] || _cc_json="$("$_OC_BIN" cron list --json --all 2>/dev/null)"
  [ -n "$_cc_json" ] || _cc_json="$("$_OC_BIN" cron list --json 2>/dev/null)"
  _cc_js='let d="";process.stdin.on("data",c=>d+=c).on("end",()=>{const n=process.argv[1],h=[];let f="";const x=JSON.parse(d);if(x&&(x.hasMore===true||(typeof x.total==="number"&&Array.isArray(x.jobs)&&x.total>x.jobs.length))){console.log("-1 ");return}(function w(o){if(Array.isArray(o))o.forEach(w);else if(o&&typeof o==="object"){if(o.name===n){h.push(o.id||o.jobId||"?");if(f===""){const s=o.schedule||{},p=o.payload||{},a=Array.isArray(p.argv)?p.argv:[];f=(s.expr||"")+"|"+(a[0]==="sh"&&a[1]==="-lc"?(a[2]||""):(p.command||a.join(" ")))+"|"+((o.delivery||{}).mode||"")}}Object.values(o).forEach(w)}})(x);console.log(h.length+" "+h.join(",")+" "+f)})'
  _cc_py='import json,sys
n=sys.argv[1];h=[];f=[]
def w(o):
    if isinstance(o,list):
        [w(x) for x in o]
    elif isinstance(o,dict):
        if o.get("name")==n:
            h.append(str(o.get("id") or o.get("jobId") or "?"))
            s=o.get("schedule") or {};p=o.get("payload") or {};a=p.get("argv") if isinstance(p.get("argv"),list) else []
            f.append("%s|%s|%s"%(s.get("expr") or "",(a[2] if len(a)>2 else "") if a[:2]==["sh","-lc"] else (p.get("command") or " ".join(map(str,a))),(o.get("delivery") or {}).get("mode") or ""))
        [w(v) for v in o.values()]
x=json.load(sys.stdin)
if isinstance(x,dict) and (x.get("hasMore") is True or (isinstance(x.get("total"),int) and isinstance(x.get("jobs"),list) and x["total"]>len(x["jobs"]))):
    print(-1,"");sys.exit(0)
w(x);print(len(h),",".join(h),f[0] if f else "")'
  _cc_out=""
  if command -v node >/dev/null 2>&1; then
    _cc_out="$(printf '%s' "$_cc_json" | node -e "$_cc_js" "$1" 2>/dev/null)"
  fi
  if [ -z "$_cc_out" ] && command -v python3 >/dev/null 2>&1; then
    _cc_out="$(printf '%s' "$_cc_json" | python3 -c "$_cc_py" "$1" 2>/dev/null)"
  fi
  if [ -n "$_cc_out" ]; then
    _CRON_N="${_cc_out%% *}"; _cc_rest="${_cc_out#* }"; _CRON_IDS="${_cc_rest%% *}"; _CRON_DEF="${_cc_rest#* }"
    [ "$_CRON_N" = "-1" ] && echo "65-rescue-receiver: the cron list for $1 is incomplete (more jobs exist than the page returned); treating it as UNKNOWN and adding nothing" >&2
  else
    # RRX-018: neither node nor python3 could read the cron list. That is
    # UNKNOWN, not "absent". Callers must not add a job on an unknown.
    _CRON_N=-1
    echo "65-rescue-receiver: cannot read the cron list as JSON (node and python3 both unavailable or the list was not JSON); treating $1 as UNKNOWN and adding nothing" >&2
  fi
  if [ "$_CRON_N" -gt 1 ]; then
    echo "65-rescue-receiver: WARNING $_CRON_N crons named $1 exist (ids: $_CRON_IDS)" >&2
  fi
  [ "$_CRON_N" -ne 0 ]
}

# ---------------------------------------------------------------------------
# _cron_dedupe NAME - run right after _cron_count found MORE than one job with
# exactly NAME (callers: only the two names this installer owns). Keeps ONE (the
# newest enabled; none enabled -> the newest by createdAtMs), removes the rest
# with `cron rm`, logging every removed id and definition, then re-counts so the
# caller converges the survivor. An unknown count (-1), a job without an id, or a
# parse that disagrees with the count removes nothing. Exact name only. Needs
# python3 (the list read in _cron_count is reused); without it nothing happens.
# ---------------------------------------------------------------------------
_cron_dedupe() {
  [ "$_CRON_N" -gt 1 ] 2>/dev/null || return 0
  command -v python3 >/dev/null 2>&1 || return 0
  _dd_out="$(printf '%s' "$_cc_json" | python3 -c '
import json,sys
n=sys.argv[1];c=int(sys.argv[2]);h=[]
def w(o):
    if isinstance(o,list):
        [w(x) for x in o]
    elif isinstance(o,dict):
        if o.get("name")==n: h.append(o)
        [w(v) for v in o.values()]
w(json.load(sys.stdin))
if len(h)!=c or any(not j.get("id") for j in h): sys.exit(0)
h.sort(key=lambda j:(j.get("enabled") is True,j.get("createdAtMs") or 0))
for j in h[:-1]: print("RM\t%s\t%s"%(j["id"],json.dumps(j,sort_keys=True)))
' "$1" "$_CRON_N" 2>/dev/null)" || return 0
  [ -n "$_dd_out" ] || return 0
  _dd_tab="$(printf '\t')"
  printf '%s\n' "$_dd_out" | while IFS="$_dd_tab" read -r _dd_k _dd_id _dd_def; do
    echo "65-rescue-receiver: removing duplicate cron $1 id=$_dd_id definition=$_dd_def" >&2
    "$_OC_BIN" cron rm "$_dd_id" >&2 || echo "65-rescue-receiver: WARNING cron rm $_dd_id failed" >&2
  done
  _cron_count "$1" || true
  return 0
}

# ---------------------------------------------------------------------------
# _cron_converge NAME CRON COMMAND - run right after _cron_count found NAME.
# Exactly ONE job by that name whose schedule, command or delivery differs from
# what this installer adds is rewritten IN PLACE (same id; `cron edit` without
# --enable/--disable leaves its on/off switch alone). Duplicates (ambiguous),
# an unknown count, or a job with no id are never edited. Never adds a job.
# ---------------------------------------------------------------------------
_cron_converge() {
  [ "$_CRON_N" = 1 ] && [ -n "$_CRON_IDS" ] && [ "$_CRON_IDS" != "?" ] || return 0
  [ "$_CRON_DEF" = "$2|$3|none" ] && return 0
  _cv_id="$_CRON_IDS"; _cv_was="$_CRON_DEF"
  if "$_OC_BIN" cron edit "$_cv_id" --cron "$2" --command "$3" --no-deliver >&2 \
     && _cron_count "$1" && [ "$_CRON_DEF" = "$2|$3|none" ]; then
    echo "65-rescue-receiver: cron $1 ($_cv_id) updated in place to $2 -> $3, delivery none (was: $_cv_was) (READ BACK)"
  else
    echo "65-rescue-receiver: WARNING cron $1 ($_cv_id) differs from this installer (now: $_cv_was) and the in-place edit did not read back; left for the next run" >&2
  fi
  return 0
}

# ---------------------------------------------------------------------------
# register_intake_auth_cron
#
# Declares the DAILY escalation-intake auth self-check as its own openclaw cron.
# Idempotent by DECLARATION KEY (the cron name): present means leave it alone,
# absent means add it once.
#
# GUARDED ON THE SCRIPT EXISTING. A cron whose command is not on disk is a cron
# that fails every day forever, and an older bundle that predates this file must
# not get one. This is the same gate wire.sh already applies to rescue-poll.sh.
#
# DELIVERY NONE IS NOT OPTIONAL. This check runs unattended every day on a
# client box. If the CLI will not accept --no-deliver, NOTHING is registered and
# the refusal is reported: a delivering daily cron would put operator-facing
# credential diagnostics into the client's chat. A missing check is a gap; a
# delivering one is client spam, and the gap is the lesser harm.
# ---------------------------------------------------------------------------
register_intake_auth_cron() {
  if [ ! -f "$_AUTH_CHECK" ]; then
    echo "65-rescue-receiver: $_AUTH_NAME NOT registered - rr-intake-auth-check.sh is not installed at $_AUTH_CHECK (older bundle); a cron whose command does not exist would fail every day" >&2
    return 0
  fi
  if _cron_count "$_AUTH_NAME"; then
    _cron_dedupe "$_AUTH_NAME"
    echo "65-rescue-receiver: cron $_AUTH_NAME present or unknown (count=$_CRON_N); not added"
    _cron_converge "$_AUTH_NAME" "$_AUTH_CRON" "bash $_AUTH_CHECK"
    return 0
  fi
  if "$_OC_BIN" cron add --name "$_AUTH_NAME" --cron "$_AUTH_CRON" --no-deliver \
       --command "bash $_AUTH_CHECK" >&2; then
    if _cron_count "$_AUTH_NAME"; then
      echo "65-rescue-receiver: registered cron $_AUTH_NAME ($_AUTH_CRON, delivery none) -> bash $_AUTH_CHECK (READ BACK)"
    else
      echo "65-rescue-receiver: cron $_AUTH_NAME add returned 0 but did NOT read back; not claiming it is scheduled" >&2
    fi
  else
    echo "65-rescue-receiver: cron $_AUTH_NAME NOT registered - the CLI refused the add with --no-deliver. Nothing was registered WITHOUT it on purpose: a delivering daily auth check would route operator-facing credential diagnostics into the client chat." >&2
  fi
  return 0
}

# ---------------------------------------------------------------------------
# register_escalate_flush_cron
#
# Declares the OUTBOX FLUSH as its own openclaw cron. Cases written to the
# outbox are only sent when something drains it; without this job a case sits
# unsent until somebody happens to run the flush by hand.
# Idempotent by DECLARATION KEY (the cron name): present means leave it alone,
# absent means add it once.
#
# GUARDED ON THE SCRIPT EXISTING. A cron whose command is not on disk is a cron
# that fails every five minutes forever, and an older bundle that predates this
# file must not get one. This is the same gate wire.sh already applies to
# rescue-poll.sh.
#
# DELIVERY NONE IS NOT OPTIONAL. This job runs unattended every five minutes on
# a client box. If the CLI will not accept --no-deliver, NOTHING is registered
# and the refusal is reported: a delivering five-minute cron is client spam on a
# timer, and a missing flush is the lesser harm.
# ---------------------------------------------------------------------------
register_escalate_flush_cron() {
  local _FLUSH_NAME="rr-escalate-flush"
  local _FLUSH_CHECK="$_OCROOT/skills/65-rescue-receiver/rr_escalate.py"
  local _FLUSH_CRON="*/5 * * * *"
  if [ ! -f "$_FLUSH_CHECK" ]; then
    echo "65-rescue-receiver: $_FLUSH_NAME NOT registered - rr_escalate.py is not installed at $_FLUSH_CHECK (older bundle); a cron whose command does not exist would fail every day" >&2
    return 0
  fi
  if _cron_count "$_FLUSH_NAME"; then
    _cron_dedupe "$_FLUSH_NAME"
    echo "65-rescue-receiver: cron $_FLUSH_NAME present or unknown (count=$_CRON_N); not added"
    _cron_converge "$_FLUSH_NAME" "$_FLUSH_CRON" "python3 $_FLUSH_CHECK flush"
    return 0
  fi
  if "$_OC_BIN" cron add --name "$_FLUSH_NAME" --cron "$_FLUSH_CRON" --no-deliver \
       --command "python3 $_FLUSH_CHECK flush" >&2; then
    if _cron_count "$_FLUSH_NAME"; then
      echo "65-rescue-receiver: registered cron $_FLUSH_NAME ($_FLUSH_CRON, delivery none) -> python3 $_FLUSH_CHECK flush (READ BACK)"
    else
      echo "65-rescue-receiver: cron $_FLUSH_NAME add returned 0 but did NOT read back; not claiming it is scheduled" >&2
    fi
  else
    echo "65-rescue-receiver: cron $_FLUSH_NAME NOT registered - the CLI refused the add with --no-deliver. Nothing was registered WITHOUT it on purpose: a delivering daily auth check would route operator-facing credential diagnostics into the client chat." >&2
  fi
  return 0
}

# ---------------------------------------------------------------------------
# RR-028 engine. Absent (an older skills bundle, or a self-test fixture that
# ships only the RR-027 helper) => keep the historical registration path and
# say plainly that readiness is UNKNOWN rather than inventing a state.
# ---------------------------------------------------------------------------
_ENGINE=""
for _cand in "$_OCROOT/skills/shared-utils/rr-readiness.sh" \
             "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/shared-utils/rr-readiness.sh" \
             "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../shared-utils/rr-readiness.sh"; do
  [ -n "$_cand" ] && [ -f "$_cand" ] && { _ENGINE="$_cand"; break; }
done

# The engine is SOURCED here — definitions only; `rrr_init` and the reconcile
# ladder still run below, in order — because the legacy cleanup immediately
# below is a REMOVAL and must go through the SAME guards as every other removal.
_RRR_LOADED=0
if [ -n "$_ENGINE" ]; then
  # shellcheck disable=SC1090
  . "$_ENGINE"
  _RRR_LOADED=1
  # The engine uses the SAME CLI this script resolved (and its runtime id
  # therefore names the same intended runtime).
  RRR_OPENCLAW_OVERRIDE="$_OC_BIN"
  # The descriptor's validated DB (ocd_state_db) first: it is the only view
  # that shows a DISABLED job. Explicit OC_STATE_DB still wins for fixtures.
  RRR_DB="${OC_STATE_DB:-${OCD_DB:-}}"
  if [ -z "$RRR_DB" ]; then
    # No descriptor (older bundle): try the canonical paths before settling
    # for a CLI-only readback.
    for _cand in "$_OCROOT/state/openclaw.sqlite" "$_OCROOT/state.sqlite" "$_OCROOT/data/openclaw.sqlite" "$_OCROOT/openclaw.sqlite"; do
      [ -s "$_cand" ] && { RRR_DB="$_cand"; break; }
    done
  fi
  rrr_tools_resolve
fi

# ---------------------------------------------------------------------------
# rrr_retire_pickup <exact-name> — RR-E15a. Removes every ENABLED job carrying
# that EXACT name through the engine's own guarded removal `rrr_cron_removable`
# (the CLI's OWN listing must show the id with an OBSERVED enabled=true). A job
# the owner switched off, or whose switch state no view reports, is LEFT and
# reported in one line. Names are matched whole; the operator rescue desk's
# jobs (rr-repair-desk-*) can never match.
# ---------------------------------------------------------------------------
rrr_retire_pickup() {
  _retire_name="$1"
  [ -n "${_OC_BIN:-}" ] || return 0
  if [ "${_RRR_LOADED:-0}" != "1" ]; then
    _cron_count "$_retire_name" || true
    [ "$_CRON_N" = "0" ] && return 0
    echo "65-rescue-receiver: retired pick-up job $_retire_name is present or unknown but the RR-028 engine is not installed, so its switch state cannot be read — NOT removed" >&2
    return 0
  fi
  _retire_keep="$RRR_NAME"
  RRR_NAME="$_retire_name"
  rrr_cron_readback || true
  rrr_cron_eval
  RRR_NAME="$_retire_keep"
  for _retire_id in $RRR_CRON_IDS; do
    if rrr_cron_removable "$_retire_id"; then
      if "$_OC_BIN" cron rm "$_retire_id" >&2; then
        echo "65-rescue-receiver: removed retired pick-up job $_retire_name (id $_retire_id)"
      else
        echo "65-rescue-receiver: retired pick-up job $_retire_name rm FAILED (id $_retire_id); left in place, the next pass retries" >&2
      fi
    else
      echo "65-rescue-receiver: retired pick-up job $_retire_name (id $_retire_id) NOT removed — the owner switched it off, or its switch state cannot be read; left exactly as the owner left it" >&2
    fi
  done
  return 0
}

# RR-E15a: the retirement runs BEFORE any gate below can exit — enrolled or
# not, whether or not rescue-poll.sh exists. RR-E15d deletes that script, and an
# early exit on it would leave the job firing a missing file forever.
rrr_retire_pickup "$_NAME"
rrr_retire_pickup "$_LEGACY_NAME"

if [ -n "$_MISSING_ENROLL" ]; then
  # Report WHY, by NAME, from the engine's explicit state machine when it is
  # installed; otherwise fall back to the historical prose line. The enrollment
  # values themselves left the environment above (RR-027: no CLI child ever
  # inherits them), so only the NAMES of what is missing are reported.
  _ENGINE_EARLY=""
  for _cand in "$_OCROOT/skills/shared-utils/rr-readiness.sh" \
               "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/shared-utils/rr-readiness.sh"; do
    [ -n "$_cand" ] && [ -f "$_cand" ] && { _ENGINE_EARLY="$_cand"; break; }
  done
  _MISSING_EARLY="$_MISSING_ENROLL"
  if [ -n "$_ENGINE_EARLY" ]; then
    # shellcheck disable=SC1090
    . "$_ENGINE_EARLY"
    # Enrollment-only resolution for the STATE machine. RRX-012: the cron view
    # is still not consulted for readiness here, but an unenrolled box now
    # registers the two daily jobs (intake check + outbox flush) and no poll.
    rrr_tools_resolve
    rrr_enrollment_resolve "$_SECRETS"
    rrr_evaluate
    echo "65-rescue-receiver: readiness=$RRR_STATE reason=$RRR_REASON detail=$RRR_DETAIL"
  else
    echo "65-rescue-receiver: box not enrolled (missing:${_MISSING_EARLY}) — poll cron NOT registered"
  fi
  # RRX-012: a box that is not enrolled on the reply leg can still SEND cases.
  # It gets the daily check of the sending channel and the outbox flush too.
  if [ -n "$_OC_BIN" ]; then
    register_intake_auth_cron
    register_escalate_flush_cron
  fi
  _wire_status false not_enrolled
  exit 0
fi

if [ -z "$_OC_BIN" ]; then
  echo "65-rescue-receiver: openclaw CLI not found" >&2
  _wire_status false cli_not_found
  exit 1
fi

# ---------------------------------------------------------------------------
# RR-E15a: the every-2-minute pick-up job is retired. Nothing below registers
# it. Readiness is REPORTED (never reconciled): the state machine runs with the
# retirement flag, so the absence of that job is the intended state, not a
# pending step. A verified receipt still proves the receiver end to end.
# ---------------------------------------------------------------------------
if [ "$_RRR_LOADED" = "1" ]; then
  RRR_RETIRED=1
  rrr_init "$_OCROOT" "$_SECRETS" "$_POLL" "$_OCROOT/state/rr-receiver"
  # The receipt still proves the receiver end to end; without this read the
  # ladder can never leave SCHEDULED, so a probed box would regress silently.
  if [ "$RRR_DIGEST_STATE" = "resolved" ]; then
    rrr_receipt_read "$_OCROOT/state/rr-receiver" "$RRR_DIGEST"
  fi
  rrr_evaluate
  _iv_tool="$_OCROOT/skills/65-rescue-receiver/rr_install_verify.py"
  _iv_ok=0
  if [ -f "$_iv_tool" ] && command -v python3 >/dev/null 2>&1; then
    _iv_out="$(python3 "$_iv_tool" --skills-root "$_OCROOT/skills" --include-added 2>/dev/null)"; _iv_rc=$?
    [ "$_iv_rc" -eq 0 ] && _iv_ok=1
  else
    _iv_out='{"why":"rr_install_verify.py or python3 missing"}'
  fi
  if [ "$_iv_ok" = "1" ]; then
    echo "65-rescue-receiver: files-installed=1 (every required file exists, is non-empty and parses; receiver readiness is a separate claim)"
  else
    echo "65-rescue-receiver: files-installed=0 detail=$_iv_out" >&2
  fi
  [ "$_RECONCILE_ONLY" = "1" ] && echo "65-rescue-receiver: reconcile-only pass (the roll copies files; this pass reports)"
  echo "65-rescue-receiver: readiness=$RRR_STATE reason=$RRR_REASON digest=${RRR_DIGEST:-none} runtime=${RRR_RUNTIME_ID:-unresolved} coverage=$RRR_COVERAGE"
  echo "65-rescue-receiver: detail=$RRR_DETAIL"
  if [ "$RRR_STATE" != "VERIFIED" ]; then
    echo "65-rescue-receiver: receiver readiness NOT verified — prove it in the intended runtime: bash $_OCROOT/skills/65-rescue-receiver/rr-readiness.sh --probe"
  fi
  register_intake_auth_cron
  register_escalate_flush_cron
  [ "$_iv_ok" = "1" ] || exit 1
  # The exit code repeats the readiness verdict: a box whose scheduling is not
  # proven must not exit 0, or a roll prints ✓ over a receiver that cannot
  # collect answers. The reasons below are DELIBERATE non-mutations — nothing
  # was attempted and nothing is claimed — and stay zero, exactly as the
  # reconciler's own 6/8 codes did before the pick-up job was retired.
  case "$RRR_REASON" in
    ""|pickup_retired|ready_receipt_*|cron_disabled_by_owner|cron_tombstoned|cron_state_unverifiable|cron_enabled_unobservable) ;;
    *) exit 1 ;;
  esac
  # RRX-042: poll_registered is FALSE for good — the job is retired, not broken.
  # The reason is the constant retirement marker, never the ladder's verdict:
  # this pass registers nothing whatever the readback says, and a later update
  # pass must recognise the retirement from this file alone.
  _wire_status false pickup_retired
  exit 0
fi

echo "65-rescue-receiver: readiness=UNKNOWN reason=engine_not_installed detail=shared-utils/rr-readiness.sh not found beside rescue-env.sh; nothing is registered by this pass (the pick-up job is retired)" >&2
_wire_status false engine_not_installed
register_intake_auth_cron
register_escalate_flush_cron
exit 0
