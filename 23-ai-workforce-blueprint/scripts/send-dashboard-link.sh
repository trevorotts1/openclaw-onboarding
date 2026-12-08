#!/usr/bin/env bash
# send-dashboard-link.sh — a private Command Center sign-in link the owner asks for.
#
# For a FINISHED company the owner can sign in from any device (a new phone,
# cleared cookies) without Cloudflare Access. The link is minted by the Command
# Center's OWN owner sign-in tool (scripts/mint-owner-login.ts on this box) and
# sent to the resolved owner chat through the same gateway sender the interview
# link uses. No new sign-in mechanism: the ticket, its ten-minute life and its
# one-use rule already exist.
#
# Usage: send-dashboard-link.sh [--dry-run] [--renew]
#   --dry-run  prove readiness only: resolve the owner, find the tool, mint NOTHING.
#   --renew    (or FORCE=1) bypass only the accepted-send cooldown.
#
# Exit: 0 accepted; 2 usage; 4 owner unresolved; 5 gateway CLI missing;
# 6 mint refused / no link produced (nothing sent); 7 cooldown;
# 8 readiness or platform helper missing; 9 delivery uncertain; 10 accepted but
# ledger write failed (acceptance receipt retained).

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

DRY_RUN=0
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) DRY_RUN=1; shift ;;
    --renew) export FORCE=1; shift ;;
    -h|--help) sed -n '1,20p' "$0"; exit 0 ;;
    *) echo "Unknown arg: $1" >&2; exit 2 ;;
  esac
done

# ── Platform paths (selected-client workspace) ───────────────────────────────
PLATFORM_HELPER="$SCRIPT_DIR/../../platform/common.sh"
if [ ! -f "$PLATFORM_HELPER" ]; then PLATFORM_HELPER="$SCRIPT_DIR/../../../platform/common.sh"; fi
if [ ! -f "$PLATFORM_HELPER" ]; then
  echo "[send-dashboard-link] PENDING: platform helper missing; nothing sent." >&2
  exit 8
fi
# shellcheck source=/dev/null
source "$PLATFORM_HELPER"
oc_set_platform_paths || exit 8
WS="$OC_WORKSPACE_DEFAULT"
LEDGER_DIR="$WS/company-discovery"
LEDGER="$LEDGER_DIR/.dashboard-link-sends.log"

# ── Cooldown: an accepted send is not repeated inside 30 minutes ─────────────
if [ "${FORCE:-0}" != "1" ] && [ -f "$LEDGER" ] && [ -s "$LEDGER" ]; then
  LAST="$(tail -n 1 "$LEDGER" | cut -d'|' -f1)"
  case "$LAST" in
    ''|*[!0-9]*) echo "[send-dashboard-link] PENDING: send ledger malformed; reconcile before retry." >&2; exit 8 ;;
  esac
  NOW="$(date +%s)"
  if [ $((NOW - LAST)) -lt 1800 ]; then
    echo "[send-dashboard-link] COOLDOWN: a dashboard link was accepted recently; use --renew if a fresh one is needed." >&2
    exit 7
  fi
fi

# ── Locate the Command Center checkout (it owns the sign-in tool) ────────────
find_cc_dir() {
  local cand cwd
  if [ -n "${CC_APP_DIR:-}" ] && [ -f "$CC_APP_DIR/scripts/mint-owner-login.ts" ]; then
    printf '%s' "$CC_APP_DIR"; return 0
  fi
  for cand in "$HOME/projects/command-center" "$HOME/projects/mission-control"; do
    [ -f "$cand/scripts/mint-owner-login.ts" ] && { printf '%s' "$cand"; return 0; }
  done
  # The running app's own cwd, selected fields only (never the environment dump).
  if command -v pm2 >/dev/null 2>&1; then
    cwd="$(pm2 jlist 2>/dev/null | python3 -c 'import json,sys
try: d=json.loads(sys.stdin.read())
except Exception: d=[]
for n in ("blackceo-command-center","mission-control","command-center"):
    for a in d if isinstance(d,list) else []:
        if a.get("name")==n:
            c=(a.get("pm2_env") or {}).get("pm_cwd")
            if c: print(c); sys.exit(0)' 2>/dev/null)"
    [ -n "$cwd" ] && [ -f "$cwd/scripts/mint-owner-login.ts" ] && { printf '%s' "$cwd"; return 0; }
  fi
  return 1
}
CC_DIR="$(find_cc_dir || true)"

# ── Owner chat: the existing operator-rejecting resolver, never a raw env read ─
RESOLVER="$SCRIPT_DIR/../../shared-utils/resolve-owner-chat.sh"
if [ ! -f "$RESOLVER" ]; then RESOLVER="$SCRIPT_DIR/../../../shared-utils/resolve-owner-chat.sh"; fi
if [ ! -f "$RESOLVER" ]; then
  echo "[send-dashboard-link] FATAL: shared-utils/resolve-owner-chat.sh not found." >&2
  exit 4
fi
# shellcheck source=/dev/null
source "$RESOLVER"
CHAT_ID="$(resolve_owner_chat_id || true)"
OWNER_IS_OPERATOR=0
if [ -z "$CHAT_ID" ]; then
  # H9 (WS21-c): on the OPERATOR's own box the owner IS the operator, so the
  # operator-rejecting resolver can never answer and the tool refused forever.
  # The spec's rule: when the box's registration is `self` and the only owner
  # chat is the operator's, send to that owner chat. Every condition is a
  # POSITIVE proof; a missing marker is never an operator box (the fleet's own
  # rule, emergency_owner.py). Client boxes are unchanged: no marker, or a
  # client-kind registration, or a non-operator owner record -> refuse as today.
  # No Command Center checkout => no registration to read => today's refusal,
  # with today's exit code and today's message order (the CC-missing exit
  # below stays exactly where it was).
  _OPERATOR_PROVEN=0
  if [ -n "$CC_DIR" ]; then
    if [ -f "$OPENCLAW_ROOT/.operator-is-owner" ]; then _OPERATOR_PROVEN=1; fi
    for v in "${IS_OPERATOR_BOX:-}" "${OPERATOR_BOX:-}" "${CC_OPERATOR_IS_OWNER:-}"; do
      case "$v" in 1|true|TRUE|True|yes|YES|on|ON) _OPERATOR_PROVEN=1 ;; esac
    done
  fi
  if [ "$_OPERATOR_PROVEN" = "1" ]; then
    OWNER_RECORD="$(python3 - "$OPENCLAW_ROOT" "$CC_DIR" <<'PY' 2>/dev/null
import json, os, sys
root, app = sys.argv[1], sys.argv[2]

def dotenv(path):
    vals = {}
    try:
        for line in open(path, encoding="utf-8", errors="ignore"):
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.startswith("export "):
                line = line[len("export "):].lstrip()
            key, _, value = line.partition("=")
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
                value = value[1:-1]
            vals[key.strip()] = value
    except OSError:
        pass
    return vals

def owner_record():
    value = os.environ.get("OPENCLAW_OWNER_CHAT_ID", "")
    if value.strip():
        return value.strip()
    try:
        cfg = json.load(open(os.path.join(root, "openclaw.json"), encoding="utf-8"))
        value = ((cfg.get("env") or {}).get("vars") or {}).get("OPENCLAW_OWNER_CHAT_ID", "")
        if isinstance(value, str) and value.strip():
            return value.strip()
    except (OSError, ValueError):
        pass
    for path in (os.path.join(root, "secrets", ".env"),
                 os.path.join(app, ".env.local"), os.path.join(app, ".env")):
        value = dotenv(path).get("OPENCLAW_OWNER_CHAT_ID", "")
        if value.strip():
            return value.strip()
    return ""

def registration_is_self():
    # Next.js precedence: .env.local over .env. An EMPTY registry is implicit
    # self (tenant-context.ts implicitSelf); an unparseable one is refused.
    raw = dotenv(os.path.join(app, ".env.local")).get("MC_TENANT_REGISTRY_JSON", "")
    if not raw.strip():
        raw = dotenv(os.path.join(app, ".env")).get("MC_TENANT_REGISTRY_JSON", "")
    if not raw.strip():
        return True
    try:
        registry = json.loads(raw)
    except ValueError:
        return False
    if not isinstance(registry, dict):
        return False
    return all(not isinstance(v, dict) or v.get("kind") == "self" for v in registry.values())

record = owner_record()
if registration_is_self() and record:
    print(record)
PY
)" || OWNER_RECORD=""
    if [ -n "$OWNER_RECORD" ]; then
      case " $OPERATOR_CHAT_IDS_SH " in
        *" $OWNER_RECORD "*) CHAT_ID="$OWNER_RECORD"; OWNER_IS_OPERATOR=1 ;;
      esac
    fi
  fi
fi
if [ -z "$CHAT_ID" ]; then
  echo "[send-dashboard-link] FAILED: no non-operator owner chat could be resolved. Nothing sent." >&2
  exit 4
fi
MASKED="…${CHAT_ID: -4}"

if [ -z "$CC_DIR" ]; then
  echo "[send-dashboard-link] PENDING: Command Center checkout with scripts/mint-owner-login.ts not found (set CC_APP_DIR). Nothing sent." >&2
  exit 8
fi

if [ "$DRY_RUN" -eq 1 ]; then
  echo "[send-dashboard-link] DRY-RUN chat=$MASKED cc=$CC_DIR link=not-minted delivery=not-attempted$([ "$OWNER_IS_OPERATOR" = "1" ] && echo " would send to owner chat (operator's own box, registration self)")"
  echo "readiness-only proof: no sign-in link was minted and no message was sent."
  exit 0
fi

# ── Mint through the Command Center's existing owner sign-in tool ────────────
MINT_OUT="$(cd "$CC_DIR" && npx tsx scripts/mint-owner-login.ts 2>&1)" || {
  echo "[send-dashboard-link] REFUSED: the Command Center's owner sign-in tool did not mint a link." >&2
  exit 6
}
LINK="$(printf '%s\n' "$MINT_OUT" | head -n 1)"
case "$LINK" in
  https://*|http://*) ;;
  *) echo "[send-dashboard-link] REFUSED: mint output carried no link. Nothing sent." >&2; exit 6 ;;
esac

# ── Gateway CLI (same contract the interview sender uses) ────────────────────
OC_CLI="$(command -v openclaw || true)"
if [ -z "$OC_CLI" ]; then
  if [ -n "${OPENCLAW_BIN:-}" ] && [ -x "$OPENCLAW_BIN" ]; then OC_CLI="$OPENCLAW_BIN"; fi
fi
if [ -z "$OC_CLI" ]; then
  echo "[send-dashboard-link] FAILED: OpenClaw CLI missing; no direct HTTP fallback. Nothing sent." >&2
  exit 5
fi

FIRST_NAME="${CLIENT_FIRST_NAME:-there}"
MSG="Hi $FIRST_NAME — here is your private dashboard sign-in link: $LINK

It works once and expires in ten minutes. Open it on the device you want to use. If it expires, ask me again and I will send a new one."

mkdir -p "$LEDGER_DIR"
RESULT="$("$OC_CLI" message send --channel telegram --target "$CHAT_ID" --message "$MSG" --json 2>&1)" || {
  echo "[send-dashboard-link] UNCERTAIN: gateway acceptance unverified; reconcile before retry." >&2
  exit 9
}
ACK_OK="$(printf '%s' "$RESULT" | python3 -c '
import json,sys
try: p=json.loads(sys.stdin.read())
except Exception: print("0"); raise SystemExit
d=p.get("payload",p.get("result",p)) if isinstance(p,dict) else {}
ok=(isinstance(p,dict) and p.get("ok") is not False and isinstance(d,dict) and d.get("ok") is not False
    and d.get("channel",p.get("channel","telegram"))=="telegram" and False not in (p.get("dryRun"),d.get("dryRun")))
mid=d.get("messageId",d.get("message_id")) if isinstance(d,dict) else None
print("1" if ok and mid not in (None,True,"") else "0")' 2>/dev/null)" || ACK_OK=0
if [ "$ACK_OK" != "1" ]; then
  echo "[send-dashboard-link] UNCERTAIN: gateway did not acknowledge to $MASKED; reconcile before retry." >&2
  exit 9
fi

if ! printf '%s\n' "$(date +%s)|dashboard-link|$MASKED" >> "$LEDGER" 2>/dev/null; then
  echo "[send-dashboard-link] ACCEPTED: link delivered to $MASKED; ledger write failed." >&2
  exit 10
fi
echo "[send-dashboard-link] ACCEPTED: dashboard sign-in link delivered to $MASKED."
