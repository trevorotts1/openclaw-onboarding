#!/bin/bash
#
# materialize-dept-agents-roster-shape.test.sh
#
# 2026-09-04 incident. materialize-dept-agents.sh created
# cfg["agents"]["list"] UNCONDITIONALLY:
#
#     cfg["agents"] = {"list": []}
#   if "list" not in cfg["agents"] or not isinstance(cfg["agents"]["list"], list):
#       cfg["agents"]["list"] = []
#
# A schema-valid modern OpenClaw config CANNOT CONTAIN agents.list -- AgentsSchema
# is .strict() with exactly {ownership, defaults, entries} -- so on any migrated
# box that one key invalidated the whole config:
#
#     x openclaw.json:2 - agents: Unrecognized key: "list"
#
# Observed on the operator Mac: a config that validated rc=0 (agents.entries, 92
# agents) validated rc=1 after one `update-skills.sh --only 23` run, and the
# gateway wedged (port held, HTTP 200, websocket probe timing out) until the key
# was removed. Migrating forward is effectively mandatory now, so EVERY client on
# a migrated config had their own routine update invalidate their config -- and
# the remedy the validator prints (`openclaw doctor --fix`) has been observed on
# this fleet to restore an older last-known-good and silently DROP departments.
#
# Usage:
#   bash 32-command-center-setup/scripts/materialize-dept-agents-roster-shape.test.sh
#
# Pass criteria:
#   1. bash -n passes and every python heredoc compiles.
#   2. MODERN config (agents.entries, NO agents.list): departments are registered
#      into agents.entries, agents.list is NEVER created, no entry carries an "id"
#      key, no entry carries a top-level "memorySearch" key, and (when the
#      openclaw CLI is present) `openclaw config validate` returns 0.
#   3. LEGACY config (agents.list, no agents.entries): still registers into
#      agents.list[] and NEVER creates agents.entries -- the deployed runtime on
#      those boxes has no entries reader, so writing the new shape there would
#      enumerate ZERO agents.
#   4. IDEMPOTENT: a second run produces a byte-identical config.
#   5. A dept folder whose slug cannot be a schema-valid entries key is
#      NORMALIZED (never silently dropped), and two folders that normalize to the
#      SAME agent id are a LOUD FATAL with the config left untouched.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
SCRIPT="$REPO_ROOT/32-command-center-setup/scripts/materialize-dept-agents.sh"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

pass() { echo "[PASS] $*"; }
fail() { echo "[FAIL] $*" >&2; exit 1; }
skip() { echo "[SKIP] $*"; }

# ─── G0: syntax ──────────────────────────────────────────────────────────────
bash -n "$SCRIPT" || fail "bash -n materialize-dept-agents.sh failed"
pass "bash -n materialize-dept-agents.sh passes"

python3 - "$SCRIPT" <<'PYEOF' || fail "a python heredoc inside materialize-dept-agents.sh does not compile"
import io, re, sys
path = sys.argv[1]
lines = io.open(path, encoding="utf-8").read().split("\n")
start = re.compile(r"python3\s+-?\s*<<\s*'([A-Za-z0-9_]+)'")
found = 0
i = 0
while i < len(lines):
    m = start.search(lines[i])
    if m:
        tag, j, body = m.group(1), i + 1, []
        while j < len(lines) and lines[j].strip() != tag:
            body.append(lines[j]); j += 1
        if j >= len(lines):
            print("unterminated heredoc %s" % tag); raise SystemExit(1)
        compile("\n".join(body), "%s@%d" % (tag, i + 2), "exec")
        found += 1
        i = j + 1
        continue
    i += 1
if found == 0:
    print("extractor found NO heredocs -- the check itself is broken"); raise SystemExit(1)
print("compiled %d python heredocs" % found)
PYEOF
pass "every python heredoc in materialize-dept-agents.sh compiles independently"

# ─── Hermetic fake box ───────────────────────────────────────────────────────
mkbox() {
  local box="$1" cfg="$2"; shift 2
  rm -rf "$box"
  mkdir -p "$box/.openclaw/workspace/departments"
  printf '%s' "$cfg" > "$box/.openclaw/openclaw.json"
  printf '{"interviewComplete": true, "companySlug": "roster-shape-fixture"}' \
    > "$box/.openclaw/workspace/.workforce-build-state.json"
  local s
  for s in "$@"; do mkdir -p "$box/.openclaw/workspace/departments/$s"; done
}

runbox() {  # runbox <box> ; prints output, returns the script's real exit code
  local box="$1" rc=0
  # OC_CRON_JSON: the jobs the planner would read, as a saved `cron list --json`
  # file. The suite never calls a real gateway; "[]" is a readable empty list.
  printf '[]' > "$WORK/cron-jobs.json"
  env -i PATH="$PATH" HOME="$box" LANG="${LANG:-C}" \
    OC_CRON_JSON="$WORK/cron-jobs.json" \
    bash "$SCRIPT" > "$box/run.out" 2>&1 || rc=$?
  cat "$box/run.out"
  return $rc
}

cfg_probe() {  # cfg_probe <config> <python-expr over `ag`>
  CFG="$1" EXPR="$2" python3 -c '
import json, os, sys
ag = (json.load(open(os.environ["CFG"])).get("agents") or {})
sys.stdout.write(str(eval(os.environ["EXPR"])))
'
}

validate() {  # validate <box> <config> -> rc, or 99 when the CLI is absent
  command -v openclaw >/dev/null 2>&1 || return 99
  HOME="$1" OPENCLAW_CONFIG_PATH="$2" openclaw config validate >/dev/null 2>&1
}

MODERN='{"agents":{"ownership":"explicit","entries":{
  "main":{"name":"Main","workspace":"~/.openclaw/workspace"},
  "dept-marketing":{"name":"Chief Marketing Officer","workspace":"/stale/path",
    "memory":{"search":{"extraPaths":[],"multimodal":{"enabled":true,"modalities":["all"]},"fallback":"none"}}}}}}'
LEGACY='{"agents":{"list":[
  {"id":"main","name":"Main","workspace":"~/.openclaw/workspace"}]}}'

# ─── T1: MODERN config -- entries only, agents.list never created ────────────
BOX="$WORK/modern"
mkbox "$BOX" "$MODERN" marketing sales video
OUT1="$(runbox "$BOX")" || fail "T1: script exited non-zero: $OUT1"
CFG="$BOX/.openclaw/openclaw.json"

[ "$(cfg_probe "$CFG" "'list' in ag")" = "False" ] \
  || fail "T1: agents.list WAS CREATED on a modern config -- this is the bug. $(cat "$CFG")"
pass "T1: agents.list is NEVER created on a modern (agents.entries) config"

for want in dept-marketing dept-sales dept-video; do
  [ "$(cfg_probe "$CFG" "'$want' in ag['entries']")" = "True" ] \
    || fail "T1: $want was not registered into agents.entries"
done
pass "T1: every department is registered into agents.entries"

[ "$(cfg_probe "$CFG" "[k for k,v in ag['entries'].items() if isinstance(v,dict) and 'id' in v]")" = "[]" ] \
  || fail "T1: an agents.entries value carries an \"id\" key -- agents.entries.<id> rejects it"
pass "T1: no agents.entries value carries an \"id\" key (the key IS the id)"

[ "$(cfg_probe "$CFG" "[k for k,v in ag['entries'].items() if isinstance(v,dict) and 'memorySearch' in v]")" = "[]" ] \
  || fail "T1: an agents.entries value carries a top-level \"memorySearch\" key -- the schema rejects it"
pass "T1: memory search lives at entry.memory.search, not a top-level memorySearch"

[ "$(cfg_probe "$CFG" "ag['entries']['dept-marketing']['memory']['search']['multimodal']['enabled']")" = "False" ] \
  || fail "T1: the multimodal.enabled=false migration did not reach entry.memory.search (a copy was mutated, not the live config)"
[ "$(cfg_probe "$CFG" "ag['entries']['dept-marketing']['memory']['search']['fallback']")" = "openai" ] \
  || fail "T1: the fallback migration did not reach entry.memory.search"
pass "T1: the in-place memory-search migrations reach the LIVE config, not a copy"

# Skill 76 gap (a client roll): a department agent must never be scaffolded with
# multimodal on, or switching memory.search to a text-only embedder (local ollama) makes
# its re-index fail. dept-sales/dept-video are NEW here, so this is the scaffold default.
for want in dept-sales dept-video; do
  [ "$(cfg_probe "$CFG" "ag['entries']['$want']['memory']['search']['multimodal']['enabled']")" = "False" ] \
    || fail "T1: newly scaffolded $want has multimodal.enabled != false"
done
pass "T1: newly scaffolded department agents carry multimodal.enabled=false"

if validate "$BOX" "$CFG"; then
  pass "T1: openclaw config validate returns 0 on the resulting config"
else
  rc=$?
  [ "$rc" = "99" ] && skip "T1: openclaw CLI not on PATH -- validate NOT run (structural checks above still ran)" \
                   || fail "T1: openclaw config validate returned $rc on the resulting config"
fi

# ─── T2: IDEMPOTENCE ─────────────────────────────────────────────────────────
SHA1="$(shasum -a 256 "$CFG" | cut -d' ' -f1)"
# Emulate an older builder: registered canonical agentDir, missing directory.
CANONICAL_AGENT_DIR="$(cfg_probe "$CFG" "ag['entries']['dept-marketing']['agentDir']")"
[[ "$CANONICAL_AGENT_DIR" == "$BOX/"* ]] || fail "T2: fixture runtime escaped sandbox"
rm -rf "$CANONICAL_AGENT_DIR"
runbox "$BOX" >/dev/null || fail "T2: second run exited non-zero"
[ -d "$CANONICAL_AGENT_DIR" ] || fail "T2: existing canonical agentDir not repaired"
SHA2="$(shasum -a 256 "$CFG" | cut -d' ' -f1)"
[ "$SHA1" = "$SHA2" ] || fail "T2: NOT idempotent -- config changed on the second run ($SHA1 -> $SHA2)"
pass "T2: a second run leaves the config byte-identical"

# ─── T3: LEGACY config -- still list, entries never created ──────────────────
BOXL="$WORK/legacy"
mkbox "$BOXL" "$LEGACY" marketing sales
OUT3="$(runbox "$BOXL")" || fail "T3: script exited non-zero: $OUT3"
CFGL="$BOXL/.openclaw/openclaw.json"
[ "$(cfg_probe "$CFGL" "'entries' in ag")" = "False" ] \
  || fail "T3: agents.entries was created on a pre-migration box whose runtime has NO entries reader"
[ "$(cfg_probe "$CFGL" "sorted(a.get('id') for a in ag['list'])")" = "['dept-marketing', 'dept-sales', 'main']" ] \
  || fail "T3: legacy registration did not land in agents.list[] as before: $(cfg_probe "$CFGL" "ag['list']")"
pass "T3: a legacy (agents.list) config still registers into agents.list[] and never gains agents.entries"

# ─── T4: non-conforming slug is normalized, never dropped ────────────────────
BOXN="$WORK/oddslug"
mkbox "$BOXN" "$MODERN" "Sales & Marketing"
OUT4="$(runbox "$BOXN")" || fail "T4: script exited non-zero: $OUT4"
CFGN="$BOXN/.openclaw/openclaw.json"
[ "$(cfg_probe "$CFGN" "'dept-sales-marketing' in ag['entries']")" = "True" ] \
  || fail "T4: a dept folder with characters outside the entries key pattern was DROPPED instead of normalized"
pass "T4: a non-conforming dept slug is normalized to a schema-valid key, never dropped"

# ─── T5: two slugs that normalize to the same id are a LOUD FATAL ────────────
BOXC="$WORK/collide"
mkbox "$BOXC" "$MODERN" "Sales & Marketing" "sales-marketing"
CFGC="$BOXC/.openclaw/openclaw.json"
SHA_PRE="$(shasum -a 256 "$CFGC" | cut -d' ' -f1)"
set +e
OUT5="$(runbox "$BOXC")"; RC5=$?
set -e
[ "$RC5" -ne 0 ] || fail "T5: two departments collapsing to one agent id did NOT fail -- a department would be silently dropped"
echo "$OUT5" | grep -q "both normalize to the agent id" \
  || fail "T5: the collision was not reported by name. Output: $OUT5"
[ "$SHA_PRE" = "$(shasum -a 256 "$CFGC" | cut -d' ' -f1)" ] \
  || fail "T5: the config was mutated on the fatal path (partial write)"
pass "T5: a normalization collision is a loud FATAL naming both departments, with no partial write"

# ─── T6: a single-agent entries config gains agents.ownership="explicit" ─────
# Registering departments is what turns a single-agent config multi-agent, and
# the schema then requires ownership="explicit" (or one legacy default=true
# marker). Without it the config this script just wrote fails validation:
#   x agents.ownership: multi-agent rosters require agents.ownership="explicit"
BOXO="$WORK/ownership"
mkbox "$BOXO" '{"agents":{"entries":{"main":{"name":"Main","workspace":"~/.openclaw/workspace"}}}}' marketing sales
OUT6="$(runbox "$BOXO")" || fail "T6: script exited non-zero: $OUT6"
CFGO="$BOXO/.openclaw/openclaw.json"
[ "$(cfg_probe "$CFGO" "ag.get('ownership')")" = "explicit" ] \
  || fail "T6: agents.ownership was not set on a config this run made multi-agent"
if validate "$BOXO" "$CFGO"; then
  pass "T6: a single-agent entries config gains ownership=explicit and still validates"
else
  rc=$?
  [ "$rc" = "99" ] && skip "T6: openclaw CLI not on PATH -- validate NOT run (ownership key check above still ran)" \
                   || fail "T6: openclaw config validate returned $rc after the ownership write"
fi

# An ownership value that is ALREADY present must never be overwritten.
BOXO2="$WORK/ownership-preserved"
mkbox "$BOXO2" '{"agents":{"ownership":"explicit","entries":{"main":{"name":"Main","workspace":"~/.openclaw/workspace"},"other":{"name":"Other","default":true}}}}' marketing
runbox "$BOXO2" >/dev/null || fail "T6b: script exited non-zero"
[ "$(cfg_probe "$BOXO2/.openclaw/openclaw.json" "ag.get('ownership')")" = "explicit" ] \
  || fail "T6b: an existing agents.ownership value was changed"
pass "T6b: an existing agents.ownership value is preserved untouched"

# ─── T7: core-v1 -- a name is NEVER overwritten, a retired id is NEVER re-created
# WS3/m1: the client's own head name ("Head Of Marketing & Growth - Ana") must
# survive every run on a core-v1 box, and an id the converter's receipt lists
# as retired must never come back from its department folder (which is still on
# disk by design). Fails on main: no receipt is read there, and the build state
# still lists podcast/graphics as departments, so the planner's custom_heads
# names them and they are registered again. Passes on the branch either way --
# before WS1 (custom heads) and after WS1 (shipped names are never custom),
# because the receipt check is independent of both.
BOXCV="$WORK/core-v1"
mkbox "$BOXCV" "$MODERN" marketing presentations podcast graphics sales-partnerships marketing-growth
# The marker that makes this a core-v1 box, plus its client-given head names.
python3 - "$BOXCV/.openclaw/workspace/.workforce-build-state.json" <<'PY'
import json, sys
p = sys.argv[1]
st = json.load(open(p))
st["rosterModel"] = "core-v1"
st["departments"] = [{"slug": s, "name": s.title()}
                     for s in ("marketing", "presentations", "podcast", "graphics",
                               "sales-partnerships", "marketing-growth")]
st["company"] = {"agentNames": {"marketing-growth": "Ana"}}
json.dump(st, open(p, "w"))
PY
# The converter's receipt: graphics and podcast were retired by it.
cat > "$BOXCV/.openclaw/workspace/.core-company-convert.receipt.json" <<'JSON'
{"version": 1, "phase": "convert", "completed": false,
 "added": [{"id": "dept-marketing-growth", "entry": {}}],
 "retired": [{"id": "dept-graphics", "entry": {}, "done": true},
             {"id": "dept-podcast", "entry": {}, "done": true}]}
JSON
# A head already registered under the client's own name, and a model setting
# the client already has on main (must survive: never touch a client's model).
python3 - "$BOXCV/.openclaw/openclaw.json" <<'PY'
import json, sys
p = sys.argv[1]
cfg = json.load(open(p))
cfg["agents"]["entries"]["dept-marketing-growth"] = {
    "name": "Ana - Marketing Lead", "workspace": "~/.openclaw/workspace"}
cfg["agents"]["entries"]["main"]["model"] = "box-default-model"
json.dump(cfg, open(p, "w"), indent=2)
PY
CFGCV="$BOXCV/.openclaw/openclaw.json"
OUT7="$(runbox "$BOXCV")" || fail "T7: script exited non-zero: $OUT7"
[ "$(cfg_probe "$CFGCV" "ag['entries']['dept-marketing-growth']['name']")" = "Ana - Marketing Lead" ] \
  || fail "T7: a core-v1 box OVERWROTE the client's head name"
pass "T7: a core-v1 box never overwrites the client's head name"
for gone in dept-graphics dept-podcast; do
  [ "$(cfg_probe "$CFGCV" "'$gone' in ag['entries']")" = "False" ] \
    || fail "T7: $gone was RE-CREATED although the converter's receipt lists it as retired"
done
pass "T7: an id the receipt lists as retired is never re-created (m1, converted box)"
# A name that is absent entirely is still created (only create, never change).
# sales-partnerships is a STANDARD head with no client-given name in this box's
# build state, so its head name comes from CORE-04's one name function.
[ "$(cfg_probe "$CFGCV" "ag['entries'].get('dept-sales-partnerships', {}).get('name')")" = "Head Of Sales & Partnerships" ] \
  || fail "T7: a head with no name at all did not get one"
pass "T7: a head with no name at all still gets one"

# WS3 item 3: no model, thinkingDefault or provider setting on any agent. The
# box starts with one on `main` and the run must not add a second -- and must
# not strip the client's either.
[ "$(cfg_probe "$CFGCV" "[k for k,v in ag['entries'].items() if isinstance(v,dict) and ({'model','thinkingDefault','provider','models'} & set(v))]")" = "['main']" ] \
  || fail "T7: this run wrote a model/thinkingDefault/provider/models setting onto an agent (only main's pre-existing one may carry one)"
pass "T7: no model, thinkingDefault, provider or models setting is written on any agent"

# ─── T8: folder names that are not departments become NO agents (J1) ─────────
# Fable Dec 21 plan unit J1. On main each of these became dept-<name>
# (observed on client boxes: dept-company, dept-departments, dept-memory,
# dept-total-departments, dept-total-roles). They must
# be skipped on EVERY path -- legacy and core-v1 alike -- and the ordinary
# folder in the control still registers.
BOXJ="$WORK/junk-folders"
mkbox "$BOXJ" "$LEGACY" departments company memory identity-archive runs total-departments total-roles
OUT8="$(runbox "$BOXJ")" || fail "T8: script exited non-zero: $OUT8"
CFGJ="$BOXJ/.openclaw/openclaw.json"
[ "$(cfg_probe "$CFGJ" "[a.get('id') for a in ag['list']]")" = "['main']" ] \
  || fail "T8: a junk folder name became an agent: $(cfg_probe "$CFGJ" "[a.get('id') for a in ag['list']]")"
echo "$OUT8" | grep -q "added 0 agents" \
  || fail "T8: junk-only box did not report 0 agents added: $OUT8"
pass "T8: junk folder names (departments, company, memory, identity-archive, runs, total-departments, total-roles) create zero agents (legacy path)"

BOOLJ="$WORK/junk-folders-control"
mkbox "$BOOLJ" "$LEGACY" marketing departments company
runbox "$BOOLJ" >/dev/null || fail "T8b: script exited non-zero"
[ "$(cfg_probe "$BOOLJ/.openclaw/openclaw.json" "[a.get('id') for a in ag['list']]")" = "['main', 'dept-marketing']" ] \
  || fail "T8b: a real department was dropped by the junk filter: $(cfg_probe "$BOOLJ/.openclaw/openclaw.json" "[a.get('id') for a in ag['list']]")"
pass "T8b: control -- a real department beside junk folders still registers; only the junk names are skipped"

# ─── T9: core-v1 refuses an ours-old role folder (J2) ────────────────────────
# Fable Dec 21 plan unit J2. A role folder healer-marketing must register
# NOTHING on a core-v1 box (one refusal line), while the standard head beside
# it still registers.
BOXJ2="$WORK/core-v1-old-id"
mkbox "$BOXJ2" "$MODERN" healer-marketing marketing-growth cc-sales
python3 - "$BOXJ2/.openclaw/workspace/.workforce-build-state.json" <<'PY'
import json, sys
p = sys.argv[1]
st = json.load(open(p))
st["rosterModel"] = "core-v1"
st["departments"] = [{"slug": "marketing-growth", "name": "Marketing"},
                     {"slug": "healer-marketing", "name": "Healer Marketing"}]
json.dump(st, open(p, "w"))
PY
OUT9="$(runbox "$BOXJ2")" || fail "T9: script exited non-zero: $OUT9"
CFGJ2="$BOXJ2/.openclaw/openclaw.json"
for bad in dept-healer-marketing dept-cc-sales; do
  [ "$(cfg_probe "$CFGJ2" "'$bad' in ag['entries']")" = "False" ] \
    || fail "T9: $bad was REGISTERED on a core-v1 box"
done
[ "$(cfg_probe "$CFGJ2" "'dept-marketing-growth' in ag['entries']")" = "True" ] \
  || fail "T9: the standard head dept-marketing-growth was not registered"
echo "$OUT9" | grep -q "refused dept-healer-marketing" \
  || fail "T9: no refusal line for dept-healer-marketing. Output: $OUT9"
echo "$OUT9" | grep -q "refused dept-cc-sales" \
  || fail "T9: no refusal line for dept-cc-sales. Output: $OUT9"
pass "T9: a core-v1 box refuses ours-old ids (healer-marketing, cc-sales) with one line each; the standard head still registers"

echo ""
echo "All materialize-dept-agents.sh roster-shape tests passed."