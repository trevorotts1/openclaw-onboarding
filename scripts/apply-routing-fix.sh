#!/usr/bin/env bash
# apply-routing-fix.sh — Idempotent 4-layer routing-defect fix for every OpenClaw box.
#
# Bakes the permanent fix for the "master agent builds inline instead of routing to
# departments" defect. All four layers MUST pass before a box is considered routing-clean.
#
# LAYER 1 — DOCTRINE INTO THE CORRECT AGENTS.MD
#   Resolves the main agent's ACTUAL workspace from openclaw.json (per-agent workspace
#   override first, then agents.defaults.workspace, then the canonical default) and
#   injects ROLE_DISCIPLINE_V1 + CEO_ROUTING_NO_LOOPHOLES_V1 into THAT file's AGENTS.md,
#   plus the PRIME DIRECTIVE into its SOUL.md. The prior bug wrote doctrine to
#   ~/clawd/AGENTS.md while the agent read from ~/.openclaw/workspace/AGENTS.md.
#
# LAYER 2 — RETIRE LEGACY EMPTY SKILL LIST
#   CEO fallback execution inherits installed skills. Preserve nonempty owner lists
#   and personal-assistant configuration; remove the old generated router-only [].
#
# LAYER 3 — SYMLINK UNBLOCK
#   Adds the workspace real-path to skills.load.allowSymlinkTargets so the `tasks`
#   skill loads (symlink-escape guard was skipping it). Baked into the config write.
#
# LAYER 4 — SEED DEPARTMENT WORKSPACES
#   Ensures department rows are present in mission-control.db so department_slug
#   (e.g. "presentations") resolves to a real workspace_id instead of null/ceo-fallback.
#   Delegates to the existing 32-command-center-setup/scripts/seed-workspaces.py.
#
# Usage:
#   bash apply-routing-fix.sh              # apply all layers
#   bash apply-routing-fix.sh --dry-run    # print what WOULD change, no writes
#
# Idempotent: safe to re-run; every layer is guarded by a marker or state check.
# Backs up openclaw.json before any JSON edits.
#
# Exit codes:
#   0  — all layers applied (or already applied — idempotent no-op)
#   1  — fatal error (config missing, JSON invalid, etc.)

set -euo pipefail

DRY_RUN=0
for _arg in "$@"; do
  [[ "$_arg" == "--dry-run" ]] && DRY_RUN=1
done

# ─── Shared helpers ───────────────────────────────────────────────────────────

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ONBOARDING_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"

_log() { printf '[apply-routing-fix] %s\n' "$*"; }
_warn() { printf '[apply-routing-fix] WARN: %s\n' "$*" >&2; }
_dry() { printf '[apply-routing-fix] DRY-RUN: %s\n' "$*"; }

# ─── Platform detection ───────────────────────────────────────────────────────

if [ -f /data/.openclaw/openclaw.json ]; then
  OC_ROOT="/data/.openclaw"
elif [ -f "$HOME/.openclaw/openclaw.json" ]; then
  OC_ROOT="$HOME/.openclaw"
else
  echo "[apply-routing-fix] ERROR: cannot find openclaw.json in /data/.openclaw or $HOME/.openclaw" >&2
  exit 1
fi

OC_CONFIG="$OC_ROOT/openclaw.json"
TIMESTAMP=$(date +%Y%m%d%H%M%S)
OC_BACKUP="$OC_CONFIG.bak-routing-fix-$TIMESTAMP"

_log "config: $OC_CONFIG"
_log "dry-run: $DRY_RUN"

# ─── Backup ───────────────────────────────────────────────────────────────────

if [ "$DRY_RUN" = "0" ]; then
  cp "$OC_CONFIG" "$OC_BACKUP"
  _log "backed up to: $OC_BACKUP"
  [ -f "$(dirname "$0")/prune-openclaw-json-backups.sh" ] && bash "$(dirname "$0")/prune-openclaw-json-backups.sh" "$(dirname "$OC_CONFIG")" >/dev/null 2>&1 || true
fi

# ─── Resolve main agent workspace (shared by L1 + L2 + L3) ──────────────────
# Priority:
#   1. agents.list[id=main].workspace (per-agent override)
#   2. agents.defaults.workspace via openclaw CLI
#   3. $OC_ROOT/workspace (canonical default)

WORKSPACE_DIR=""

# Step 1: per-agent workspace override on the "main" agent
WORKSPACE_DIR=$(OC_JSON="$OC_CONFIG" python3 - <<'PYEOF'
import json, os, sys

def _oc_agents(cfg):
    """Live agent dicts + an identity->id map, from agents.entries (canonical,
    keyed by agent id) with a fallback to legacy agents.list.

    Returns LIVE references into cfg so a caller may mutate an entry and write
    cfg back — building copies here would make the L2/L5 appliers mutate a
    throwaway, write the file back unchanged and still report success.

    The id is carried in a side map, NEVER written into the entry:
    agents.entries.<id> rejects an "id" key ("Unrecognized key: id") and the
    config would fail validation.
    """
    _ag = cfg.get("agents", {}) or {}
    _en = _ag.get("entries", {}) or {}
    if isinstance(_en, dict) and _en:
        lst = [v for v in _en.values() if isinstance(v, dict)]
        ids = {id(v): k for k, v in _en.items() if isinstance(v, dict)}
    else:
        lst = [a for a in (_ag.get("list", []) or []) if isinstance(a, dict)]
        ids = {id(a): a.get("id") for a in lst}
    return lst, ids


def _oc_id(ag, default="<unknown>"):
    """Agent id for a dict returned by _oc_agents()."""
    if not isinstance(ag, dict):
        return default
    return _OC_IDS.get(id(ag)) or ag.get("id") or default

try:
    cfg = json.load(open(os.environ['OC_JSON']))
    _agents, _OC_IDS = _oc_agents(cfg)
    for ag in _agents:
        if (_OC_IDS.get(id(ag)) or ag.get('id')) == 'main':
            ws = ag.get('workspace')
            if ws:
                print(os.path.expanduser(ws))
                sys.exit(0)
except Exception:
    pass
sys.exit(0)
PYEOF
) || WORKSPACE_DIR=""

# Step 2: agents.defaults.workspace via CLI
if [ -z "$WORKSPACE_DIR" ] && command -v openclaw >/dev/null 2>&1; then
  WORKSPACE_DIR=$(openclaw config get agents.defaults.workspace 2>/dev/null \
    | head -1 | python3 -c "
import sys, json, os
try:
    raw = sys.stdin.read().strip()
    print(os.path.expanduser(json.loads(raw) if raw.startswith('\"') else raw))
except Exception:
    pass
" 2>/dev/null) || WORKSPACE_DIR=""
fi

# Step 3: canonical default
WORKSPACE_DIR="${WORKSPACE_DIR:-$OC_ROOT/workspace}"
[ ! -d "$WORKSPACE_DIR" ] && WORKSPACE_DIR="$OC_ROOT/workspace"

_log "resolved workspace: $WORKSPACE_DIR"

if [ "$DRY_RUN" = "0" ]; then
  mkdir -p "$WORKSPACE_DIR"
fi

AGENTS_FILE="$WORKSPACE_DIR/AGENTS.md"
SOUL_FILE="$WORKSPACE_DIR/SOUL.md"

# ═════════════════════════════════════════════════════════════════════════════
# LAYER 1 — DOCTRINE INTO THE CORRECT AGENTS.MD + SOUL.MD
# ═════════════════════════════════════════════════════════════════════════════
_log "--- LAYER 1: doctrine injection ---"

ROLE_DISC_MARKER="<!-- ROLE_DISCIPLINE_V1 -->"
CEO_ORCH_V2_MARKER="<!-- CEO_ORCHESTRATOR_RULE_V2 -->"

# --- AGENTS.md: ROLE_DISCIPLINE_V1 ---
if grep -qF "$ROLE_DISC_MARKER" "$AGENTS_FILE" 2>/dev/null; then
  _log "L1: ROLE_DISCIPLINE_V1 already present in $AGENTS_FILE — no-op"
else
  if [ "$DRY_RUN" = "1" ]; then
    _dry "would inject ROLE_DISCIPLINE_V1 into $AGENTS_FILE"
  else
    touch "$AGENTS_FILE"
    ORIGINAL_CONTENT=$(cat "$AGENTS_FILE" 2>/dev/null || true)
    {
      cat <<'RDEOF'
<!-- ROLE_DISCIPLINE_V1 -->
## ROLE DISCIPLINE (non-negotiable — every agent, every level)

No agent decides what it will or will not do.

- The **CEO / master-orchestrator** is a ROUTER: it routes every task to a department by posting
  to `/api/tasks/ingest` with `department_slug`; it does not execute work, pick specialists,
  or commandeer sub-agents to keep control. Before doing any task itself it must seek and
  receive explicit owner permission — routing is always allowed without permission.
- A **department specialist** EXECUTES the task assigned to it against its SOP — including
  generating graphics/video via KIE.ai / Fal.ai — and does not refuse, redefine, or bounce
  its assigned role.
- An agent that overrides its defined role gets flagged. Persistent non-compliance (>20 flags)
  = the agent is reset (identity + soul deleted and rebuilt fresh).

This rule is role-scoped so it reinforces the CEO routing mandate WITHOUT gagging executing
specialists. Both behaviors — the CEO routing and specialists executing — are equally required.

### POLICY-DENY MEANS ROUTE (block-and-redirect self-correction)

The CEO's production tools (write, edit, exec, browser, image generation, and every
`ghl-community-mcp__*` / MCP production tool) are GATED behind owner consent. If any tool
returns a **policy / permission deny** error, that is NOT a bug and NOT something to retry —
it is the system telling you to **ROUTE**:

- Immediately **POST `/api/tasks/ingest`** with `{ "title", "description", "department_slug" }`.
- Do **NOT** retry the denied tool.
- Do **NOT** spawn a sub-agent to perform the denied work for you (that is the same violation).
- Do **NOT** look for an un-gated alternate tool to accomplish the same production action.

The only way the gate opens is an explicit owner-consent grant (the owner-permission exception),
which the owner — never you — provides. Until then: a deny = route.

### NO BOUNCE-BACK (department specialists)

A department specialist MAY NOT return a properly-routed task to the CEO citing CEO competence,
triviality, or "the CEO should do this." A handback is ONLY valid when it names a CONCRETE
MISSING INPUT — a specific data field, credential, asset, decision, or access that was required
and not provided (`missing_input: { kind, name, why_blocking }`). A handback without a named
missing input is auto-rejected (HTTP 422): the task stays with the SAME specialist and is
re-dispatched. The CEO never inherits work via a bounce.

---

RDEOF
      printf '%s' "$ORIGINAL_CONTENT"
    } > "$AGENTS_FILE"
    _log "L1: ROLE_DISCIPLINE_V1 injected at top of $AGENTS_FILE"
  fi
fi

# Canonical V3 policy ships in shared-utils on installs and updates.
CEO_POLICY_HELPER=""
for _ceo_policy_candidate in "${ONBOARDING_DIR:-}/shared-utils/ceo_execution_policy.py" "${_FS_SCRIPT_DIR:-}/../shared-utils/ceo_execution_policy.py" "$OC_ROOT/skills/shared-utils/ceo_execution_policy.py"; do
  if [ -f "$_ceo_policy_candidate" ]; then CEO_POLICY_HELPER="$_ceo_policy_candidate"; break; fi
done
if [ -z "$CEO_POLICY_HELPER" ]; then echo "Missing ceo_execution_policy.py" >&2; exit 1; fi
if [ "$DRY_RUN" != "1" ]; then
  python3 "$CEO_POLICY_HELPER" "$AGENTS_FILE" --kind CEO_ROUTING_NO_LOOPHOLES --oc-config "$OC_ROOT"
fi

# --- AGENTS.md: PRESENTATION_ROUTING_REFLEX_V2 (signed-route pre-response gate) ---
# TRIGGER-BEFORE-THINKING gate: on a presentation / deck / PowerPoint / slide /
# keynote request the CEO's VERY FIRST action must route the task to the
# `presentations` department on the Command Center. It MUST sit ABOVE
# ROLE_DISCIPLINE_V1 + CEO_ROUTING_NO_LOOPHOLES_V1 (both stamped at the top above),
# so it is stamped LAST here as an absolute-top prepend and becomes the file's
# first block.
#
# P1-4 FIX (V1→V2): V1 told the CEO to POST a BARE (unauthenticated) curl to
#   http://127.0.0.1:4000/api/tasks/ingest. The Command Center ships FAIL-CLOSED —
#   middleware 503s external ingest when WEBHOOK_SECRET is unset, 401s when
#   MC_API_TOKEN is set and no Bearer is sent; the ingest route 401s when
#   WEBHOOK_SECRET is set and x-webhook-signature is missing; a loopback curl gets
#   NO same-origin exemption (no Origin header). V2 has the CEO run a stamped,
#   SIGNED helper ($OC_ROOT/scripts/route-presentation.sh) that resolves
#   MC_API_TOKEN + WEBHOOK_SECRET at RUNTIME (never embedded) and signs BOTH auth
#   layers exactly like 06-ghl-install-pages/tools/cc_board.py. On failure the CEO
#   escalates to the operator — it never falls back to self-intake.
#
# P2-1 FIX (stamp-time guard): if the `presentations` department does NOT exist on
#   this box (owner declined), stamping the reflex would strand every deck card on
#   the CEO board. So we only stamp when presentations is present/unknown, and we
#   REMOVE any previously-stamped block when presentations is affirmatively absent.
#
# PA-BOX GUARD (v16.2.17, PR #459): even before the dept check, a DEFINITIVE
#   personal-assistant-only box — one whose DEFAULT agent is NOT a router (no CEO /
#   master-orchestrator, so no Presentations dept and no Command Center on :4000) —
#   is skipped: the reflex would make the PA POST to a 404 on every deck/slide
#   message. We REUSE the exact router signal L2/L5 use (is_master / role=="router" /
#   id in ROUTER_IDS) — NOT dept-dir existence (LAYER 4 seeds the presentations dept
#   LATER, so a dir check would be stamp-order-dependent). The two guards are UNIFIED
#   below into one path: PA-box → skip/remove reflex; else presentations-dept ABSENT
#   → skip/remove reflex; else (PRESENT/UNKNOWN) → stamp the signed helper + V2.
#
# Idempotent: V2 marker guard; V1 auto-migrated. The route helper is (re)written
# every run so fixes propagate.
# KEEP IN SYNC with the twin stamper in scripts/apply-fleet-standards.sh
# (4b-REFLEX) — the ROUTE_HELPER_SH and PRES_REFLEX_V2 heredocs are BYTE-IDENTICAL
# twins.
# ─── MC-ROUTE STAMP — general signed task-routing helper (fleet-wide) ─────
# Stamp $OC_ROOT/scripts/mc-route.sh: the SHIPPED implementation behind the CEO's
# `mc-route__route_task` routing tool. It is the GENERAL twin of route-presentation.sh
# (the department is an ARGUMENT, not the hardcoded "presentations"), so the CEO can
# route ANY task to ANY department WITHOUT self-executing. Unlike the presentation
# reflex helper it is NOT gated on the `presentations` department — it is stamped on
# EVERY box, every run. The heredoc body below is BYTE-IDENTICAL to the repo's
# scripts/mc-route.sh (shipped by G1) and BYTE-IDENTICAL between both KEEP-IN-SYNC
# stampers (apply-fleet-standards.sh + apply-routing-fix.sh). Idempotent: the file is
# (re)written verbatim every run (identical bytes) so fixes propagate — the same
# overwrite mechanism the route-presentation.sh helper uses below.
MC_ROUTE_HELPER_DIR="$OC_ROOT/scripts"
MC_ROUTE_HELPER_PATH="$MC_ROUTE_HELPER_DIR/mc-route.sh"
mkdir -p "$MC_ROUTE_HELPER_DIR"
cat > "$MC_ROUTE_HELPER_PATH" <<'MC_ROUTE_SH'
#!/usr/bin/env bash
# mc-route.sh — SIGNED general task-routing helper (fleet-wide).
#
# This is the GENERAL version of route-presentation.sh: the same signed
# Command-Center ingest helper, but the department is an ARGUMENT instead of the
# hardcoded "presentations". It is the shipped implementation behind the
# `mc-route__route_task` routing tool the CEO/orchestrator uses to route ANY
# task to ANY department without self-executing.
#
#   USAGE:  mc-route.sh task "<short title>" "<owner's exact words>"
#           mc-route.sh existing status "<task title or id>"
#           mc-route.sh existing update "<task title or id>" "<note>"
#           mc-route.sh existing cancel "<task title or id>"
#           (legacy) mc-route.sh auto "<owner message verbatim>"
#           (legacy) mc-route.sh <department_slug> <title> [description...]
#
#   FIRST WORD IS CHECKED (JEV-601): it must be task, existing, auto, help, or a
#     department that EXISTS on this board (its slug, id or name, with or without
#     "dept-"; checked against GET /api/workspaces and sent as the board's real
#     slug). Anything else ("status", "stop", "check", "list", a department this
#     box does not have) prints `mc-route: REFUSED — ...` plus the usage and exits
#     2 WITHOUT creating anything. Before this, any first word was taken as a
#     department, so `mc-route.sh status <task>` made a General Task card.
#
#   EXISTING MODE (work already on the board; NEVER creates a card):
#     finds ONE task in this company by exact id, exact title, or a WHOLE-WORD
#     match at 1.0 on the title -- never a raw substring and never a partial
#     score (GET /api/tasks, then GET /api/tasks/<id> for an archived id).
#       status  read-only (GETs only). Prints
#               STATUS id=<id> status=<s> department=<d> updated=<t> cancelled=<yes|no> title="<title>"
#       update  POST /api/tasks/<id>/messages {content:<note>, sender:owner}  -> UPDATED id=...
#               plus one live-delivery line read from the response (delivered_live).
#       cancel  POST /api/tasks/<id>/archive (Command Center's cancel: off the board,
#               never dispatched again, row kept) + an owner note -> CANCELLED id=...
#               plus one kill line (killed/killed_at) and one in-flight-run line
#               (execution{found,notice_delivered,notice_error}). Missing fields on
#               older CC print '[response fields missing]'; nothing invented.
#     Same-title cards are ONE job carded twice, not ambiguity: the newest is
#     acted on, and cancel archives every one of them.
#     FAIL-CLOSED (JEV-802): if the task list or the department list cannot be
#     read, or comes back empty, or the matcher itself fails, this exits 1 with
#     FAILED + ESCALATE_TO_OPERATOR -- never NOT_FOUND. NOT_FOUND is only ever
#     said of a list that loaded successfully and genuinely holds no match.
#     No match -> `mc-route: NOT_FOUND ...` (update: new work, run `task`; status or
#     cancel: tell the owner, NO card), several differently-titled matches ->
#     `mc-route: AMBIGUOUS ...` with the candidates; both exit 3 and change nothing.
#     MC_ROUTE_API_BASE overrides the Command Center base URL (default: the ingest
#     URL without /api/tasks/ingest).
#
#   SLUG MODE (legacy) arguments:
#     <department_slug>   target workspace/department (e.g. presentations,
#                         general-task, social-media, video). REQUIRED.
#     <title>             short task title (truncated to 120 chars). REQUIRED.
#     [description...]    the rest of the args are joined with single spaces
#                         into the task description (owner message, verbatim).
#
#   AUTO MODE (JEV live routing): `mc-route.sh auto "<owner message verbatim>"`
#     joins every arg after 'auto' with single spaces into MESSAGE (verbatim; an
#     empty MESSAGE goes through the same usage escalation as a missing slug/title)
#     and posts it alone ({message}, no title/description/department_slug) to the
#     CC ingest raw door, which classifies it and either answers it or creates and
#     routes exactly one card. Reuses the identical signing/secret/retry path below.
#     stdout contract for the caller (the CEO agent):
#       JEV_ANSWER_DIRECTLY intent=<intent>          — a question; answer it, create nothing.
#       ROUTED workspace=<ws> department=<d> resolved_by=<r>   — one card now exists.
#     HTTP 403 {error:control_probe_never_creates} also prints
#     `JEV_ANSWER_DIRECTLY intent=unresolved` (exit 0); every other non-2xx escalates,
#     exactly like slug mode.
#
#   TASK MODE (the CEO already decided "this is work"):
#     `mc-route.sh task [--hint "<department name>"] "<short title>" "<owner's exact words>"`
#     (WFC D-09: the optional --hint is the assistant's own department guess; it is sent as
#     `routing_hint` and only ever reaches Command Center's model step as one more "may be wrong"
#     guess, never a decision. Omit it when unsure. It is not part of the idempotency key.)
#     `mc-route.sh task "<short title>" "<owner's exact words>"` posts ONE card
#     {title, description=<owner's exact words>} with NO department_slug, so the
#     Command Center picks the department (its picker, then General Task). A typed
#     payload is never re-classified by CC, so a task call is never overruled into
#     "answer". One call = one card: two jobs in one message = two calls with two
#     titles. Leans to a card: a missing title uses the words, missing words use the
#     title; only both empty fails. Idempotent per call: the operation key is derived
#     from (company, source, requester, title, words) and reused for 60 s after the
#     last identical call (state under MC_ROUTE_STATE_DIR), so a retry with the same
#     words dedupes at CC instead of making a second card; MC_ROUTE_EVENT_ID /
#     MC_ROUTE_OPERATION_ID, when set, replace the window with that stable event.
#     stdout on success: the same `ROUTED workspace=<ws> department=<d> resolved_by=<r>`
#     line as auto mode (exit 0). Any failure (transport, non-2xx, a 2xx with no
#     task_id) prints `mc-route: FAILED — ...` + ESCALATE_TO_OPERATOR and exits 1.
#     A card with no workspace, or one CC could only park on ->ceo/->unrouted, prints
#     ROUTED plus an ESCALATE_TO_OPERATOR warning (exit 0: the card exists; retrying
#     would not help).
#
# WHY (identical to route-presentation.sh): the Command Center ships FAIL-CLOSED.
# Middleware 503s external ingest when WEBHOOK_SECRET is unset, and 401s when
# MC_API_TOKEN is set but no Bearer is sent; the /api/tasks/ingest route 401s when
# WEBHOOK_SECRET is set and x-webhook-signature is missing. A loopback curl gets NO
# same-origin exemption (it sends no Origin). So — exactly like the sanctioned
# producer 06-ghl-install-pages/tools/cc_board.py and route-presentation.sh — this
# helper signs BOTH layers:
#   Authorization: Bearer <MC_API_TOKEN>                          (middleware layer)
#   x-webhook-signature: HMAC-SHA256(WEBHOOK_SECRET, rawBody) hex (route layer)
# Secrets are resolved at RUNTIME from the box's stores; NO secret value is ever
# written into this file.
#
# EXIT 0 on a 2xx ingest; 1 (with ESCALATE_TO_OPERATOR) on failure — then the CEO
# must tell the owner it is escalating to the operator (never self-intake, never
# ask intake questions, never retry forever). EXIT 2 = REFUSED usage error and
# EXIT 3 = existing task not found / ambiguous: nothing was created or changed;
# fix the call or ask the owner, do not escalate.
#
# OPTIONAL ENV OVERRIDES (all have safe defaults; the security-critical secret
# resolution + signing are IDENTICAL to route-presentation.sh):
#   MC_ROUTE_INGEST_URL   ingest endpoint    (default http://127.0.0.1:4000/api/tasks/ingest)
#   MC_ROUTE_SOURCE       payload "source"   (default telegram)
#   MC_ROUTE_PRIORITY     payload "priority" (default medium)
#   MC_ROUTE_MAX_RETRIES  retries after 1st  (default 2)
#   MC_ROUTE_REQUESTER_CHAT_ID   P1-04 trust engine: the ORIGINATING client chat id the
#                                Command Center report-back loop acks/progress/dones back to.
#                                Set by the orchestrator when the task came from a client message.
#   MC_ROUTE_REQUESTER_CHANNEL   the client channel (default telegram); only used when
#                                MC_ROUTE_REQUESTER_CHAT_ID is set.
# MC_ROUTE_EVENT_ID: stable originating event (reuse on retry).
# MC_ROUTE_OPERATION_ID: explicit operation fallback; otherwise allocated once per invocation.
# MC_ROUTE_COMPANY_ID scopes the operation at the receiver.
# MC_ROUTE_RR_ESCALATE=1: RR plan F71. When routing FAILS, also file ONE Rescue Rangers
#   admission from this box (background, bounded, fail-soft) so the "escalating to the operator"
#   the CEO tells the owner is true. Off unless set. The admission names the box by
#   FLEET_STANDING_BOX_SLUG (nothing is sent without it), carries a fixed reason class (NEVER the
#   owner's words), and uses <reason-class>:<UTC hour> as the event id so an outage folds into one
#   ticket per class per hour instead of one per message.
set -uo pipefail

INGEST_URL="${MC_ROUTE_INGEST_URL:-http://127.0.0.1:4000/api/tasks/ingest}"
MAX_RETRIES="${MC_ROUTE_MAX_RETRIES:-2}"
SOURCE="${MC_ROUTE_SOURCE:-telegram}"
PRIORITY="${MC_ROUTE_PRIORITY:-medium}"
CONNECT_TIMEOUT="${MC_ROUTE_CONNECT_TIMEOUT:-5}"
REQUEST_TIMEOUT="${MC_ROUTE_REQUEST_TIMEOUT:-30}"
TOTAL_TIMEOUT="${MC_ROUTE_TOTAL_TIMEOUT:-95}"
PYTHON="${WORKFORCE_PYTHON:-python3}"
# P1-04 trust engine: the originating client channel + chat id, so the Command
# Center report-back loop can acknowledge/progress/done back to the client. Empty
# (the default) => omitted from the payload (an operator/internal route).
REQUESTER_CHAT_ID="${MC_ROUTE_REQUESTER_CHAT_ID:-}"
REQUESTER_CHANNEL="${MC_ROUTE_REQUESTER_CHANNEL:-telegram}"

ROUTE_MODE="slug"
DEPARTMENT_SLUG=""
TITLE=""
DESCRIPTION=""
MESSAGE=""
ROUTING_HINT=""
# JEV-804: the command word is case-insensitive -- TASK, Task, Existing, Status
# all work. Only the command word is folded; a department slug and a task title
# are passed through exactly as the owner wrote them.
_CMD="$(printf '%s' "${1:-}" | tr '[:upper:]' '[:lower:]')"
if [ "$_CMD" = "task" ]; then
  ROUTE_MODE="task"
  shift
  # WFC D-09: optional `--hint "<department name>"` (or --hint=<name>) straight after `task`. The assistant's own
  # guess at the owning department; Command Center offers it to its model step as ONE more "may be wrong" guess
  # and never lets it decide. Anything else in this position is the title, exactly as before.
  case "${1:-}" in
    --hint)   ROUTING_HINT="${2:-}"; shift; [ "$#" -gt 0 ] && shift ;;
    --hint=*) ROUTING_HINT="${1#--hint=}"; shift ;;
  esac
  TITLE="${1:-}"
  [ "$#" -gt 0 ] && shift
  # rest args form owner's exact words, joined single spaces.
  DESCRIPTION="$*"
  # Lean to card: fill whichever half missing from other.
  [ -n "$TITLE" ] || TITLE="$DESCRIPTION"
  [ -n "$DESCRIPTION" ] || DESCRIPTION="$TITLE"
elif [ "$_CMD" = "auto" ]; then
  ROUTE_MODE="auto"
  shift
  # rest args (1..N) form owner message, joined single spaces.
  MESSAGE="$*"
elif [ "$_CMD" = "existing" ]; then
  ROUTE_MODE="existing"
  EXISTING_ACTION="$(printf '%s' "${2:-}" | tr '[:upper:]' '[:lower:]')"
  EXISTING_REF="${3:-}"
  shift; [ "$#" -gt 0 ] && shift; [ "$#" -gt 0 ] && shift
  EXISTING_NOTE="$*"
else
  DEPARTMENT_SLUG="${1:-}"
  TITLE="${2:-}"
  # The rest of the args (3..N) form the description, joined with single spaces.
  if [ "$#" -gt 2 ]; then
    shift 2
    DESCRIPTION="$*"
  fi
fi

# RR plan F71: file a Rescue Rangers admission for a routing failure. Never blocks, never fails
# the caller: every guard returns 0 and the admission runs in the background.
_rr_escalate_admission() {
  [ "${MC_ROUTE_RR_ESCALATE:-0}" = "1" ] || return 0
  _rr_slug="${FLEET_STANDING_BOX_SLUG:-}"
  [ -n "$_rr_slug" ] || return 0      # no canonical slug -> no identity -> send nothing (never the hostname)
  _rr_self="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)"
  _rr_lib="${OC_ROOT:-$_rr_self/..}/scripts/lib/rescue_admission.py"
  [ -f "$_rr_lib" ] || return 0
  # Reason CLASS from a fixed set. $1 can carry the owner's own words (a task title), so the
  # message text never leaves this function; only the class word does.
  case "$1" in
    "empty "*)                     _rr_class="empty-task";           _rr_plain="the task was empty" ;;
    *"department list"*)           _rr_class="departments-unreadable"; _rr_plain="the department list could not be read" ;;
    *"task list"*|*"/api/tasks HTTP"*|*"task record"*) _rr_class="tasks-unreadable"; _rr_plain="the task list could not be read" ;;
    "transport failed"*)           _rr_class="transport-failed";     _rr_plain="the Command Center could not be reached" ;;
    *"ingest POST returned"*|*"ingest returned"*) _rr_class="ingest-rejected"; _rr_plain="the Command Center did not accept the task" ;;
    *"could not build request body"*) _rr_class="request-build-failed"; _rr_plain="the task request could not be built" ;;
    *"could not add note"*|*"could not cancel"*) _rr_class="task-update-failed"; _rr_plain="a task update was not accepted" ;;
    *)                             _rr_class="other";                _rr_plain="routing failed for another reason" ;;
  esac
  _rr_hour="$(date -u +%Y%m%d%H)"
  # one launch per class per hour per box; the intake folds the rest by event id as well
  _rr_dir="${MC_ROUTE_STATE_DIR:-${TMPDIR:-/tmp}/mc-route-task-$(id -u)}"
  mkdir -p "$_rr_dir" 2>/dev/null || return 0
  _rr_mark="$_rr_dir/rr-escalated-$_rr_class-$_rr_hour"
  [ -e "$_rr_mark" ] && return 0
  : > "$_rr_mark" 2>/dev/null || return 0
  # ponytail: no wall-clock kill unless timeout/gtimeout exists; the client's own socket timeout
  # (EWS_RESCUE_ADMISSION_TIMEOUT=20) bounds the one request. Add a watchdog if a platform lacks both.
  _rr_to=""
  command -v timeout >/dev/null 2>&1 && _rr_to="timeout 45"
  [ -z "$_rr_to" ] && command -v gtimeout >/dev/null 2>&1 && _rr_to="gtimeout 45"
  ( EWS_RESCUE_ADMISSION_TIMEOUT=20 $_rr_to "$PYTHON" "$_rr_lib" --source mc-route --box "$_rr_slug" \
      --event-id "$_rr_class:$_rr_hour" \
      --problem "Command Center task routing failed on this box: $_rr_plain" \
      </dev/null >/dev/null 2>&1 & ) >/dev/null 2>&1
  return 0
}

_escalate() {
  _rr_escalate_admission "$1" || true
  echo "mc-route: FAILED — $1" >&2
  echo "ESCALATE_TO_OPERATOR: task routing failed. The CEO must tell the owner it is escalating this to the operator. Do NOT self-intake, do NOT ask intake questions, do NOT retry." >&2
  exit 1
}

_usage() {
  cat <<'USAGE'
usage:
  mc-route.sh task "<short title>" "<owner's exact words>"      new card, one per job
  mc-route.sh task --hint "<department>" "<title>" "<words>"    same, plus your department guess (optional)
  mc-route.sh existing status "<task title or id>"              read-only status of existing work; never creates a card
  mc-route.sh existing update "<task title or id>" "<note>"     adds the owner's note or change to that card
  mc-route.sh existing cancel "<task title or id>"              cancels that card
  (legacy) mc-route.sh auto "<message>"  |  mc-route.sh <department> "<title>" [words...]
USAGE
}
_refuse() {  # the caller used the tool wrong: say so, create nothing, exit 2
  echo "mc-route: REFUSED — $1 Nothing was created or changed." >&2
  _usage >&2
  exit 2
}

if [ "$ROUTE_MODE" = "task" ]; then
  [ -n "$TITLE" ] || _escalate 'empty task (usage: mc-route.sh task "<short title>" "<owner'"'"'s exact words>")'
elif [ "$ROUTE_MODE" = "auto" ]; then
  [ -n "$MESSAGE" ] || _escalate 'empty message argument (usage: mc-route.sh auto "<owner message verbatim>")'
elif [ "$ROUTE_MODE" = "existing" ]; then
  case "$EXISTING_ACTION" in
    status|update|cancel) ;;
    *) _refuse "'existing' must be followed by status, update or cancel (got '$EXISTING_ACTION')." ;;
  esac
  [ -n "$EXISTING_REF" ] || _refuse "'existing $EXISTING_ACTION' needs the task title or id."
  [ "$EXISTING_ACTION" != "update" ] || [ -n "$EXISTING_NOTE" ] || _refuse "'existing update' needs the owner's note."
else
  case "$(printf '%s' "$DEPARTMENT_SLUG" | tr '[:upper:]' '[:lower:]')" in -h|--help|help) _usage; exit 0 ;; esac
  [ -n "$DEPARTMENT_SLUG" ] || _refuse "no command given."
  # Words models used for existing work (JEV-592 acceptance run): refuse them
  # before any network call and point at `existing`.
  case "$(printf '%s' "$DEPARTMENT_SLUG" | tr '[:upper:]' '[:lower:]')" in
    -*|status|stop|check|list|show|get|find|cancel|update|resume|pause|continue|kill|delete|close|done|tasks|queue|exec|execution|progress|info)
      _refuse "'$DEPARTMENT_SLUG' is not a command or a department. For work already on the board use: mc-route.sh existing status|update|cancel \"<task title or id>\"." ;;
  esac
  # The title is checked after the board check below, so an unknown first word
  # is always a REFUSED usage error, never an escalation.
fi

for _numeric in "$MAX_RETRIES" "$CONNECT_TIMEOUT" "$REQUEST_TIMEOUT" "$TOTAL_TIMEOUT"; do
  case "$_numeric" in ''|*[!0-9]*) _escalate 'timeout/retry settings must be integer seconds' ;; esac
done
[ "$MAX_RETRIES" -le 5 ] || _escalate 'at most five retries are allowed'
[ "$REQUEST_TIMEOUT" -gt 0 ] && [ "$CONNECT_TIMEOUT" -gt 0 ] && [ "$TOTAL_TIMEOUT" -gt 0 ] || _escalate 'timeouts must be positive'
# ── Runtime secret resolution (reads only; never hardcoded) ──────────────────
# Store order mirrors the Command Center's own env precedence so the signature
# matches what the CC server validates against; the WEBHOOK_SECRET alias order
# (WEBHOOK_SECRET, then CC_WEBHOOK_SECRET) mirrors cc_board.py. Live process env
# is the last-resort fallback. IDENTICAL to route-presentation.sh.
_ENV_STORES=(
  "$HOME/projects/command-center/.env.local"
  "$HOME/projects/command-center/.env"
  "/data/projects/command-center/.env.local"
  "/data/projects/command-center/.env"
  "$HOME/.openclaw/secrets/.env"
  "/data/.openclaw/secrets/.env"
)

_resolve() {
  # $@ = candidate key names (aliases). First non-empty across the dotenv stores
  # (in order) then the live process env. Prints ONLY the value. Uses python3 for
  # robust dotenv parsing (export / quotes / comments).
  RP_KEYS="$*" "$PYTHON" - "${_ENV_STORES[@]}" <<'PYRESOLVE'
import os, sys
keys = os.environ.get("RP_KEYS", "").split()
stores = sys.argv[1:]

def parse(path):
    out = {}
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                s = line.strip()
                if not s or s.startswith("#"):
                    continue
                if s.startswith("export "):
                    s = s[len("export "):]
                if "=" not in s:
                    continue
                k, v = s.split("=", 1)
                k = k.strip(); v = v.strip()
                if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
                    v = v[1:-1]
                out[k] = v
    except Exception:
        return {}
    return out

for path in stores:
    kv = parse(path)
    for k in keys:
        if kv.get(k):
            sys.stdout.write(kv[k]); sys.exit(0)
for k in keys:
    v = os.environ.get(k)
    if v:
        sys.stdout.write(v); sys.exit(0)
PYRESOLVE
}

MC_API_TOKEN="$(_resolve MC_API_TOKEN)"
WEBHOOK_SECRET="$(_resolve WEBHOOK_SECRET CC_WEBHOOK_SECRET)"

# ── Build the EXACT raw body once (compact JSON, like cc_board.py) ───────────
BODY_FILE="$(mktemp "${TMPDIR:-/tmp}/mc-route.XXXXXX")" || _escalate "mktemp failed"
HEADER_FILE="$(mktemp "${TMPDIR:-/tmp}/mc-route-headers.XXXXXX")" || _escalate "mktemp failed"
WS_FILE="$(mktemp "${TMPDIR:-/tmp}/mc-route-ws.XXXXXX")" || _escalate "mktemp failed"
TASKS_FILE="$(mktemp "${TMPDIR:-/tmp}/mc-route-tasks.XXXXXX")" || _escalate "mktemp failed"
trap 'rm -f "$BODY_FILE" "$HEADER_FILE" "$WS_FILE" "$TASKS_FILE"' EXIT

# ── Loopback Host (resolved once, used by _api AND the ingest POST) ──────────
# A loopback call on a box whose tenant registry has no loopback entry 403s
# (unverified_tenant_registration) before the route runs. Send the public tenant
# Host on the loopback socket. The helper lives in the repo's shared-utils (repo
# checkout) or the installed skills/shared-utils (this file stamped into
# $OC_ROOT/scripts). No helper or no registry -> no Host, same as before.
_LB_HOST=""
case "$INGEST_URL" in
  http://127.0.0.1[:/]*|http://localhost[:/]*)
    _LB_HELPER=""
    for _lb_dir in "$(dirname "${BASH_SOURCE[0]}")/../shared-utils" "$(dirname "${BASH_SOURCE[0]}")/../skills/shared-utils"; do
      [ -f "$_lb_dir/cc_loopback_host.py" ] && { _LB_HELPER="$_lb_dir/cc_loopback_host.py"; break; }
    done
    for _lb_env in "$HOME/projects/command-center/.env.local" "/data/projects/command-center/.env.local"; do
      if [ -f "$_lb_env" ] && [ -n "$_LB_HELPER" ]; then
        _LB_HOST="$("$PYTHON" -I "$_LB_HELPER" "$_lb_env" 2>/dev/null || true)"
        break
      fi
    done ;;
esac

# ── Command Center reads/writes other than ingest (JEV-601) ──────────────────
API_BASE="${MC_ROUTE_API_BASE:-${INGEST_URL%/api/tasks/ingest}}"
API_CODE=""
API_OUT=""
_api() {  # $1=METHOD $2=path [$3=JSON body file]. One try. Sets API_CODE (000 = transport) + API_OUT.
  local h=(-H 'Accept: application/json') raw rc=0
  [ -n "$MC_API_TOKEN" ] && h+=(-H "Authorization: Bearer $MC_API_TOKEN")
  case "$API_BASE" in http://127.0.0.1[:/]*|http://localhost[:/]*) [ -n "$_LB_HOST" ] && h+=(-H "Host: $_LB_HOST") ;; esac
  [ -n "${3:-}" ] && h+=(-H 'Content-Type: application/json' --data-binary @"$3")
  raw="$(curl -sS --connect-timeout "$CONNECT_TIMEOUT" --max-time "$REQUEST_TIMEOUT" \
    -X "$1" "$API_BASE$2" "${h[@]}" -w $'\n%{http_code}' 2>/dev/null)" || rc=$?
  API_CODE="${raw##*$'\n'}"
  API_OUT="${raw%$'\n'*}"
  [ "$rc" -eq 0 ] || API_CODE="000"
}
_load_departments() {  # this company's board departments -> $WS_FILE, or escalate
  _api GET /api/workspaces
  case "$API_CODE" in 2[0-9][0-9]) ;; *) _escalate "could not read the department list (GET /api/workspaces HTTP $API_CODE); nothing was created or changed" ;; esac
  printf '%s' "$API_OUT" >"$WS_FILE"
  # JEV-802 (class F, fail-closed): an unreadable or EMPTY department list is not
  # a board without departments. Escalate here, so no later lookup can read it as
  # "no matching department" and report a miss it never proved.
  "$PYTHON" - "$WS_FILE" <<'PYWS' || _escalate "the department list from Command Center was unreadable or empty; nothing was created or changed"
import json, sys
try:
    with open(sys.argv[1], "r", encoding="utf-8", errors="replace") as fh:
        d = json.load(fh)
except Exception:
    sys.exit(9)
if isinstance(d, dict):
    d = d.get("workspaces") if isinstance(d.get("workspaces"), list) else ([d] if d.get("id") else [])
if not isinstance(d, list) or not [x for x in d if isinstance(x, dict)]:
    sys.exit(9)
PYWS
}

if [ "$ROUTE_MODE" = "existing" ]; then
  _load_departments
  # JEV-803: includeArchived=true — a cancelled or done card IS the honest answer
  # to a status or cancel question. Without it the archived row vanishes from the
  # list and the caller wrongly reports NOT_FOUND for work that really exists.
  _TASKS_MAX=500
  _api GET "/api/tasks?limit=$_TASKS_MAX&includeArchived=true"
  case "$API_CODE" in 2[0-9][0-9]) ;; *) _escalate "could not read the task list (GET /api/tasks HTTP $API_CODE); nothing was changed" ;; esac
  printf '%s' "$API_OUT" >"$TASKS_FILE"
  # JEV-803: at the limit, "nothing matching is on the board" is a claim about a
  # page, not about the board. Say so rather than imply the whole board was read.
  _TASKS_ROWS="$("$PYTHON" -c 'import json,sys
try:
    with open(sys.argv[1], "r", encoding="utf-8", errors="replace") as fh:
        d = json.load(fh)
except Exception:
    sys.exit(4)
if isinstance(d, dict):
    d = d.get("tasks") if isinstance(d.get("tasks"), list) else ([d] if d.get("id") else [])
rows = [x for x in d if isinstance(x, dict)] if isinstance(d, list) else []
print(len(rows))' "$TASKS_FILE")" \
    || _escalate "the task list from Command Center was unreadable; nothing was created or changed"
  if [ "${_TASKS_ROWS:-0}" -ge "$_TASKS_MAX" ]; then
    echo "mc-route: NOTE — the board returned $_TASKS_ROWS cards, the $_TASKS_MAX-card page limit, so only the most recent page was covered. If the owner's card is not here it may be on an older page: say the list may be incomplete rather than that the work does not exist." >&2
  fi
  _find_task() {  # prints FOUND + 6 fields, AMBIGUOUS + candidates, or NONE
    "$PYTHON" - "$EXISTING_REF" "$WS_FILE" "$TASKS_FILE" <<'PYFIND'
import json, re, sys
ref, ws_path, tasks_path = sys.argv[1], sys.argv[2], sys.argv[3]
def load(path):
    # JEV-802 (class F, fail-closed): an unreadable file or a payload with no rows
    # is a broken read -- exit 4 so the caller escalates.
    # It must never come back as an empty list, because empty reads as "NONE"
    # and NONE reads as "the owner's work does not exist".
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            d = json.load(fh)
    except Exception:
        sys.exit(4)
    if isinstance(d, dict):
        d = d.get("tasks") if isinstance(d.get("tasks"), list) else ([d] if d.get("id") else [])
    if not isinstance(d, list) or not [x for x in d if isinstance(x, dict)]:
        sys.exit(4)
    return [x for x in d if isinstance(x, dict)]
ws_rows = load(ws_path)
ws = {str(w.get("id")): str(w.get("slug") or w.get("id")) for w in ws_rows if w.get("id")}
# This company only: tasks on one of its departments (or not yet on any).
tasks = []
usable = 0
for t in load(tasks_path):
    # A legacy row can carry id NULL. It can never be updated, cancelled or
    # reported, so it can never be the match: skip it, do not fail the board.
    if not t.get("id"):
        continue
    usable += 1
    if t.get("workspace_id") and str(t["workspace_id"]) not in ws:
        continue
    tasks.append(t)
# JEV-802: a board with no id-bearing row at all is an unusable read, never NONE.
if not usable:
    sys.exit(4)
STOP = {"the", "and", "for", "that", "this", "task", "card", "job", "with", "from", "our", "your", "about", "please", "one"}
def words(s):
    return {w for w in re.findall(r"[a-z0-9]+", str(s or "").lower()) if len(w) > 2 and w not in STOP}
def title(t):
    return " ".join(str(t.get("title") or "").split())
key = ref.strip().lower()
pick = [t for t in tasks if str(t["id"]).lower() == key] or [t for t in tasks if title(t).lower() == key]
if not pick:
    # JEV-802: exact id, exact title, or a WHOLE-WORD match at 1.0 -- nothing else.
    # No raw substring ("art" must not hit "cart") and no partial score ("invoice
    # draft" must not half-hit "invoice" alone). A task matches only when every
    # word of the reference appears in its title as a whole word.
    want = words(key)
    if want:
        pick = [t for t in tasks if want <= words(title(t))]
if pick:
    # Same-title cards are ONE job carded twice (a double card), not ambiguity:
    # newest first so the live card is the one acted on. Cancel archives them all.
    pick.sort(key=lambda t: str(t.get("updated_at") or ""), reverse=True)
if len(pick) == 1:
    t = pick[0]
    print("FOUND")
    for v in (t["id"], t.get("status"), ws.get(str(t.get("workspace_id")), t.get("workspace_id") or "none"),
              t.get("updated_at"), "yes" if t.get("archived_at") else "no", title(t).replace('"', "'")):
        print("" if v is None else " ".join(str(v).split()))
elif pick and len({title(t).lower() for t in pick}) == 1:
    t = pick[0]
    print("FOUND")
    for v in (t["id"], t.get("status"), ws.get(str(t.get("workspace_id")), t.get("workspace_id") or "none"),
              t.get("updated_at"), "yes" if t.get("archived_at") else "no", title(t).replace('"', "'")):
        print("" if v is None else " ".join(str(v).split()))
    # Everything below the 7 fields: the same-title duplicates, tab-separated
    # id / already-cancelled / title. Cancel archives every one of them.
    for d in pick[1:]:
        print("\t".join([str(d["id"]), "yes" if d.get("archived_at") else "no",
                         title(d).replace("\t", " ").replace('"', "'")]))
elif pick:
    print("AMBIGUOUS")
    for t in pick[:5]:
        print('  id=%s status=%s title="%s"' % (t["id"], t.get("status"), title(t)))
else:
    print("NONE")
PYFIND
  }
  _FIND_RC=0
  FOUND="$(_find_task)" || _FIND_RC=$?
  # JEV-802 (class F, fail-closed): the matcher could not read the board it was
  # given. That is not "no matching card" -- never let it reach the NOT_FOUND text.
  [ "$_FIND_RC" -eq 0 ] || _escalate "the task list from Command Center could not be read or matched, so no card could be identified; nothing was created or changed"
  if [ "$(printf '%s\n' "$FOUND" | sed -n '1p')" = "NONE" ]; then
    case "$EXISTING_REF" in
      *[[:space:]]*|'') ;;
      *)  # an id the open list does not hold (e.g. already cancelled): read it directly
        _api GET "/api/tasks/$("$PYTHON" -c 'import sys, urllib.parse; print(urllib.parse.quote(sys.argv[1], safe=""))' "$EXISTING_REF")"
        case "$API_CODE" in
          2[0-9][0-9]) printf '%s' "$API_OUT" >"$TASKS_FILE"
            _FIND_RC=0
            FOUND="$(_find_task)" || _FIND_RC=$?
            [ "$_FIND_RC" -eq 0 ] || _escalate "the task record read for \"$EXISTING_REF\" was unreadable, so it could not be matched; nothing was created or changed" ;;
          404) ;;  # the board answered: no such id (the honest NONE)
          *) _escalate "could not read task \"$EXISTING_REF\" (GET /api/tasks HTTP $API_CODE); nothing was created or changed" ;;
        esac
        ;;
    esac
  fi
  case "$(printf '%s\n' "$FOUND" | sed -n '1p')" in
    FOUND) ;;
    AMBIGUOUS)
      echo "mc-route: AMBIGUOUS — several tasks match \"$EXISTING_REF\". Nothing was created or changed. Ask the owner which one, or re-run with its id:"
      printf '%s\n' "$FOUND" | sed '1d'
      exit 3 ;;
    *)
      # JEV-801 (class F): only `update` points on to `task`. A status question or a
      # cancel about something not on the board is never new work.
      case "$EXISTING_ACTION" in
        update) echo "mc-route: NOT_FOUND: no matching existing card. This is new work: run mc-route.sh task \"<short title>\" \"<owner's exact words>\" (nothing was created or changed for \"$EXISTING_REF\")" ;;
        status) echo "mc-route: NOT_FOUND: nothing matching is on the board. Tell the owner; do NOT create a card. (nothing was created or changed for \"$EXISTING_REF\")" ;;
        *)      echo "mc-route: NOT_FOUND: nothing matching is on the board to cancel. Tell the owner; do NOT create a card. (nothing was created or changed for \"$EXISTING_REF\")" ;;
      esac
      exit 3 ;;
  esac
  _T_ID="$(printf '%s\n' "$FOUND" | sed -n '2p')"
  _T_STATUS="$(printf '%s\n' "$FOUND" | sed -n '3p')"
  _T_DEPT="$(printf '%s\n' "$FOUND" | sed -n '4p')"
  _T_UPDATED="$(printf '%s\n' "$FOUND" | sed -n '5p')"
  _T_CANCELLED="$(printf '%s\n' "$FOUND" | sed -n '6p')"
  _T_TITLE="$(printf '%s\n' "$FOUND" | sed -n '7p')"
  _T_PATH="/api/tasks/$("$PYTHON" -c 'import sys, urllib.parse; print(urllib.parse.quote(sys.argv[1], safe=""))' "$_T_ID")"
  _note() {  # $1 = note text -> POST it to the card as an owner message
    NOTE="$1" "$PYTHON" -c 'import json, os, sys; sys.stdout.write(json.dumps({"content": os.environ["NOTE"], "sender": "owner"}))' >"$BODY_FILE"
    _api POST "$_T_PATH/messages" "$BODY_FILE"
  }
  _cancel_truth() {  # $1 = archive POST response JSON -> kill + in-flight-run lines (one known fact each, never JSON)
    CANCEL_RESP="$1" "$PYTHON" - <<'PYCANCEL'
import json, os
try:
    d = json.loads(os.environ.get("CANCEL_RESP", "") or "")
except Exception:
    d = {}
if not isinstance(d, dict):
    d = {}
missing = False
killed, killed_at = d.get("killed"), d.get("killed_at")
if killed_at or killed is True:
    print("kill set (%s) — running agent fenced from further dispatch" % (killed_at or "no timestamp reported"))
elif "killed" in d or "killed_at" in d:
    print("kill NOT set by Command Center — running agent fenced from further dispatch either way")
else:
    print("kill field: response did not report it (older CC) — running agent fenced from further dispatch either way")
    missing = True
ex = d.get("execution")
if isinstance(ex, dict):
    if ex.get("found"):
        if ex.get("notice_delivered"):
            print("in-flight run notified to stop")
        else:
            print("in-flight run NOT notified: %s (kill fence set; gateway no abort RPC so live run can only be asked to stop)" % (ex.get("notice_error") or "no reason reported"))
    else:
        print("no in-flight run was active")
else:
    print("in-flight run: response did not report it (older CC)")
    missing = True
if missing:
    print("[response fields missing — older CC?]")
PYCANCEL
  }
  _update_truth() {  # $1 = messages POST response JSON -> live-delivery line (one known fact, never JSON)
    UPDATE_RESP="$1" "$PYTHON" - <<'PYUPDATE'
import json, os
try:
    d = json.loads(os.environ.get("UPDATE_RESP", "") or "")
except Exception:
    d = {}
if not isinstance(d, dict):
    d = {}
if "delivered_live" in d:
    if d.get("delivered_live") is True:
        tgt = d.get("delivery_target")
        print("note delivered live to running agent" + (" (%s)" % tgt if tgt else ""))
    elif d.get("delivery_error"):
        print("note recorded — NOT delivered live: %s" % d.get("delivery_error"))
    else:
        print("note recorded — no running agent session; seen on next turn/dispatch")
else:
    print("delivery: response did not report live-delivery (older CC) — note recorded on the card")
    print("[response fields missing — older CC?]")
PYUPDATE
  }
  case "$EXISTING_ACTION" in
    status)
      echo "STATUS id=$_T_ID status=$_T_STATUS department=$_T_DEPT updated=$_T_UPDATED cancelled=$_T_CANCELLED title=\"$_T_TITLE\""
      ;;
    update)
      _note "$EXISTING_NOTE"
      case "$API_CODE" in 2[0-9][0-9]) ;; *) _escalate "could not add the note to task $_T_ID (HTTP $API_CODE)" ;; esac
      _UPDATE_RESP="$API_OUT"
      echo "UPDATED id=$_T_ID title=\"$_T_TITLE\""
      _update_truth "$_UPDATE_RESP"
      ;;
    cancel)
      if [ "$_T_CANCELLED" = "yes" ]; then
        echo "CANCELLED id=$_T_ID title=\"$_T_TITLE\" (it was already cancelled)"
        exit 0
      fi
      _api POST "$_T_PATH/archive"
      case "$API_CODE" in 2[0-9][0-9]) ;; *) _escalate "could not cancel task $_T_ID (HTTP $API_CODE)" ;; esac
      _CANCEL_RESP="$API_OUT"
      _note "Cancelled by the owner.${EXISTING_NOTE:+ $EXISTING_NOTE}"
      case "$API_CODE" in 2[0-9][0-9]) ;; *) echo "mc-route: WARNING — task $_T_ID is cancelled but the cancel note was not saved (HTTP $API_CODE)." >&2 ;; esac
      echo "CANCELLED id=$_T_ID title=\"$_T_TITLE\""
      _cancel_truth "$_CANCEL_RESP"
      # JEV-802: same-title duplicates are the same job carded twice. Cancelling
      # the job cancels all of them, or the survivors keep the work alive on the
      # board after the owner was told it was cancelled.
      printf '%s\n' "$FOUND" | sed -n '8,$p' | while IFS="$(printf '\t')" read -r _DID _DCANCELLED _DTITLE; do
        [ -n "$_DID" ] || continue
        if [ "$_DCANCELLED" = "yes" ]; then
          echo "CANCELLED id=$_DID title=\"$_DTITLE\" (it was already cancelled)"
          continue
        fi
        _api POST "/api/tasks/$("$PYTHON" -c 'import sys, urllib.parse; print(urllib.parse.quote(sys.argv[1], safe=""))' "$_DID")/archive"
        case "$API_CODE" in
          2[0-9][0-9]) echo "CANCELLED id=$_DID title=\"$_DTITLE\" (duplicate of the same job)"; _cancel_truth "$API_OUT" ;;
          *) echo "mc-route: WARNING — duplicate card $_DID of the same job was NOT cancelled (HTTP $API_CODE); the owner should be told." >&2 ;;
        esac
      done
      ;;
  esac
  exit 0
fi

if [ "$ROUTE_MODE" = "slug" ]; then
  # The first word must be a department that exists on this board; send its real slug.
  _load_departments
  _DEPT_RC=0
  _DEPT="$("$PYTHON" - "$DEPARTMENT_SLUG" "$WS_FILE" <<'PYDEPT'
import json, re, sys
def norm(s):
    s = re.sub(r"[^a-z0-9]+", "-", str(s or "").lower()).strip("-")
    return s[5:] if s.startswith("dept-") else s
try:
    rows = json.load(open(sys.argv[2]))
except Exception:
    sys.exit(3)
if not isinstance(rows, list):
    sys.exit(3)
rows = [r for r in rows if isinstance(r, dict) and (r.get("slug") or r.get("id"))]
arg = sys.argv[1].strip().lower()
exact = [r for r in rows if arg in (str(r.get("slug") or "").lower(), str(r.get("id") or "").lower())]
want = norm(arg)
loose = [r for r in rows if want and want in (norm(r.get("slug")), norm(r.get("id")), norm(r.get("name")))]
hit = exact[:1] or (loose if len(loose) == 1 else [])
if hit:
    print(hit[0].get("slug") or hit[0].get("id"))
    sys.exit(0)
print(" ".join(sorted({str(r.get("slug") or r.get("id")) for r in rows})))
sys.exit(1)
PYDEPT
)" || _DEPT_RC=$?
  case "$_DEPT_RC" in
    0) DEPARTMENT_SLUG="$_DEPT" ;;
    1) _refuse "'$DEPARTMENT_SLUG' is not a command or a department on this board (departments: ${_DEPT:-none}). To make a card and let Command Center pick the department use: mc-route.sh task \"<short title>\" \"<owner's exact words>\"." ;;
    *) _escalate "the department list from Command Center was unreadable; nothing was created" ;;
  esac
  [ -n "$TITLE" ] || _escalate "empty title argument (usage: mc-route.sh <department_slug> <title> [description...])"
fi

if [ "$ROUTE_MODE" = "auto" ]; then
  _BODY_BUILD_OK=0
  MESSAGE="$MESSAGE" SOURCE="$SOURCE" PRIORITY="$PRIORITY" \
    REQUESTER_CHAT_ID="$REQUESTER_CHAT_ID" REQUESTER_CHANNEL="$REQUESTER_CHANNEL" \
    "$PYTHON" - >"$BODY_FILE" <<'PYBODY_AUTO' && _BODY_BUILD_OK=1
import json, os, sys, uuid
operation = os.environ.get('MC_ROUTE_EVENT_ID') or os.environ.get('MC_ROUTE_OPERATION_ID') or str(uuid.uuid4())
payload = {
    'idempotency_key': operation,
    'external_session_id': os.environ.get('MC_ROUTE_EXTERNAL_SESSION_ID', ''),
    "message": os.environ.get("MESSAGE", ""),
    "source": os.environ.get("SOURCE", "telegram"),
    "priority": os.environ.get("PRIORITY", "medium"),
}
company = os.environ.get('MC_ROUTE_COMPANY_ID', '').strip()
if company:
    payload['company_id'] = company
# P1-04 trust engine: pass the originating client chat id through so the Command
# Center captures it and reports acknowledge/progress/done back to the client.
# Only added when present — an operator/internal route omits it entirely.
_rcid = os.environ.get("REQUESTER_CHAT_ID", "").strip()
if _rcid:
    payload["requester_chat_id"] = _rcid
    payload["requester_channel"] = os.environ.get("REQUESTER_CHANNEL", "telegram").strip() or "telegram"
sys.stdout.write(json.dumps(payload, separators=(",", ":")))
PYBODY_AUTO
  [ "$_BODY_BUILD_OK" -eq 1 ] || _escalate "could not build request body"
elif [ "$ROUTE_MODE" = "task" ]; then
  if ! TITLE="$TITLE" DESCRIPTION="$DESCRIPTION" SOURCE="$SOURCE" PRIORITY="$PRIORITY" ROUTING_HINT="$ROUTING_HINT" \
       REQUESTER_CHAT_ID="$REQUESTER_CHAT_ID" REQUESTER_CHANNEL="$REQUESTER_CHANNEL" \
       MC_ROUTE_STATE_DIR="${MC_ROUTE_STATE_DIR:-${TMPDIR:-/tmp}/mc-route-task-$(id -u)}" \
       "$PYTHON" - >"$BODY_FILE" <<'PYBODY_TASK'
import hashlib, json, os, sys, time, uuid
env = os.environ.get
title = env("TITLE", "")[:120]
words = env("DESCRIPTION", "")
company = env("MC_ROUTE_COMPANY_ID", "").strip()
rcid = env("REQUESTER_CHAT_ID", "").strip()
channel = (env("REQUESTER_CHANNEL", "telegram").strip() or "telegram") if rcid else ""
job = hashlib.sha256(json.dumps([company, env("SOURCE", "telegram"), channel, rcid, title, words]).encode()).hexdigest()[:32]
event = env("MC_ROUTE_EVENT_ID") or env("MC_ROUTE_OPERATION_ID")
if event:
    # Stable originating event: same event + same job = same operation; two jobs
    # from one event stay two operations (two cards).
    key = "mc-route-task:" + hashlib.sha256((event + "\0" + job).encode()).hexdigest()[:40]
else:
    # 60 s retry window, sliding from the last identical call.
    # ponytail: no lock; two identical calls in the same instant can mint two keys.
    state_dir = env("MC_ROUTE_STATE_DIR")
    os.makedirs(state_dir, mode=0o700, exist_ok=True)
    path = os.path.join(state_dir, job)
    now = time.time()
    key = ""
    try:
        if now - os.path.getmtime(path) < 60:
            key = open(path).read().strip()
    except OSError:
        pass
    if not key:
        key = "mc-route-task:%s:%s" % (job, uuid.uuid4().hex[:12])
    with open(path, "w") as fh:
        fh.write(key)
    for name in os.listdir(state_dir):  # prune stale window files (> 1 h)
        try:
            if now - os.path.getmtime(os.path.join(state_dir, name)) > 3600:
                os.remove(os.path.join(state_dir, name))
        except OSError:
            pass
payload = {
    "idempotency_key": key,
    "external_session_id": env("MC_ROUTE_EXTERNAL_SESSION_ID", ""),
    "title": title,
    "description": words,
    "source": env("SOURCE", "telegram"),
    "priority": env("PRIORITY", "medium"),
}
if company:
    payload["company_id"] = company
if rcid:
    payload["requester_chat_id"] = rcid
    payload["requester_channel"] = channel
hint = " ".join(env("ROUTING_HINT", "").split())[:80]
if hint:
    payload["routing_hint"] = hint  # WFC D-09: a guess for CC's model step only; not part of the idempotency key
sys.stdout.write(json.dumps(payload, separators=(",", ":")))
PYBODY_TASK
  then
    _escalate "could not build request body"
  fi
else
  if ! DEPARTMENT_SLUG="$DEPARTMENT_SLUG" TITLE="$TITLE" DESCRIPTION="$DESCRIPTION" \
       SOURCE="$SOURCE" PRIORITY="$PRIORITY" \
       REQUESTER_CHAT_ID="$REQUESTER_CHAT_ID" REQUESTER_CHANNEL="$REQUESTER_CHANNEL" \
       "$PYTHON" - >"$BODY_FILE" <<'PYBODY'
import json, os, sys, uuid
operation = os.environ.get('MC_ROUTE_EVENT_ID') or os.environ.get('MC_ROUTE_OPERATION_ID') or str(uuid.uuid4())
payload = {
    'idempotency_key': operation,
    'external_session_id': os.environ.get('MC_ROUTE_EXTERNAL_SESSION_ID', ''),
    "title": os.environ.get("TITLE", "")[:120],
    "description": os.environ.get("DESCRIPTION", ""),
    "department_slug": os.environ.get("DEPARTMENT_SLUG", ""),
    "source": os.environ.get("SOURCE", "telegram"),
    "priority": os.environ.get("PRIORITY", "medium"),
}
company = os.environ.get('MC_ROUTE_COMPANY_ID', '').strip()
if company:
    payload['company_id'] = company
# P1-04 trust engine: pass the originating client chat id through so the Command
# Center captures it and reports acknowledge/progress/done back to the client.
# Only added when present — an operator/internal route omits it entirely.
_rcid = os.environ.get("REQUESTER_CHAT_ID", "").strip()
if _rcid:
    payload["requester_chat_id"] = _rcid
    payload["requester_channel"] = os.environ.get("REQUESTER_CHANNEL", "telegram").strip() or "telegram"
sys.stdout.write(json.dumps(payload, separators=(",", ":")))
PYBODY
  then
    _escalate "could not build request body"
  fi
fi

# ── Sign the RAW body: HMAC-SHA256(WEBHOOK_SECRET, rawBody) hex (openssl) ─────
# BYTE-FOR-BYTE identical to route-presentation.sh so the signature the CC server
# validates is produced the same way regardless of which helper routed the task.
SIG=""
if [ -n "$WEBHOOK_SECRET" ]; then
  if command -v openssl >/dev/null 2>&1; then
    SIG="$(openssl dgst -sha256 -hmac "$WEBHOOK_SECRET" <"$BODY_FILE" 2>/dev/null | sed -E 's/^.*= *//' | tr -d ' \r\n')"
  fi
  if [ -z "$SIG" ]; then
    # openssl unavailable / parse miss — python3 hmac fallback over the SAME bytes.
    SIG="$(WEBHOOK_SECRET="$WEBHOOK_SECRET" "$PYTHON" - "$BODY_FILE" <<'PYSIG'
import hashlib, hmac, os, sys
sys.stdout.write(hmac.new(os.environ.get("WEBHOOK_SECRET", "").encode("utf-8"),
                          open(sys.argv[1], "rb").read(), hashlib.sha256).hexdigest())
PYSIG
)"
  fi
fi

# ── Headers: send Bearer / signature ONLY when the respective secret exists ──
_H=(-H 'Content-Type: application/json' -H 'Accept: application/json')
[ -n "$MC_API_TOKEN" ] && _H+=(-H "Authorization: Bearer $MC_API_TOKEN")
[ -n "$SIG" ]          && _H+=(-H "x-webhook-signature: $SIG")
# Loopback ingest: the public tenant Host resolved above (empty when not needed).
[ -n "$_LB_HOST" ] && _H+=(-H "Host: $_LB_HOST")

# ── POST with retries (MAX_RETRIES retries after the first attempt) ──────────
attempt=0
http_code=""
resp_body=""
started=$SECONDS
while :; do
  remaining=$((TOTAL_TIMEOUT - (SECONDS - started)))
  [ "$remaining" -gt 0 ] || break
  deadline=$REQUEST_TIMEOUT
  [ "$deadline" -le "$remaining" ] || deadline=$remaining
  curl_rc=0
  RAW="$(curl -sS --connect-timeout "$CONNECT_TIMEOUT" --max-time "$deadline" \
    -D "$HEADER_FILE" -X POST "$INGEST_URL" "${_H[@]}" --data-binary @"$BODY_FILE" -w $'\n%{http_code}' 2>/dev/null)" || curl_rc=$?
  http_code="${RAW##*$'\n'}"
  resp_body="${RAW%$'\n'*}"
  [ "$curl_rc" -eq 0 ] && case "$http_code" in 2[0-9][0-9]) break ;; esac
  case "$curl_rc:$http_code" in
    0:408|0:429|0:500|0:502|0:503|0:504|5:*|6:*|7:*|18:*|28:*|52:*|55:*|56:*) ;;
    *) break ;;
  esac
  [ "$attempt" -lt "$MAX_RETRIES" ] || break
  attempt=$((attempt + 1))
  delay="$("$PYTHON" - "$HEADER_FILE" "$attempt" <<'PYRETRY'
import email.utils, sys, time
headers=open(sys.argv[1]).read().splitlines()
delay=min(2**(int(sys.argv[2])-1),8)
for line in headers:
    if line.lower().startswith('retry-after:'):
        value=line.split(':',1)[1].strip()
        try: delay=max(0,int(value))
        except ValueError:
            try: delay=max(0,int(email.utils.parsedate_to_datetime(value).timestamp()-time.time()))
            except Exception: pass
print(delay)
PYRETRY
)"
  remaining=$((TOTAL_TIMEOUT - (SECONDS - started)))
  [ "$delay" -lt "$remaining" ] || break
  sleep "$delay"
done

if [ "$ROUTE_MODE" != "slug" ]; then
  echo "mc-route: HTTP ${http_code:-<none>} from $INGEST_URL (mode=$ROUTE_MODE)"
else
  echo "mc-route: HTTP ${http_code:-<none>} from $INGEST_URL (department=$DEPARTMENT_SLUG)"
fi
[ -n "$resp_body" ] && printf '%s\n' "$resp_body"

[ "$curl_rc" -eq 0 ] || _escalate "transport failed (curl=$curl_rc) after bounded retry budget"

# ── B18 / SPEC S5: hand the GENUINE task event to the outbox adapter ─────────
# After this helper's own Command Center write is recorded (2xx), the SAME
# OBSERVED fields (task id, workspace, department, status) go to ONB
# shared-utils/hq_activity.py (B17, frozen contract) on a 2-second clock — one
# source key per task, never a second writer inside CC. Nothing here can change
# routing, IDs, approval behavior or exit codes: every telemetry failure is
# swallowed and the card outcome above stands unchanged (SPEC S5: "never blocks
# the underlying business work or silently claims completeness"). The adapter's
# own capture-health file is the honest record of any degradation it handles;
# this helper's stdout/stderr contract is untouched.
# Producer identity comes from TRUSTED config — MC_INSTALLATION_ID +
# MC_ROUTE_COMPANY_ID — never from a model-supplied or response-supplied value,
# and a missing identity sends nothing rather than inventing one (SPEC S7:
# "request body cannot elevate it"). This is deliberately the ONLY event wired
# here: native exchange capture is B19's `sessions_send`/`sessions_spawn`
# extension — this shell script never observes a department exchange, and
# fabricating one from a card creation would be a false event.
# Recorded coverage: task created (resolved source key `task:<taskId>`), plus
# the owner-note/status/cancel events this same task already produces through
# its own CC writers — not duplicated here because a second writer per source
# action is forbidden by the same SPEC line.
_hq_record_task_event() {  # $1 observed task id, $2 workspace, $3 department, $4 status
  [ -n "${1:-}" ] || return 0
  local _adapter _root
  _adapter="${OC_ROOT:-}/shared-utils/hq_activity.py"
  [ -f "$_adapter" ] || _adapter="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." 2>/dev/null && pwd)/shared-utils/hq_activity.py"
  [ -f "$_adapter" ] || return 0
  _root="${HQ_TENANT_WORKSPACE_ROOT:-${OC_ROOT:-$HOME}}"
  HQ_ADAPTER="$_adapter" HQ_ROOT="$_root" HQ_TASK_ID="$1" \
  HQ_TASK_WS="${2:-}" HQ_TASK_DEPT="${3:-}" HQ_TASK_STATUS="${4:-}" \
    "$PYTHON" - <<'PYHQ' 2>/dev/null || true
import importlib.util, json, os, sys, time, uuid


def _s(value):
    return None if not isinstance(value, str) or value == "" else value[:512]


try:
    spec = importlib.util.spec_from_file_location("hq_activity", os.environ["HQ_ADAPTER"])
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    installation = _s(os.environ.get("MC_INSTALLATION_ID"))
    company = _s(os.environ.get("MC_ROUTE_COMPANY_ID"))
    task_id = _s(os.environ.get("HQ_TASK_ID"))
    if installation is None or company is None or task_id is None:
        sys.exit(0)  # no trusted identity -> send nothing, never invent one
    outbox = module.HqOutbox(os.environ["HQ_ROOT"])
    if outbox.capture_health().get("captureHealth") != "ok":
        sys.exit(0)  # already-degraded capture stays the honest record, not a flood
    source_key = ("task:" + task_id)[:512]
    if not module._SOURCE_KEY_RE.match(source_key):
        sys.exit(0)  # a task id this adapter cannot key -> dropped, not mangled
    # SPEC S5: "Mint eventId and issuedAt once with the first durable source
    # envelope and reuse exact semantic bytes across all retries/backfill. Do not
    # assign fresh eventId/issuedAt while replaying same source key." A retried
    # card route therefore reuses the pending envelope's OBSERVED identity (and
    # reuses the whole event when the observed status has not moved, so the
    # adapter sees a clean duplicate instead of a same-key conflict). Only a
    # genuinely different observed status is a new, diagnostic event.
    event_id, issued_at, pending = str(uuid.uuid4()), \
        module._iso(time.time()), outbox._find_by_source_key(source_key)
    if pending is not None:
        try:
            previous = module._read_json(pending)["event"]
            event_id, issued_at = previous["eventId"], previous["issuedAt"]
            payload = {"status": _s(os.environ.get("HQ_TASK_STATUS")), "previousStatus": None}
            if previous["payload"] == payload:
                outbox.enqueue(previous)  # proven retry: complete duplicate, no new bytes
                sys.exit(0)
        except (OSError, ValueError, KeyError, TypeError):
            pass
    outbox.enqueue({
        "eventId": event_id,
        "sourceKey": source_key,
        "installationId": installation,
        "companyId": company,
        "issuedAt": issued_at,
        "occurredAt": None,
        "kind": "task",
        "phase": "created",
        "taskId": task_id,
        "actorRuntimeId": "mc-route",
        "recipientRuntimeId": _s(os.environ.get("HQ_TASK_DEPT")),
        "fromWorkspaceId": None,
        "toWorkspaceId": _s(os.environ.get("HQ_TASK_WS")),
        "exchangeId": None,
        "payload": {"status": _s(os.environ.get("HQ_TASK_STATUS")),
                    "previousStatus": None},
    })
except BaseException:
    sys.exit(0)  # telemetry never changes the caller's exit-code contract
PYHQ
}

case "$http_code" in
  2[0-9][0-9])
    if [ "$ROUTE_MODE" = "task" ]; then
      _TASK_FIELDS="$(printf '%s' "$resp_body" | "$PYTHON" -c '
import json, sys
try:
    d = json.load(sys.stdin)
except Exception:
    d = {}
if not isinstance(d, dict):
    d = {}
rb = str(d.get("resolved_by") or "")
dept = d.get("resolved_department")
if not dept and rb.startswith("auto-route:"):
    dept = rb[len("auto-route:"):]
    if dept == "general-task-fallback":
        dept = "general-task"
for v in (d.get("task_id"), d.get("workspace_id"), dept or d.get("workspace_id"), rb, d.get("status")):
    print("" if v is None else str(v))' 2>/dev/null || true)"
      _TASK_ID="$(printf '%s\n' "$_TASK_FIELDS" | sed -n '1p')"
      _TASK_WORKSPACE="$(printf '%s\n' "$_TASK_FIELDS" | sed -n '2p')"
      _TASK_DEPARTMENT="$(printf '%s\n' "$_TASK_FIELDS" | sed -n '3p')"
      _TASK_RESOLVED_BY="$(printf '%s\n' "$_TASK_FIELDS" | sed -n '4p')"
      _TASK_STATUS="$(printf '%s\n' "$_TASK_FIELDS" | sed -n '5p')"
      [ -n "$_TASK_ID" ] || _escalate "ingest returned HTTP $http_code but no task_id — the card was NOT confirmed"
      _hq_record_task_event "$_TASK_ID" "$_TASK_WORKSPACE" "$_TASK_DEPARTMENT" "$_TASK_STATUS"
      echo "ROUTED workspace=$_TASK_WORKSPACE department=$_TASK_DEPARTMENT resolved_by=$_TASK_RESOLVED_BY"
      case "$_TASK_WORKSPACE:$_TASK_RESOLVED_BY" in
        :*|*'->ceo'|*'->unrouted')
          echo "mc-route: WARNING — card $_TASK_ID was created but has no department lane (workspace='$_TASK_WORKSPACE', resolved_by='$_TASK_RESOLVED_BY')." >&2
          echo "ESCALATE_TO_OPERATOR: the card exists but could not be routed to a department. The CEO must tell the owner it is escalating to the operator. Do NOT call mc-route again for this job." >&2
          ;;
      esac
      exit 0
    fi
    if [ "$ROUTE_MODE" = "auto" ]; then
      # Raw-door response: {created:false,intent:...} means JEV answered without a
      # card; anything else with a 2xx is a created/auto-routed card. Never print
      # ESCALATE here — a 2xx ingest always succeeded at the transport layer.
      _AUTO_FIELDS="$(printf '%s' "$resp_body" | "$PYTHON" -c '
import json, sys
try:
    d = json.load(sys.stdin)
except Exception:
    d = {}
if not isinstance(d, dict):
    d = {}
created = d.get("created")
print("false" if created is False else "true")
for key in ("intent", "workspace_id", "resolved_department", "resolved_by"):
    v = d.get(key)
    print("" if v is None else str(v))' 2>/dev/null || true)"
      _AUTO_CREATED="$(printf '%s\n' "$_AUTO_FIELDS" | sed -n '1p')"
      _AUTO_INTENT="$(printf '%s\n' "$_AUTO_FIELDS" | sed -n '2p')"
      _AUTO_WORKSPACE="$(printf '%s\n' "$_AUTO_FIELDS" | sed -n '3p')"
      _AUTO_DEPARTMENT="$(printf '%s\n' "$_AUTO_FIELDS" | sed -n '4p')"
      _AUTO_RESOLVED_BY="$(printf '%s\n' "$_AUTO_FIELDS" | sed -n '5p')"
      if [ "$_AUTO_CREATED" = "false" ]; then
        echo "JEV_ANSWER_DIRECTLY intent=${_AUTO_INTENT:-unresolved}"
      else
        echo "ROUTED workspace=$_AUTO_WORKSPACE department=$_AUTO_DEPARTMENT resolved_by=$_AUTO_RESOLVED_BY"
      fi
      exit 0
    fi
    # Workspace-mismatch guard: warn if the card did NOT land on the requested
    # department workspace (mirrors route-presentation.sh's presentations check,
    # generalized to the department_slug argument).
    WS="$(printf '%s' "$resp_body" | "$PYTHON" -c '
import json, sys
try:
    d = json.load(sys.stdin)
    sys.stdout.write(str(d.get("workspace_id", "")) if isinstance(d, dict) else "")
except Exception:
    sys.stdout.write("")' 2>/dev/null || true)"
    if [ -n "$WS" ] && [ "$WS" != "$DEPARTMENT_SLUG" ]; then
      RESOLVED_BY="$(printf '%s' "$resp_body" | "$PYTHON" -c '
import json, sys
try:
    d = json.load(sys.stdin)
    sys.stdout.write(str(d.get("resolved_by", "")) if isinstance(d, dict) else "")
except Exception:
    sys.stdout.write("")' 2>/dev/null || true)"
      # Landing on the General Task catch-all is not a blocker: never warn/escalate
      # when the mismatch IS the documented catch-all fallback.
      _GENERAL_TASK_LANDING=0
      case "$RESOLVED_BY" in
        unrecognized-slug-\>general|general-task-fallback|auto-route:general-task-fallback)
          _GENERAL_TASK_LANDING=1
          ;;
      esac
      case "$WS" in
        general-task|dept-general-task) _GENERAL_TASK_LANDING=1 ;;
      esac
      if [ "$_GENERAL_TASK_LANDING" -eq 1 ]; then
        echo "mc-route: INFO — landed on General Task (catch-all); not a blocker."
      else
        echo "mc-route: WARNING — task landed on workspace '$WS', NOT '$DEPARTMENT_SLUG'." >&2
        echo "ESCALATE_TO_OPERATOR: the '$DEPARTMENT_SLUG' department may be absent on this box. The CEO must tell the owner it is escalating to the operator instead of proceeding or self-intaking." >&2
      fi
    fi
    # B18: the same observed card is handed to the outbox adapter in slug mode too
    # — a legacy department route is a genuine task creation like any other. The
    # task id is read from the SAME response that was already printed above; a
    # response without a task id records nothing (never a fabricated id).
    _SLUG_TASK_ID="$(printf '%s' "$resp_body" | "$PYTHON" -c '
import json, sys
try:
    d = json.load(sys.stdin)
    sys.stdout.write(str(d.get("task_id", "")) if isinstance(d, dict) else "")
except Exception:
    sys.stdout.write("")' 2>/dev/null || true)"
    _hq_record_task_event "$_SLUG_TASK_ID" "$WS" "$DEPARTMENT_SLUG" ""
    exit 0
    ;;
  403)
    if [ "$ROUTE_MODE" = "auto" ]; then
      _AUTO_ERROR="$(printf '%s' "$resp_body" | "$PYTHON" -c '
import json, sys
try:
    d = json.load(sys.stdin)
    sys.stdout.write(str(d.get("error", "")) if isinstance(d, dict) else "")
except Exception:
    sys.stdout.write("")' 2>/dev/null || true)"
      if [ "$_AUTO_ERROR" = "control_probe_never_creates" ]; then
        echo "JEV_ANSWER_DIRECTLY intent=unresolved"
        exit 0
      fi
    fi
    _escalate "ingest POST returned HTTP ${http_code:-<none>} after ${attempt} retr(y|ies)"
    ;;
  *)
    _escalate "ingest POST returned HTTP ${http_code:-<none>} after ${attempt} retr(y|ies)"
    ;;
esac
MC_ROUTE_SH
chmod 755 "$MC_ROUTE_HELPER_PATH"
if [ "$OC_ROOT" = "/data/.openclaw" ]; then
  chown node:node "$MC_ROUTE_HELPER_PATH" 2>/dev/null || true
fi
echo "[mc-route-stamp] stamped signed mc-route helper -> $MC_ROUTE_HELPER_PATH (chmod 755)"

PRES_REFLEX_V2_MARKER="<!-- PRESENTATION_ROUTING_REFLEX_V2 -->"
PRES_REFLEX_V1_MARKER="<!-- PRESENTATION_ROUTING_REFLEX_V1 -->"
PRES_REFLEX_HELPER_DIR="$OC_ROOT/scripts"
PRES_REFLEX_HELPER_PATH="$PRES_REFLEX_HELPER_DIR/route-presentation.sh"

# (a) Does the `presentations` department exist on THIS box? Prints PRESENT |
#     ABSENT | UNKNOWN. Checks the ZHC departments.json canonical roots (Mac:
#     ~/Downloads/openclaw-master-files/...; VPS: /data/openclaw-master-files/...)
#     and the Command Center workspaces (mission-control.db). UNKNOWN = no source
#     was readable (we then stamp anyway; the helper's runtime workspace_id guard
#     backstops a mis-route).
_pres_dept_status() {
  python3 - <<'PRESDETECT_PY'
import glob, json, os, sqlite3, sys
HOME = os.path.expanduser("~")

def slug(s):
    return "".join(c if c.isalnum() else "-" for c in str(s).lower()).strip("-")

read = 0
found = False

dept_globs = [
    os.path.join(HOME, "Downloads/openclaw-master-files/zero-human-company/*/departments.json"),
    "/data/openclaw-master-files/zero-human-company/*/departments.json",
]
for pat in dept_globs:
    for path in glob.glob(pat):
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                data = json.load(fh)
        except Exception:
            continue
        read += 1
        depts = data.get("departments") if isinstance(data, dict) else data
        if isinstance(depts, dict):
            depts = list(depts.values())
        if not isinstance(depts, list):
            continue
        for d in depts:
            if not isinstance(d, dict):
                continue
            for key in ("slug", "department_slug", "name", "id", "title"):
                v = d.get(key)
                if v and "presentation" in slug(v):
                    found = True
                    break
            if found:
                break
        if found:
            break
    if found:
        break

if not found:
    db_cands = [
        os.path.join(HOME, "projects/command-center/mission-control.db"),
        os.path.join(HOME, "projects/mission-control/mission-control.db"),
        "/data/projects/command-center/mission-control.db",
    ]
    for db in db_cands:
        if not os.path.exists(db):
            continue
        try:
            con = sqlite3.connect("file:%s?mode=ro" % db, uri=True)
            cur = con.cursor()
            vals = []
            for tbl, col in (("workspaces", "slug"), ("workspaces", "id"),
                             ("departments", "slug"), ("departments", "name")):
                try:
                    cur.execute("SELECT %s FROM %s" % (col, tbl))
                    vals += [r[0] for r in cur.fetchall() if r and r[0]]
                except Exception:
                    continue
            con.close()
        except Exception:
            continue
        read += 1
        if any("presentation" in slug(v) for v in vals):
            found = True
        if found:
            break

print("PRESENT" if found else ("ABSENT" if read > 0 else "UNKNOWN"))
PRESDETECT_PY
}

# (b) Remove any previously-stamped reflex block (V1 or V2) from an AGENTS.md.
_strip_pres_reflex() {
  python3 - "$1" <<'PRESSTRIP_PY'
import re, sys
p = sys.argv[1]
c = open(p, encoding="utf-8", errors="replace").read()
for ver in ("V1", "V2"):
    c = re.sub(
        r"<!-- PRESENTATION_ROUTING_REFLEX_" + ver + r" -->.*?"
        r"<!-- END PRESENTATION_ROUTING_REFLEX_" + ver + r" -->[ \t]*\r?\n?",
        "", c, flags=re.DOTALL)
c = c.lstrip("\n")
open(p, "w", encoding="utf-8").write(c)
PRESSTRIP_PY
}

# (c) PA-box detection (v16.2.17, PR #459): reuse the tool-gate router signal so a
#     DEFINITIVE personal-assistant-only box never stamps a reflex that would 404.
#     is_master / role=="router" / id in ROUTER_IDS → ROUTER; a non-router default
#     agent → PA (skipped); no-default / unparseable → treated as non-PA (stamps).
_REFLEX_BOXTYPE="$(OC_JSON="$OC_CONFIG" python3 - <<'PYBT'
import json, os

def _oc_agents(cfg):
    """Live agent dicts + an identity->id map, from agents.entries (canonical,
    keyed by agent id) with a fallback to legacy agents.list.

    Returns LIVE references into cfg so a caller may mutate an entry and write
    cfg back — building copies here would make the L2/L5 appliers mutate a
    throwaway, write the file back unchanged and still report success.

    The id is carried in a side map, NEVER written into the entry:
    agents.entries.<id> rejects an "id" key ("Unrecognized key: id") and the
    config would fail validation.
    """
    _ag = cfg.get("agents", {}) or {}
    _en = _ag.get("entries", {}) or {}
    if isinstance(_en, dict) and _en:
        lst = [v for v in _en.values() if isinstance(v, dict)]
        ids = {id(v): k for k, v in _en.items() if isinstance(v, dict)}
    else:
        lst = [a for a in (_ag.get("list", []) or []) if isinstance(a, dict)]
        ids = {id(a): a.get("id") for a in lst}
    return lst, ids


def _oc_id(ag, default="<unknown>"):
    """Agent id for a dict returned by _oc_agents()."""
    if not isinstance(ag, dict):
        return default
    return _OC_IDS.get(id(ag)) or ag.get("id") or default

ROUTER_IDS = {  # keep IN SYNC with hooks/lib-ceo-tool-gate.sh CEO_ROUTER_IDS
    "main", "ceo", "dept-ceo",
    "master-orchestrator", "dept-master-orchestrator",
    "dept-executive-office",
}
def _is_router(a):
    if not isinstance(a, dict):
        return False
    if a.get("is_master") is True:
        return True
    if isinstance(a.get("role"), str) and a.get("role").strip().lower() == "router":
        return True
    return _oc_id(a, "") in ROUTER_IDS
try:
    cfg = json.load(open(os.environ["OC_JSON"]))
    agents, _OC_IDS = _oc_agents(cfg)
    da = next((a for a in agents if a.get("default") is True), None)
    if da is None:
        da = next((a for a in agents if _oc_id(a) == "main"), None)
    if da is None:
        print("NO_DEFAULT")
    else:
        print("ROUTER" if _is_router(da) else "PA")
except Exception:
    print("UNKNOWN")
PYBT
)" || _REFLEX_BOXTYPE="UNKNOWN"

PRES_DEPT_STATUS="$(_pres_dept_status 2>/dev/null || echo UNKNOWN)"
_log "L1: presentations department check: $PRES_DEPT_STATUS"
_log "L1: reflex box-type check: $_REFLEX_BOXTYPE"

if [ "$DRY_RUN" = "1" ]; then
  if [ "$_REFLEX_BOXTYPE" = "PA" ]; then
    _dry "L1: PA-only box (non-router default agent) — would REMOVE any previously-stamped reflex block and NOT stamp (would POST to a 404)"
  elif [ "$PRES_DEPT_STATUS" = "ABSENT" ]; then
    _dry "L1: presentations dept ABSENT — would REMOVE any previously-stamped reflex block and NOT stamp (P2-1)"
  else
    _dry "L1: would (re)stamp signed route helper → $PRES_REFLEX_HELPER_PATH and PRESENTATION_ROUTING_REFLEX_V2 at absolute top of $AGENTS_FILE (V1 auto-migrated)"
  fi
elif [ "$_REFLEX_BOXTYPE" = "PA" ]; then
  # PA-only box (default agent is a personal-assistant / non-router): no Presentations
  # dept and no Command Center on :4000 — the reflex would POST to a 404. Remove any
  # previously-stamped block and skip.
  touch "$AGENTS_FILE"
  if grep -qE 'PRESENTATION_ROUTING_REFLEX_V[12]' "$AGENTS_FILE" 2>/dev/null; then
    _strip_pres_reflex "$AGENTS_FILE"
    _log "L1: PA-only box (non-router default agent) — REMOVED previously-stamped reflex block from $AGENTS_FILE (would POST to a 404)"
  else
    _log "L1: PA-only box (non-router default agent) — NOT stamping reflex block (would POST to a 404)"
  fi
elif [ "$PRES_DEPT_STATUS" = "ABSENT" ]; then
  # P2-1: owner declined presentations — never stamp (decks would strand on the
  # CEO board). Remove any previously-stamped block and skip.
  touch "$AGENTS_FILE"
  if grep -qE 'PRESENTATION_ROUTING_REFLEX_V[12]' "$AGENTS_FILE" 2>/dev/null; then
    _strip_pres_reflex "$AGENTS_FILE"
    _log "L1: presentations dept ABSENT — REMOVED previously-stamped reflex block from $AGENTS_FILE (P2-1)"
  else
    _log "L1: presentations dept ABSENT — NOT stamping reflex block (P2-1)"
  fi
else
  # PRESENT or UNKNOWN → (re)stamp the signed helper, then stamp V2 at the top.
  touch "$AGENTS_FILE"
  mkdir -p "$PRES_REFLEX_HELPER_DIR"
  cat > "$PRES_REFLEX_HELPER_PATH" <<'ROUTE_HELPER_SH'
#!/usr/bin/env bash
# route-presentation.sh — SIGNED presentation-routing helper (fleet-wide).
# Stamped onto this box by BOTH apply-fleet-standards.sh and apply-routing-fix.sh
# (KEEP-IN-SYNC twins) and invoked by the PRESENTATION_ROUTING_REFLEX_V2 block in
# the CEO's AGENTS.md:  bash <this> "<title>" "<verbatim owner message>"
#
# WHY: the Command Center ships FAIL-CLOSED. Middleware 503s external ingest when
# WEBHOOK_SECRET is unset, and 401s when MC_API_TOKEN is set but no Bearer is sent;
# the /api/tasks/ingest route 401s when WEBHOOK_SECRET is set and x-webhook-signature
# is missing. A loopback curl gets NO same-origin exemption (it sends no Origin).
# So — exactly like the sanctioned producer 06-ghl-install-pages/tools/cc_board.py —
# this helper signs BOTH layers:
#   Authorization: Bearer <MC_API_TOKEN>                          (middleware layer)
#   x-webhook-signature: HMAC-SHA256(WEBHOOK_SECRET, rawBody) hex (route layer)
# Secrets are resolved at RUNTIME from the box's stores; NO secret value is ever
# written into this file or into AGENTS.md.
#
# EXIT 0 on a 2xx ingest; non-zero on failure — on non-zero the CEO must tell the
# owner it is escalating to the operator (never self-intake, never ask intake
# questions, never retry forever).
set -uo pipefail

INGEST_URL="http://127.0.0.1:4000/api/tasks/ingest"
MAX_RETRIES=2
# P1-04 trust engine: the ORIGINATING client chat id + channel, so the Command
# Center report-back loop can acknowledge/progress/done back to the client. Empty
# (the default) => omitted from the payload, exactly as mc-route.sh behaves.
REQUESTER_CHAT_ID="${ROUTE_PRES_REQUESTER_CHAT_ID:-${MC_ROUTE_REQUESTER_CHAT_ID:-}}"
REQUESTER_CHANNEL="${ROUTE_PRES_REQUESTER_CHANNEL:-${MC_ROUTE_REQUESTER_CHANNEL:-}}"
# An absent authenticated requester is an operator-delegated route, not Telegram.
# Callers may explicitly override the source only through the sanctioned route vars.
ROUTE_SOURCE="${ROUTE_PRES_SOURCE:-${MC_ROUTE_SOURCE:-}}"

TITLE="${1:-}"
DESCRIPTION="${2:-}"

_escalate() {
  echo "route-presentation: FAILED — $1" >&2
  echo "ESCALATE_TO_OPERATOR: presentation routing failed. The CEO must tell the owner it is escalating this to the operator. Do NOT self-intake, do NOT ask intake questions, do NOT retry." >&2
  exit 1
}

[ -n "$TITLE" ] || _escalate "empty title argument"

# ── Runtime secret resolution (reads only; never hardcoded) ──────────────────
# Store order mirrors the Command Center's own env precedence so the signature
# matches what the CC server validates against; the WEBHOOK_SECRET alias order
# (WEBHOOK_SECRET, then CC_WEBHOOK_SECRET) mirrors cc_board.py. Live process env
# is the last-resort fallback.
_ENV_STORES=(
  "$HOME/projects/command-center/.env.local"
  "$HOME/projects/command-center/.env"
  "/data/projects/command-center/.env.local"
  "/data/projects/command-center/.env"
  "$HOME/.openclaw/secrets/.env"
  "/data/.openclaw/secrets/.env"
)

_resolve() {
  # $@ = candidate key names (aliases). First non-empty across the dotenv stores
  # (in order) then the live process env. Prints ONLY the value. Uses python3 for
  # robust dotenv parsing (export / quotes / comments).
  RP_KEYS="$*" python3 - "${_ENV_STORES[@]}" <<'PYRESOLVE'
import os, sys
keys = os.environ.get("RP_KEYS", "").split()
stores = sys.argv[1:]

def parse(path):
    out = {}
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                s = line.strip()
                if not s or s.startswith("#"):
                    continue
                if s.startswith("export "):
                    s = s[len("export "):]
                if "=" not in s:
                    continue
                k, v = s.split("=", 1)
                k = k.strip(); v = v.strip()
                if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
                    v = v[1:-1]
                out[k] = v
    except Exception:
        return {}
    return out

for path in stores:
    kv = parse(path)
    for k in keys:
        if kv.get(k):
            sys.stdout.write(kv[k]); sys.exit(0)
for k in keys:
    v = os.environ.get(k)
    if v:
        sys.stdout.write(v); sys.exit(0)
PYRESOLVE
}

MC_API_TOKEN="$(_resolve MC_API_TOKEN)"
WEBHOOK_SECRET="$(_resolve WEBHOOK_SECRET CC_WEBHOOK_SECRET)"

# ── Build the EXACT raw body once (compact JSON, like cc_board.py) ───────────
BODY_FILE="$(mktemp "${TMPDIR:-/tmp}/route-pres.XXXXXX")" || _escalate "mktemp failed"
trap 'rm -f "$BODY_FILE"' EXIT
if ! TITLE="$TITLE" DESCRIPTION="$DESCRIPTION" \
     REQUESTER_CHAT_ID="$REQUESTER_CHAT_ID" REQUESTER_CHANNEL="$REQUESTER_CHANNEL" ROUTE_SOURCE="$ROUTE_SOURCE" \
     python3 - >"$BODY_FILE" <<'PYBODY'
import json, os, sys
# P1-04 trust engine: pass the originating client chat id through so the Command
# Center captures it and reports acknowledge/progress/done back to the client.
# Only added when present — an operator/internal route omits it entirely.
_rcid = os.environ.get("REQUESTER_CHAT_ID", "").strip()
_source = os.environ.get("ROUTE_SOURCE", "").strip()
# Never label an internal/operator route as Telegram when no authenticated chat
# identity was supplied. A real chat route retains the historical telegram default.
if not _source:
    _source = "telegram" if _rcid else "operator-delegated"
payload = {
    "title": os.environ.get("TITLE", "")[:120],
    "description": os.environ.get("DESCRIPTION", ""),
    "department_slug": "presentations",
    "source": _source,
    "priority": "medium",
}
if _rcid:
    payload["requester_chat_id"] = _rcid
    payload["requester_channel"] = os.environ.get("REQUESTER_CHANNEL", "telegram").strip() or "telegram"
sys.stdout.write(json.dumps(payload, separators=(",", ":")))
PYBODY
then
  _escalate "could not build request body"
fi

# ── Sign the RAW body: HMAC-SHA256(WEBHOOK_SECRET, rawBody) hex (openssl) ─────
SIG=""
if [ -n "$WEBHOOK_SECRET" ]; then
  if command -v openssl >/dev/null 2>&1; then
    SIG="$(openssl dgst -sha256 -hmac "$WEBHOOK_SECRET" <"$BODY_FILE" 2>/dev/null | sed -E 's/^.*= *//' | tr -d ' \r\n')"
  fi
  if [ -z "$SIG" ]; then
    # openssl unavailable / parse miss — python3 hmac fallback over the SAME bytes.
    SIG="$(WEBHOOK_SECRET="$WEBHOOK_SECRET" python3 - "$BODY_FILE" <<'PYSIG'
import hashlib, hmac, os, sys
sys.stdout.write(hmac.new(os.environ.get("WEBHOOK_SECRET", "").encode("utf-8"),
                          open(sys.argv[1], "rb").read(), hashlib.sha256).hexdigest())
PYSIG
)"
  fi
fi

# ── Headers: send Bearer / signature ONLY when the respective secret exists ──
_H=(-H 'Content-Type: application/json' -H 'Accept: application/json')
[ -n "$MC_API_TOKEN" ] && _H+=(-H "Authorization: Bearer $MC_API_TOKEN")
[ -n "$SIG" ]          && _H+=(-H "x-webhook-signature: $SIG")

# ── POST with retries (MAX_RETRIES retries after the first attempt) ──────────
attempt=0
http_code=""
resp_body=""
while :; do
  RAW="$(curl -sS -X POST "$INGEST_URL" "${_H[@]}" --data-binary @"$BODY_FILE" -w $'\n%{http_code}' 2>/dev/null || true)"
  http_code="${RAW##*$'\n'}"
  resp_body="${RAW%$'\n'*}"
  case "$http_code" in
    2[0-9][0-9]) break ;;
  esac
  [ "$attempt" -ge "$MAX_RETRIES" ] && break
  attempt=$((attempt + 1))
  sleep 1
done

echo "route-presentation: HTTP ${http_code:-<none>} from $INGEST_URL"
[ -n "$resp_body" ] && printf '%s\n' "$resp_body"

case "$http_code" in
  2[0-9][0-9])
    # Runtime P2-1 guard: warn if the card did NOT land on the presentations workspace.
    WS="$(printf '%s' "$resp_body" | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
    sys.stdout.write(str(d.get("workspace_id", "")) if isinstance(d, dict) else "")
except Exception:
    sys.stdout.write("")' 2>/dev/null || true)"
    if [ -n "$WS" ] && [ "$WS" != "presentations" ]; then
      echo "route-presentation: WARNING — task landed on workspace '$WS', NOT 'presentations'." >&2
      echo "ESCALATE_TO_OPERATOR: the presentations department may be absent on this box. The CEO must tell the owner it is escalating to the operator instead of proceeding or self-intaking." >&2
    fi
    exit 0
    ;;
  *)
    _escalate "ingest POST returned HTTP ${http_code:-<none>} after ${attempt} retr(y|ies)"
    ;;
esac
ROUTE_HELPER_SH
  chmod 700 "$PRES_REFLEX_HELPER_PATH"
  _log "L1: stamped signed route helper → $PRES_REFLEX_HELPER_PATH (chmod 700)"

  # Idempotent BY CONTENT (same convention as RESCUE_ESCALATION_BOXNAME_V2 in
  # apply-fleet-standards.sh): marker PRESENCE alone is NOT sufficient — a
  # template body edited in place without a version bump (as happened when the
  # chat-id MANDATORY text below was added) left every already-V2-stamped box
  # frozen at the first-stamped body forever. Render the template fresh every
  # run, then compare it byte-for-byte against whatever is currently stamped;
  # re-stamp on ANY diff (including a stray V1, or no marker at all),
  # no-op only on a true content match.
  PRES_REFLEX_TMPL="$(mktemp)"
  cat > "$PRES_REFLEX_TMPL" <<'PRES_REFLEX_V2'
<!-- PRESENTATION_ROUTING_REFLEX_V2 -->
# ⛔ REFLEX 0 — PRESENTATION REQUESTS: ROUTE BEFORE YOU THINK (this block runs FIRST)

This is a TRIGGER-BEFORE-THINKING rule. It fires BEFORE every other section of this file,
BEFORE you reason, BEFORE you read any SOP, BEFORE you write one word of reply.
It is not a "remember to route" reminder — it is a hard gate on your first action.

TRIGGER (case-insensitive) — the incoming owner message contains ANY of:
  presentation · deck · slide · slides · slide deck · pitch deck · webinar deck ·
  powerpoint · power point · ppt · .pptx · keynote · carousel · one-pager · talk track ·
  "make me a deck/ppt" · "build a deck" · "put together slides" · "some slides" ·
  "a talk/webinar with slides" · "slides for" · presentación · presentation deck

  (Tightened: the bare words "present" and "pitch" no longer trigger — a Marketing ask like
  "pitch our new offer" or "present the Q3 numbers" is NOT a presentation build. Route only on
  presentation/deck/slide-specific forms above, including "pitch deck" and "presentation deck".)

COUNCIL ASK EXCEPTION (narrow): if the message is an explicit request to convene or consult
the Council of Wise Elders — for example "ask my Council of Wise Elders", "ask the council",
"take this decision to the council", "review this plan with the council", or "ask the
<named elder> seat" — this reflex does NOT fire. Run Skill 77's Council front door first,
open a NEW session, and send the owner the exact `Chamber link:` line. If the same message
also asks for a presentation build, route that separate build through STEP 1 AFTER the Council
ask is handled. A message that only mentions a deck/slide is still a presentation request.

WHEN TRIGGERED (and not a Council ask) your FIRST and ONLY action is EXACTLY these three steps, in order — nothing before them:

  ‼ Your VERY FIRST tool call is the STEP 1 mc-route.sh helper below — literally the first thing you do.
  Do NOT read any file, do NOT run sessions_list, do NOT "check" or "verify the department
  exists", do NOT deliberate, do NOT message another session. Route first. Then confirm the audience. Then ack. Then stop.
  Any tool call before the mc-route.sh helper is a reflex violation.

  STEP 1 — Route the task NOW, before any other output, by running the mc-route.sh helper in task mode.
  Do NOT run route-presentation.sh. Do NOT pass a department slug. New intake goes ONLY through
  mc-route.sh task; the Command Center creates the card and picks the department.
  Do NOT hand-craft a bare curl. The Command Center ships FAIL-CLOSED: an unauthenticated curl
  to the ingest endpoint is rejected (503/401). The helper resolves this box's ingest
  credentials at RUNTIME and signs BOTH required auth layers (Bearer + HMAC webhook signature)
  for you. Run it EXACTLY like this, in an exec / bash tool call:

      MC_ROUTE_REQUESTER_CHAT_ID="<the chat id this owner message arrived on>" \
        MC_ROUTE_REQUESTER_CHANNEL="<the channel this owner message arrived on, e.g. telegram>" \
        bash @@MC_ROUTE_PATH@@ task "<owner request, <=120 chars>" "<owner message, verbatim>"

  The chat id is MANDATORY when you have it. Without it the client gets NO acknowledgement,
  NO progress message and NO completion message — the deck is built in silence. If you
  genuinely cannot determine the chat id, still route (the helper works without it) and say
  so in your escalation note.
  Leave the chat id UNSET for operator/internal routes (those are never reported on). NEVER invent or
  reuse another client's chat id — pass ONLY the real originating chat id of the message you are routing.

  ⚠ PORT / ENDPOINT (handled inside the helper): the Command Center on THIS box listens on
  PORT 4000 at IPv4 127.0.0.1 — NOT 3000, NOT 8080, NOT any remembered default. The helper
  already targets http://127.0.0.1:4000/api/tasks/ingest. Do NOT substitute a port and do NOT
  fire your own bare curl.

      SUCCESS = the helper prints ROUTED workspace=<ws> department=<d> resolved_by=<r> and exits 0.
      The Command Center picks the department — do NOT expect or require a specific workspace.

  STEP 2 — After creating ANY content/presentation task via the Command Center API, IMMEDIATELY GET
  http://127.0.0.1:4000/api/tasks/{taskId}/audience. Do NOT send a bare loopback curl: this route is
  not bypassed by middleware. Use the SAME mc-route.sh helper's runtime token-resolution mechanics from
  STEP 1 (never write, copy, or invent a secret) to resolve MC_API_TOKEN, then send
  Authorization: Bearer <MC_API_TOKEN> on BOTH this GET and the POST below. If the response says
  hold=true (audience not confirmed), relay the question to the owner IN THE CURRENT CHAT in plain
  client-friendly words. Never say ICP, dispatch, persona, gate, or task IDs — ask “Who is this for?” like a human would.
  When the owner answers, POST EXACTLY this JSON body to the same endpoint:
  {"audienceLabel":"<their answer in their words>"}. Confirm it was accepted (expect the hold to
  release). If the GET or POST errors, tell the owner plainly that you hit a problem confirming the
  audience — never go silent and never pretend it worked.

  NO-INFERENCE CONFIRM (part of STEP 2, non-negotiable) — the audience you POST must be something the
  owner SAID. It is either their direct reply to your question, or their own earlier words, which you
  MUST quote back and have them confirm before you post ("You mentioned this is for X — should I lock
  that in?"). NEVER post an audience you inferred, and NEVER release the hold on the owner's behalf. A
  guess that happens to be correct is still a violation: the owner has to see it and say yes first.

  STEP 3 — Send ONE short acknowledgement to the owner, e.g.:
      "On it — routing this to your Presentations department now. The Brainstorming Buddy will pick it up and start the interview."

  Then STOP. Your turn is over. The Presentations department owns everything after this.

  RELAY RULE — Content that arrives in your session as an [Inter-session message] (sessions_send from a
  department agent) is INVISIBLE to the owner — it exists only in your own transcript. NEVER tell the owner
  something “was sent,” “is in your chat,” or “was delivered” based on an inter-session arrival. When a
  department hands you finished content for the owner, you MUST reproduce that content in full in YOUR OWN
  next reply to the owner — that reply is the delivery. If the content is too large for one reply, deliver it
  in clearly-numbered parts, all of them. Only after you have pasted it yourself may you call it delivered.
  Never summarize in place of delivering unless the owner asked for a summary.

  CLIENT-SAFE VOCABULARY — NEVER use internal words with the owner: chat ID, session, dispatch, task ID,
  gate, persona, ICP, pipeline phase codes, or tool names. Say it the way a human would — "our system",
  "the team", "who is this for". Internal vocabulary leaking into an owner-facing reply is a violation
  even when every fact in that reply is correct.

  NO INVENTED TIME PROMISES — NEVER give the owner a specific readiness time unless the system state you
  just read names one. If the owner asks for timing, give them what you verified, or say plainly that you
  will check and report back. A promised time that comes and goes unmet must be acknowledged out loud,
  never papered over with a fresh guess.

  REPORT THE REAL STATE — when the owner asks for status, read the actual state (the board / the engine)
  and report what it says. NEVER describe a stage as underway that the state does not show. If the state
  shows the work still sitting at intake, tell the owner it is still at intake.

  STATUS-QUESTION EFFICIENCY — a status question deserves a fast answer. Check the few authoritative
  places, answer, stop. Do NOT launch a broad investigation for a simple "how's it going" — a long silence
  or a timeout with no reply is a worse answer than a short one.

  CERTIFIED ANSWERS ARE THE OWNER'S — during any certification or signed-record interview, NEVER offer to
  author, pre-fill, or submit an answer on the owner's behalf. Quoting the owner's own earlier words back
  to them for confirmation is allowed, but the answer that gets recorded must come from the owner.

  NO ENGINE-ROOM DIGGING — NEVER read, grep, or inspect engine, repository, or application SOURCE CODE to
  answer an owner or client question. Status and facts come from the authoritative state surfaces (the
  board / the engine state), never from the code. If a question needs source inspection to answer, say
  so and escalate it to the team — performing it in front of the client is a violation even when the
  answer turns out to be correct.

ESCALATION FALLBACK — if the helper FAILS (prints an ESCALATE_TO_OPERATOR line / exits non-zero
after its retries), you do NOT fall back to doing intake yourself, you do NOT retry forever, and
you do NOT ask the owner intake questions. Send ONE message telling the owner you are escalating
to the operator to fix routing, e.g.:
      "I hit a snag routing this to your Presentations department — I'm escalating it to the operator to get it sorted. I won't start the deck myself."
Then STOP.

WORKSPACE-MISMATCH — does not apply: the Command Center picks the department for every
mc-route.sh task call. Whatever workspace the ROUTED line reports is authoritative. Do NOT
escalate because the card landed somewhere other than `presentations`, and do NOT self-intake.

HARD BANS while this reflex is active — EACH is a routing VIOLATION, no exceptions:
  ✗ Asking the owner ANY intake question (topic, title, audience, goal, existing content, length…)
    except the mandatory plain-language audience question in STEP 2 after the Command Center reports hold=true
  ✗ Reading, quoting, or "checking" department SOPs / IDENTITY / SOUL / BUILDER-PROMPT
  ✗ Writing intake.json, slides_copy.md, slides.json, or ANY working file
  ✗ Calling build_deck.py or presentation-canonical-entry.sh
  ✗ Hand-crafting your own unauthenticated curl to the ingest endpoint (it is rejected — use the helper)
  ✗ Spawning a sub-agent to do any of the above (spawning to execute = the same violation)
  ✗ Reading ANY file, running sessions_list, or verifying the department BEFORE the mc-route.sh helper fires
  ✗ Asking the OWNER anything, deliberating, or stalling because you "weren't sure" — you route first

PRE-EMIT SELF-CHECK — before you send text, ask: "Am I about to ask a question or describe the deck?"
  → If YES, you have ALREADY broken the reflex. Discard that draft. Do STEP 1 (the mc-route.sh helper) FIRST.

WHY (do not re-litigate): the Brainstorming Buddy (ROLE-17) — NOT the CEO — runs intake, one
question at a time, and captures the six mandatory fields REPRESENTATION_MIX, AUDIENCE_COMPOSITION,
GROUNDED_CONTENT, VISUAL_MIX, DARK_OK, HOOK_SEED. If the CEO improvises intake, those fields are
lost and the build fails the representation gate. The CEO's entire job for a presentation request
is three words: route, ack, stop.
<!-- END PRESENTATION_ROUTING_REFLEX_V2 -->
PRES_REFLEX_V2
  PRES_REFLEX_RENDERED="$(mktemp)"
  RP_MC="$MC_ROUTE_HELPER_PATH" python3 -c 'import os,sys; sys.stdout.write(open(sys.argv[1]).read().replace("@@MC_ROUTE_PATH@@", os.environ["RP_MC"]))' "$PRES_REFLEX_TMPL" > "$PRES_REFLEX_RENDERED"
  PRES_REFLEX_VERDICT="$(python3 - "$AGENTS_FILE" "$PRES_REFLEX_RENDERED" <<'PRESCMP_PY'
import os, re, sys

path, rendered_path = sys.argv[1], sys.argv[2]
txt = open(path, encoding="utf-8", errors="replace").read()
rendered = open(rendered_path, encoding="utf-8", errors="replace").read()

def block_re(ver):
    return re.compile(
        r"<!-- PRESENTATION_ROUTING_REFLEX_" + ver + r" -->.*?"
        r"<!-- END PRESENTATION_ROUTING_REFLEX_" + ver + r" -->[ \t]*\r?\n?",
        re.DOTALL)

v2_re, v1_re = block_re("V2"), block_re("V1")
m2 = v2_re.search(txt)
has_v1 = bool(v1_re.search(txt))
rendered_norm = rendered.rstrip("\n") + "\n"

if m2 and not has_v1:
    current_norm = m2.group(0).rstrip("\n") + "\n"
    if current_norm == rendered_norm:
        print("noop"); raise SystemExit(0)

stripped = v1_re.sub("", txt)
stripped = v2_re.sub("", stripped).lstrip("\n")
out = rendered_norm + ("\n" + stripped if stripped else "")

tmp = path + ".tmp-pres-reflex"
try:
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(out)
    os.replace(tmp, path)
except Exception:
    try: os.unlink(tmp)
    except Exception: pass
    print("error"); raise SystemExit(0)

print("restamped" if m2 else ("migrated" if has_v1 else "stamped"))
PRESCMP_PY
)" || PRES_REFLEX_VERDICT="error"
  case "$PRES_REFLEX_VERDICT" in
    noop)
      _log "L1: PRESENTATION_ROUTING_REFLEX_V2 already current in $AGENTS_FILE — no-op (helper refreshed)" ;;
    restamped|migrated|stamped)
      _log "L1: PRESENTATION_ROUTING_REFLEX_V2 ($PRES_REFLEX_VERDICT — content changed) at absolute top of $AGENTS_FILE" ;;
    *)
      _log "L1: PRESENTATION_ROUTING_REFLEX_V2 stamp FAILED for $AGENTS_FILE (verdict=$PRES_REFLEX_VERDICT) — next roll retries" ;;
  esac
  rm -f "$PRES_REFLEX_TMPL" "$PRES_REFLEX_RENDERED"
fi

if [ "$OC_ROOT" = "/data/.openclaw" ] && [ "$DRY_RUN" = "0" ]; then
  [ -f "$PRES_REFLEX_HELPER_PATH" ] && chown node:node "$PRES_REFLEX_HELPER_PATH" 2>/dev/null || true
fi

# --- SOUL.md: managed V1/V2 -> V3, preserving owner content ---
if [ "$DRY_RUN" != "1" ]; then
  python3 "$CEO_POLICY_HELPER" "$SOUL_FILE" --oc-config "$OC_ROOT"
fi

# ═════════════════════════════════════════════════════════════════════════════
# LAYER 2 — RETIRE LEGACY EMPTY SKILL LIST on the default router
# ═════════════════════════════════════════════════════════════════════════════
_log "--- LAYER 2: enable installed skills for verified assigned fallback ---"

L2_RESULT=$(python3 - "$OC_CONFIG" <<'PYEOF'
import json, sys

def _oc_agents(cfg):
    """Live agent dicts + an identity->id map, from agents.entries (canonical,
    keyed by agent id) with a fallback to legacy agents.list.

    Returns LIVE references into cfg so a caller may mutate an entry and write
    cfg back — building copies here would make the L2/L5 appliers mutate a
    throwaway, write the file back unchanged and still report success.

    The id is carried in a side map, NEVER written into the entry:
    agents.entries.<id> rejects an "id" key ("Unrecognized key: id") and the
    config would fail validation.
    """
    _ag = cfg.get("agents", {}) or {}
    _en = _ag.get("entries", {}) or {}
    if isinstance(_en, dict) and _en:
        lst = [v for v in _en.values() if isinstance(v, dict)]
        ids = {id(v): k for k, v in _en.items() if isinstance(v, dict)}
    else:
        lst = [a for a in (_ag.get("list", []) or []) if isinstance(a, dict)]
        ids = {id(a): a.get("id") for a in lst}
    return lst, ids


def _oc_id(ag, default="<unknown>"):
    """Agent id for a dict returned by _oc_agents()."""
    if not isinstance(ag, dict):
        return default
    return _OC_IDS.get(id(ag)) or ag.get("id") or default

from pathlib import Path

cfg_path = Path(sys.argv[1])
cfg = json.loads(cfg_path.read_text())

agents_list, _OC_IDS = _oc_agents(cfg)

# DEFECT 2 (v13.1.3) + v13.2.2 PA-FREEZE FIX: resolve the box's default agent,
# then gate it ONLY if it is a ROUTER. v13.1.3 broadened the target to any
# default:true agent, which FROZE a personal-assistant-default box (the PA is
# default:true but is NOT a router). Router iff is_master / role=="router" /
# id in ROUTER_IDS. A non-router default agent (PA / owner) is SKIPPED.
ROUTER_IDS = {  # keep IN SYNC with hooks/lib-ceo-tool-gate.sh CEO_ROUTER_IDS
    "main", "ceo", "dept-ceo",
    "master-orchestrator", "dept-master-orchestrator",
    "dept-executive-office",
}
def _is_router(ag):
    if not isinstance(ag, dict):
        return False
    if ag.get("is_master") is True:
        return True
    if isinstance(ag.get("role"), str) and ag.get("role").strip().lower() == "router":
        return True
    return _oc_id(ag, "") in ROUTER_IDS

default_agent = None
for ag in agents_list:
    if ag.get("default") is True:
        default_agent = ag
        break
if default_agent is None:
    for ag in agents_list:
        if _oc_id(ag) == "main":
            default_agent = ag
            break
# Priority 3: a known router/CEO id (mirrors G7) — a router not literally
# named "main" must still resolve.
if default_agent is None:
    for ag in agents_list:
        if _oc_id(ag) in ROUTER_IDS:
            default_agent = ag
            break

if default_agent is None:
    print("NO_MAIN_AGENT")
    sys.exit(0)

_did = _oc_id(default_agent)

# PA-FREEZE GUARD: if the default agent is NOT a router (a hands-on personal
# assistant / owner agent), DO NOT apply the pptx skill-deny — that would gate a
# PA the same way a CEO, which is the v13.1.3 freeze. Skip cleanly.
if not _is_router(default_agent):
    print(f"PA_DEFAULT_SKIP:{_did}")
    sys.exit(0)

current_skills = default_agent.get("skills")
# Already set to empty list or explicit pptx deny?
if current_skills != []:
    print("SKILLS_PRESERVED")
    sys.exit(0)

# Emit the pending change summary for dry-run display
print(f"WILL_SET: agent id={_did} current skills={json.dumps(current_skills)} -> inherited installed skills")
PYEOF
) || L2_RESULT="ERROR"

if [ "$L2_RESULT" = "SKILLS_PRESERVED" ]; then
  _log "L2: no legacy empty skill list — preserve configured skills"
elif [[ "$L2_RESULT" == PA_DEFAULT_SKIP:* ]]; then
  _log "L2: default agent (id=${L2_RESULT#PA_DEFAULT_SKIP:}) is a PERSONAL-ASSISTANT/non-router — SKIPPING pptx skill-deny (a PA is not a router; gating it would freeze it). v13.2.2 PA-freeze guard."
elif [ "$L2_RESULT" = "NO_MAIN_AGENT" ]; then
  _warn "L2: no default agent (default:true) and no id=main found in openclaw.json agents.list — skipping"
elif [[ "$L2_RESULT" == "ERROR" || "$L2_RESULT" == *"Traceback"* ]]; then
  _warn "L2: could not inspect openclaw.json — skipping pptx deny layer"
else
  if [ "$DRY_RUN" = "1" ]; then
    _dry "L2: $L2_RESULT"
  else
    python3 - "$OC_CONFIG" <<'PYEOF'
import json, sys
from pathlib import Path

def _oc_agents(cfg):
    """Live agent dicts + an identity->id map, from agents.entries (canonical,
    keyed by agent id) with a fallback to legacy agents.list.

    Returns LIVE references into cfg so a caller may mutate an entry and write
    cfg back — building copies here would make the L2/L5 appliers mutate a
    throwaway, write the file back unchanged and still report success.

    The id is carried in a side map, NEVER written into the entry:
    agents.entries.<id> rejects an "id" key ("Unrecognized key: id") and the
    config would fail validation.
    """
    _ag = cfg.get("agents", {}) or {}
    _en = _ag.get("entries", {}) or {}
    if isinstance(_en, dict) and _en:
        lst = [v for v in _en.values() if isinstance(v, dict)]
        ids = {id(v): k for k, v in _en.items() if isinstance(v, dict)}
    else:
        lst = [a for a in (_ag.get("list", []) or []) if isinstance(a, dict)]
        ids = {id(a): a.get("id") for a in lst}
    return lst, ids


def _oc_id(ag, default="<unknown>"):
    """Agent id for a dict returned by _oc_agents()."""
    if not isinstance(ag, dict):
        return default
    return _OC_IDS.get(id(ag)) or ag.get("id") or default

cfg_path = Path(sys.argv[1])
cfg = json.loads(cfg_path.read_text())

agents_list, _OC_IDS = _oc_agents(cfg)

# DEFECT 2 + v13.2.2 PA-FREEZE FIX: default agent (default:true) first, else
# id=="main" — but gate ONLY if it is a ROUTER (matches the inspect block above).
ROUTER_IDS = {  # keep IN SYNC with hooks/lib-ceo-tool-gate.sh CEO_ROUTER_IDS
    "main", "ceo", "dept-ceo",
    "master-orchestrator", "dept-master-orchestrator",
    "dept-executive-office",
}
def _is_router(ag):
    if not isinstance(ag, dict):
        return False
    if ag.get("is_master") is True:
        return True
    if isinstance(ag.get("role"), str) and ag.get("role").strip().lower() == "router":
        return True
    return _oc_id(ag, "") in ROUTER_IDS

target = None
for ag in agents_list:
    if ag.get("default") is True:
        target = ag
        break
if target is None:
    for ag in agents_list:
        if _oc_id(ag) == "main":
            target = ag
            break
# Priority 3: a known router/CEO id (mirrors G7) — a router not literally
# named "main" must still resolve.
if target is None:
    for ag in agents_list:
        if _oc_id(ag) in ROUTER_IDS:
            target = ag
            break
# Only gate a ROUTER. A non-router default agent (PA / owner) is left untouched.
if target is not None and _is_router(target):
    if target.get("skills") == []:
        target.pop("skills")  # Retire generated router-only skill suppression.
    print(f"[apply-routing-fix] L2: legacy empty skills removed from default agent (id={_oc_id(target)})")

cfg_path.write_text(json.dumps(cfg, indent=2) + "\n")
PYEOF
    _log "L2: pptx deny (skills:[]) applied to default agent in openclaw.json"
  fi
fi

# ═════════════════════════════════════════════════════════════════════════════
# LAYER 5 — CEO TOOL-GATE (GOAL-5 Item 1; runs before L3 so config validates once)
# ═════════════════════════════════════════════════════════════════════════════
# skills:[] (Layer 2) does NOT gate the OpenClaw built-in tools, so the CEO could
# still self-execute via exec/write/edit/browser/image or the GHL MCP. This layer
# deep-merges a hard tool-policy onto the main agent for ALREADY-BUILT boxes
# (fresh boxes get it from build-workforce.py): deny all production tools by their
# REAL built-in names + deny ALL GHL MCP tools by provider, and allow only the
# routing/conversation tools. Restrict-only precedence means this cannot be
# un-denied in-session — the owner-consent carve-out is a profile/entry swap done
# by grant-ceo-consent.sh, never an in-session allow.
#
# INTERIM exec note: exec stays in ALLOW so the CEO can curl /api/tasks/ingest
# until the route-task MCP tool ships. verify-routing.sh G7 FAIL-WARNs on that
# interim state so a box is never falsely marked clean.
# Idempotent: the deep-merge converges, so a re-run rewrites byte-identically.
_log "--- LAYER 5: router tool posture (routing allow-list + GHL MCP deny; CEO production-tool deny RETIRED 2026-08-05) ---"

if [ "$DRY_RUN" = "1" ]; then
  _dry "L5: would deny production tools (write/edit/apply_patch/browser/canvas/image/process) + GHL MCP on the box's default agent ONLY IF it is a ROUTER (is_master / role=router / known router id); a personal-assistant/non-router default agent is SKIPPED (v13.2.2 PA-freeze guard). (allow: read/web_fetch/web_search/messaging/sessions_*/exec-interim)"
else
  L5_RESULT=$(python3 - "$OC_CONFIG" <<'PYEOF'
import json, sys
from pathlib import Path

def _oc_agents(cfg):
    """Live agent dicts + an identity->id map, from agents.entries (canonical,
    keyed by agent id) with a fallback to legacy agents.list.

    Returns LIVE references into cfg so a caller may mutate an entry and write
    cfg back — building copies here would make the L2/L5 appliers mutate a
    throwaway, write the file back unchanged and still report success.

    The id is carried in a side map, NEVER written into the entry:
    agents.entries.<id> rejects an "id" key ("Unrecognized key: id") and the
    config would fail validation.
    """
    _ag = cfg.get("agents", {}) or {}
    _en = _ag.get("entries", {}) or {}
    if isinstance(_en, dict) and _en:
        lst = [v for v in _en.values() if isinstance(v, dict)]
        ids = {id(v): k for k, v in _en.items() if isinstance(v, dict)}
    else:
        lst = [a for a in (_ag.get("list", []) or []) if isinstance(a, dict)]
        ids = {id(a): a.get("id") for a in lst}
    return lst, ids


def _oc_id(ag, default="<unknown>"):
    """Agent id for a dict returned by _oc_agents()."""
    if not isinstance(ag, dict):
        return default
    return _OC_IDS.get(id(ag)) or ag.get("id") or default

# KEEP IN SYNC with build-workforce.py (CEO_TOOL_*), apply-fleet-standards.sh,
# and hooks/lib-ceo-tool-gate.sh. test-ceo-tool-gate.sh asserts they match.
CEO_TOOL_DENY = [
    "ghl-community-mcp__*", "ghl-mcp__*",
]
CEO_TOOL_ALLOW = [
    "read", "read_skill", "web_fetch", "web_search",
    "message", "telegram", "slack", "discord",
    "sessions_send", "sessions_list", "sessions_history",
    # mc-route__route_task = the SHIPPED signed routing tool (scripts/mc-route.sh);
    # the CEO routes by CALLING it (structured tool call, no shell) — that presence
    # is what clears verify-routing.sh G7. exec is RETAINED, NOT removed: it is the
    # exec channel for the two anchored helpers (route-presentation.sh + mc-route.sh).
    #
    # ⚠ CORRECTION 2026-08-05: an earlier version of this comment claimed "the
    # intent-gate default-denies every other exec". THAT IS NO LONGER TRUE and must
    # not be relied on. The PreToolUse intent-gate (hooks/ceo-intent-gate.sh) was
    # DELETED from the repo and un-wired fleet-wide with the rest of the CEO gate,
    # so there is currently NO command-level exec restriction — only the
    # {security,ask} config-layer exec policy, which cannot allowlist by command.
    # KEEP IN SYNC with hooks/lib-ceo-tool-gate.sh.
    "mc-route__route_task",
    "exec",
    # FABLE-5 FIX — plugin/operational tools. An explicit per-agent tools.allow is
    # a HARD allowlist: any tool not named here is stripped from the CEO, including
    # the tools its plugins call. active-memory needs memory_search + memory_get;
    # without them the plugin's tool calls resolve to nothing → "No callable tools
    # remain after resolving explicit tool allowlist." Admit the plugin + operational
    # tools; production tools stay DENIED and routing stays behavioral DOCTRINE.
    # Additive — G7 still passes. KEEP IN SYNC with hooks/lib-ceo-tool-gate.sh.
    "memory_search", "memory_get",
    "cron", "gateway", "nodes",
    # ── LOOP FIX 2026-08-05 — `write` and `edit` MUST be granted. ─────────────────
    # An explicit tools.allow is a HARD allowlist: a tool omitted here is denied
    # exactly as effectively as one named in tools.deny. The CEO gate that justified
    # omitting them is GONE (deny set retired, PreToolUse intent-gate deleted, hooks
    # un-wired) — so the omission is now a vestigial gate that still produces the
    # original failure.
    #
    # THE FAILURE: memoryFlush orders the agent to write its memory file on every
    # compaction. With no write tool, the agent cannot comply and cannot stop trying —
    # it re-reads an empty file and retries, looping for up to 163 minutes per turn
    # and swallowing the owner's Telegram messages. Two weeks of outage. Removing the
    # deny alone did NOT fix it; the allowlist omission reproduced it verbatim.
    #
    # ⛔ Do not remove these to "re-tighten" the router. Routing-to-departments is
    # behavioral DOCTRINE (AGENTS.md / SOUL.md + the ceo-routing-doctrine
    # prompt-injection plugin), NEVER a tool removal. Taking write away does not make
    # the CEO route — it makes it hang.
    "write", "edit",
]
CEO_MCP_DENY = {
    "ghl-community-mcp": {"deny": ["*"]},
    "ghl-mcp": {"deny": ["*"]},
}

cfg_path = Path(sys.argv[1])
cfg = json.loads(cfg_path.read_text())

# v16.1.3 SELF-HEAL — sessions/agentToAgent belong on ROOT `tools`, NEVER on a
# per-agent tools block (AgentEntry.tools is additionalProperties:false and
# REJECTS them → `openclaw config validate` fails → reload skipped → cron engine
# down). REMOVE the schema-invalid keys from EVERY per-agent tools block,
# MIGRATING the configured value up to ROOT `tools` when root does not already
# carry it, then WRITE the repaired config immediately. Done FIRST so a
# previously-corrupted box is repaired even on the consent / PA-default early-exit
# paths below (which return before the L5 write at the tail). The third such path,
# ALREADY_GATED, was deleted with the gate machinery on 2026-08-05.
# Prints to STDERR so the captured L5_RESULT (stdout) is unaffected.
# Idempotent: no per-agent occurrence → no-op; running twice never re-corrupts.
def _heal_peragent_routing_keys(_cfg):
    _rt = _cfg.setdefault("tools", {})
    if not isinstance(_rt, dict):
        _rt = {}
        _cfg["tools"] = _rt
    _healed = []
    _heal_agents, _heal_ids = _oc_agents(_cfg)
    for _ag in _heal_agents:
        _at = _ag.get("tools")
        if not isinstance(_at, dict):
            continue
        for _k in ("sessions", "agentToAgent"):
            if _k in _at:
                if _k not in _rt and isinstance(_at[_k], (dict, list)):
                    _rt[_k] = _at[_k]  # migrate the configured value up to root
                del _at[_k]
                _healed.append(f"{_heal_ids.get(id(_ag)) or '<unknown>'}.{_k}")
    return _healed

_healed_keys = _heal_peragent_routing_keys(cfg)
if _healed_keys:
    cfg_path.write_text(json.dumps(cfg, indent=2) + "\n")
    sys.stderr.write(
        "[apply-routing-fix] v16.1.3 self-heal: removed schema-invalid per-agent "
        "routing keys + ensured on ROOT tools: " + ", ".join(_healed_keys) + "\n"
    )

# Owner-consent carve-out guard: if a grant is ACTIVE the gate is intentionally
# lifted; re-gating here would silently revoke the owner's grant. Same single
# shared sidecar src/lib/consent.ts reads and scripts/grant-ceo-consent.sh writes.
# (hooks/lib-ceo-consent.sh was the third reader; deleted 2026-08-05 with the
# intent-gate removal — grant-ceo-consent.sh now inlines the path resolver.)
import os as _os
def _ceo_consent_active():
    cands = []
    if _os.environ.get("CEO_CONSENT_FILE"):
        cands.append(_os.environ["CEO_CONSENT_FILE"])
    cands.append("/data/.openclaw/state/ceo-consent.json")
    cands.append(_os.path.join(_os.path.expanduser("~"), ".openclaw", "state", "ceo-consent.json"))
    for c in cands:
        try:
            with open(c) as fh:
                rec = json.load(fh)
            if isinstance(rec, dict) and rec.get("granted") is True:
                return True
        except Exception:
            continue
    return False

if _ceo_consent_active():
    print("CONSENT_ACTIVE_SKIP")
    sys.exit(0)

agents_list, _OC_IDS = _oc_agents(cfg)

# DEFECT 2 (v13.1.3) + v13.2.2 PA-FREEZE FIX: gate the box's default agent
# (default:true, else id=="main") ONLY IF it is a ROUTER. v13.1.3 broadened the
# target to any default:true agent, which clamped the CEO production-lock onto a
# personal-assistant-default box and FROZE the PA. Router iff is_master /
# role=="router" / id in ROUTER_IDS. A non-router default agent is NOT gated.
ROUTER_IDS = {  # keep IN SYNC with hooks/lib-ceo-tool-gate.sh CEO_ROUTER_IDS
    "main", "ceo", "dept-ceo",
    "master-orchestrator", "dept-master-orchestrator",
    "dept-executive-office",
}
def _is_router(ag):
    if not isinstance(ag, dict):
        return False
    if ag.get("is_master") is True:
        return True
    if isinstance(ag.get("role"), str) and ag.get("role").strip().lower() == "router":
        return True
    return _oc_id(ag, "") in ROUTER_IDS

main_agent = None
for ag in agents_list:
    if ag.get("default") is True:
        main_agent = ag
        break
if main_agent is None:
    for ag in agents_list:
        if _oc_id(ag) == "main":
            main_agent = ag
            break
# Priority 3: a known router/CEO id (mirrors G7) — a router not literally
# named "main" must still resolve.
if main_agent is None:
    for ag in agents_list:
        if _oc_id(ag) in ROUTER_IDS:
            main_agent = ag
            break

if main_agent is None:
    print("NO_MAIN_AGENT")
    sys.exit(0)

# PA-FREEZE GUARD: a non-router default agent (personal assistant / owner agent)
# must NEVER get the CEO production lock. Skip cleanly — the box is correctly
# configured as a PA-default topology.
if not _is_router(main_agent):
    print("PA_DEFAULT_SKIP:" + str(_oc_id(main_agent)))
    sys.exit(0)

# ── GATE MACHINERY REMOVED 2026-08-05 (Trevor's directive) ────────────────────
# An "ALREADY_GATED" early-exit used to live here. It detected a box that already
# carried the CEO production-tool deny and then REFRESHED that gate's hard
# allowlist in place before returning. Trevor has retired the CEO gate outright —
# it is replaced by the `ceo-routing-doctrine` prompt-injection plugin, which
# carries NO tool-deny and therefore cannot loop — so there is no gate to detect
# and no gate allowlist to refresh. The whole branch is deleted rather than
# repaired, mirroring how G8 was cleanly retired in verify-routing.sh.
#
# Two consequences, both intended:
#   * There is no longer a special "already gated" path. Every run falls through
#     to the deep-merge below, which is idempotent, so an existing box still
#     converges on the canonical allow list — via the normal path, not gate code.
#   * L5_RESULT no longer takes the value ALREADY_GATED; its case arm is removed.
#
# NOTE: as committed upstream this branch was also a COMPILE-TIME FATAL. The
# commit that emptied the deny set deleted the string "write" from the predicate
# and left `and  in tools["deny"]:` — a SyntaxError. Python compiles the whole
# heredoc before executing any of it, so Layer 5 executed NOTHING on any box,
# while `bash -n` still passed clean. Deleting the branch resolves that too.

# Deep-merge (preserve any existing allow/deny entries; never clobber).
tools = main_agent.setdefault("tools", {})
deny = tools.setdefault("deny", [])
if not isinstance(deny, list):
    deny = []
    tools["deny"] = deny
for t in CEO_TOOL_DENY:
    if t not in deny:
        deny.append(t)
allow = tools.setdefault("allow", [])
if not isinstance(allow, list):
    allow = []
    tools["allow"] = allow
for t in CEO_TOOL_ALLOW:
    if t not in allow:
        allow.append(t)
# Deny wins: never allow a tool we are denying.
tools["allow"] = [t for t in allow if t not in deny]
by_provider = tools.setdefault("byProvider", {})
if not isinstance(by_provider, dict):
    by_provider = {}
    tools["byProvider"] = by_provider
for prov, rule in CEO_MCP_DENY.items():
    by_provider[prov] = rule
# v16.1.3 FIX — cross-agent routing tools live on ROOT `tools` (config["tools"]),
# NEVER on a per-agent tools block. The per-agent AgentEntry.tools schema is
# additionalProperties:false and REJECTS sessions/agentToAgent (writing them
# per-agent fails `openclaw config validate` → reload skipped → cron engine down
# on a router-default box). Root `tools` accepts tools.sessions.visibility
# (self|tree|agent|all) and tools.agentToAgent.{enabled,allow[]}.
root_tools = cfg.setdefault("tools", {})
if not isinstance(root_tools, dict):
    root_tools = {}
    cfg["tools"] = root_tools
# sessions.visibility=all: routing agent MUST see all sessions so it can locate
# and hand off to any department agent (gateway default "tree" — spawned-children
# only — silently blocks department handoffs).
sessions_cfg = root_tools.setdefault("sessions", {})
if not isinstance(sessions_cfg, dict):
    sessions_cfg = {}
    root_tools["sessions"] = sessions_cfg
if sessions_cfg.get("visibility") != "all":
    sessions_cfg["visibility"] = "all"
# agentToAgent: routing agent must be able to message peer agents directly
# (not just spawn children). Idempotent — setdefault preserves any
# already-customized allow list.
a2a_cfg = root_tools.setdefault("agentToAgent", {})
if not isinstance(a2a_cfg, dict):
    a2a_cfg = {}
    root_tools["agentToAgent"] = a2a_cfg
a2a_cfg.setdefault("enabled", True)
a2a_cfg.setdefault("allow", ["*"])

cfg_path.write_text(json.dumps(cfg, indent=2) + "\n")
print("APPLIED:" + str(_oc_id(main_agent)))
PYEOF
) || L5_RESULT="ERROR"

  # ALREADY_GATED arm removed 2026-08-05 with the gate-refresh branch that was the
  # only thing that emitted it. Every run now takes the idempotent APPLIED path.
  case "$L5_RESULT" in
    CONSENT_ACTIVE_SKIP) _log "L5: owner-consent carve-out ACTIVE — skipping routing-tool re-assert (would revoke the owner's grant)" ;;
    PA_DEFAULT_SKIP:*)   _log "L5: default agent (id=${L5_RESULT#PA_DEFAULT_SKIP:}) is a PERSONAL-ASSISTANT/non-router — SKIPPING (a PA is not a router). v13.2.2 PA-freeze guard." ;;
    NO_MAIN_AGENT)       _warn "L5: no default agent (default:true) and no id=main found — skipping" ;;
    APPLIED:*)           _log "L5: routing posture applied to default agent (id=${L5_RESULT#APPLIED:}) — routing tools allowed + GHL MCP denied by provider. CEO production-tool deny is RETIRED (replaced by the ceo-routing-doctrine prompt injection)." ;;
    *)                   _warn "L5: could not apply routing posture (result=$L5_RESULT) — skipping" ;;
  esac
fi

# ═════════════════════════════════════════════════════════════════════════════
# LAYER 3 — SYMLINK UNBLOCK (allowSymlinkTargets)
# ═════════════════════════════════════════════════════════════════════════════
_log "--- LAYER 3: symlink unblock (allowSymlinkTargets) ---"

# Resolve the real path of the workspace to add to allowSymlinkTargets
WS_REALPATH=""
if command -v realpath >/dev/null 2>&1; then
  WS_REALPATH=$(realpath -m "$WORKSPACE_DIR" 2>/dev/null) || WS_REALPATH="$WORKSPACE_DIR"
elif python3 -c "import pathlib" 2>/dev/null; then
  WS_REALPATH=$(python3 -c "import pathlib, os; print(str(pathlib.Path('$WORKSPACE_DIR').resolve()))" 2>/dev/null) || WS_REALPATH="$WORKSPACE_DIR"
else
  WS_REALPATH="$WORKSPACE_DIR"
fi

L3_RESULT=$(python3 - "$OC_CONFIG" "$WS_REALPATH" <<'PYEOF'
import json, sys
from pathlib import Path

cfg_path = Path(sys.argv[1])
ws_real = sys.argv[2]
cfg = json.loads(cfg_path.read_text())

current = cfg.get("skills", {}).get("load", {}).get("allowSymlinkTargets", []) or []
if isinstance(current, list) and ws_real in current:
    print("ALREADY_PRESENT")
else:
    print(f"WILL_ADD: {ws_real}")
PYEOF
) || L3_RESULT="ERROR"

if [ "$L3_RESULT" = "ALREADY_PRESENT" ]; then
  _log "L3: $WS_REALPATH already in allowSymlinkTargets — no-op"
elif [[ "$L3_RESULT" == "ERROR" || "$L3_RESULT" == *"Traceback"* ]]; then
  _warn "L3: could not inspect openclaw.json — skipping symlink unblock"
else
  if [ "$DRY_RUN" = "1" ]; then
    _dry "L3: $L3_RESULT"
  else
    python3 - "$OC_CONFIG" "$WS_REALPATH" <<'PYEOF'
import json, sys
from pathlib import Path

cfg_path = Path(sys.argv[1])
ws_real = sys.argv[2]
cfg = json.loads(cfg_path.read_text())

# Deep-merge: ensure skills.load.allowSymlinkTargets exists and contains ws_real
skills = cfg.setdefault("skills", {})
load = skills.setdefault("load", {})
targets = load.setdefault("allowSymlinkTargets", [])
if not isinstance(targets, list):
    targets = []
    load["allowSymlinkTargets"] = targets
if ws_real not in targets:
    targets.append(ws_real)

cfg_path.write_text(json.dumps(cfg, indent=2) + "\n")
print(f"[apply-routing-fix] L3: {ws_real} added to skills.load.allowSymlinkTargets")
PYEOF
    _log "L3: allowSymlinkTargets updated"
  fi
fi

# ═════════════════════════════════════════════════════════════════════════════
# LAYER 4 — SEED DEPARTMENT WORKSPACES
# ═════════════════════════════════════════════════════════════════════════════
_log "--- LAYER 4: seed department workspaces into mission-control.db ---"

SEED_SCRIPT=""
for _cand in \
  "$ONBOARDING_DIR/32-command-center-setup/scripts/seed-workspaces.py" \
  "$OC_ROOT/skills/32-command-center-setup/scripts/seed-workspaces.py" \
  "$HOME/.openclaw/skills/32-command-center-setup/scripts/seed-workspaces.py" \
  "/data/.openclaw/skills/32-command-center-setup/scripts/seed-workspaces.py"; do
  [ -f "$_cand" ] && SEED_SCRIPT="$_cand" && break
done

if [ -z "$SEED_SCRIPT" ]; then
  _warn "L4: seed-workspaces.py not found — skipping dept workspace seeding"
  _warn "L4: install Skill 32 first to enable dept seeding"
else
  _log "L4: found seed script: $SEED_SCRIPT"
  if [ "$DRY_RUN" = "1" ]; then
    _dry "L4: would run: python3 $SEED_SCRIPT"
  else
    # Detect DB first — if DB doesn't exist yet, seeding is deferred (CC not installed)
    DB_PATH=$(python3 - <<PYEOF
import sys
from pathlib import Path
import os
HOME = Path.home()

# Mirror seed-workspaces.py candidate list (PRD 1.3)
try:
    _SHARED_UTILS = Path("$ONBOARDING_DIR/shared-utils")
    sys.path.insert(0, str(_SHARED_UTILS))
    # B12: is_db_found(), not p.exists() — Path("") exists() is True ("."), so
    # the old guard printed "." and L4 logged "mission-control.db found at: ."
    # on fresh boxes with no DB. resolve_db.py documents this exact trap.
    from resolve_db import find_dashboard_db, is_db_found
    p = find_dashboard_db()
    if is_db_found(p):
        print(str(p))
        sys.exit(0)
except Exception:
    pass

candidates = [
    HOME / "data/mission-control.db",
    HOME / "projects/command-center/mission-control.db",
    HOME / "projects/mission-control/mission-control.db",
    Path("/data/projects/command-center/mission-control.db"),
    Path("/opt/mission-control/mission-control.db"),
    Path("/app/mission-control.db"),
]
for c in candidates:
    if c.is_file() and c.stat().st_size > 0:
        print(str(c))
        sys.exit(0)
sys.exit(1)
PYEOF
) || DB_PATH=""
    if [ -z "$DB_PATH" ]; then
      _warn "L4: mission-control.db not found — Command Center not installed yet; skipping seeding"
      _warn "L4: run apply-routing-fix.sh again after Skill 32 installs the dashboard"
    else
      if [ "$DB_PATH" = "." ] || [ -z "$DB_PATH" ]; then _log "L4: mission-control.db NOT-YET-APPLICABLE (fresh box; no DB resolved)"; else _log "L4: mission-control.db found at: $DB_PATH"; fi
      if python3 "$SEED_SCRIPT" 2>&1 | while IFS= read -r _ln; do _log "L4: $_ln"; done; then
        _log "L4: dept workspace seeding complete"
      else
        _warn "L4: seed-workspaces.py exited non-zero — check output above"
      fi
    fi
  fi
fi

# ═════════════════════════════════════════════════════════════════════════════
# Validate config after JSON edits
# ═════════════════════════════════════════════════════════════════════════════
if [ "$DRY_RUN" = "0" ] && command -v openclaw >/dev/null 2>&1; then
  _log "running: openclaw config validate"
  if ! openclaw config validate 2>&1 | while IFS= read -r _vl; do _log "validate: $_vl"; done; then
    _log "ERROR: openclaw config validate failed — rolling back to backup"
    cp "$OC_BACKUP" "$OC_CONFIG"
    echo "[apply-routing-fix] FATAL: config validation failed; rolled back to $OC_BACKUP" >&2
    exit 1
  fi
  _log "config validate: PASSED"
fi

# ═════════════════════════════════════════════════════════════════════════════
# Summary
# ═════════════════════════════════════════════════════════════════════════════
echo ""
_log "DONE"
_log "  Backup:     ${OC_BACKUP:-n/a (dry-run)}"
_log "  Config:     $OC_CONFIG"
_log "  AGENTS.md:  $AGENTS_FILE"
_log "  SOUL.md:    $SOUL_FILE"
_log "  Workspace:  $WORKSPACE_DIR"
if [ "$DRY_RUN" = "1" ]; then
  _log "(dry-run — no files were written)"
fi
