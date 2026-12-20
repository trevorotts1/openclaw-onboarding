#!/usr/bin/env bash
# =============================================================================
# tests/rescue/RRX-WIRE/test_wire_paged_cron_list.sh
# =============================================================================
# Beverly Sanders' box held 24 copies of rr-escalate-flush (and 27 of
# rr-intake-auth-check). wire.sh decided "absent" from ONE unfiltered
# `cron list`, which is a page of at most 200 jobs; the box held 375, so the
# existing job sat past the page and every roll added another copy.
#
# The REAL wire.sh runs against a stub `openclaw` whose `cron list` behaves like
# a paged gateway: with --query it answers only the matching jobs; without it,
# only the first 200 of 375 jobs and hasMore=true.
#   K1  CONTROL: an empty list -> both jobs ARE added (the recorder sees adds).
#   P1  both jobs exist past page one -> NOTHING is added (--query finds them).
#   P2  a CLI that ignores --query and answers a truncated page -> NOTHING is
#       added (incomplete page = UNKNOWN, never "absent").
# STATEFUL stub (store mode: add/edit really change a job store, 240 fillers so
# the plain list is always a truncated page):
#   S1  two installs in a row on a box without the jobs -> exactly ONE copy each.
#   S2  an existing flush job with an old schedule/command/delivery, switched
#       OFF -> rewritten in place (same id, still off), nothing added; a current
#       intake job is left untouched.
#   S3  a re-run once everything is current -> no add and no edit at all.
#   S4  three copies of each name (+ a similar-name job) -> one left each, the
#       newest ENABLED one; the similar-name job is untouched; nothing added.
#   S5  the same duplicates but the list is a truncated page (count UNKNOWN)
#       -> nothing removed.
# Hermetic: temp dir only, synthetic values. Exit 0 = pass, 1 = failure.
# =============================================================================
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$HERE/../../.." && pwd)"
RECEIVER="$REPO_ROOT/65-rescue-receiver"

PASS=0; FAIL=0
pass() { echo "  PASS: $1"; PASS=$((PASS+1)); }
fail() { echo "  FAIL: $1"; FAIL=$((FAIL+1)); }

echo "=== test_wire_paged_cron_list.sh ==="
WORK="$(mktemp -d "${TMPDIR:-/tmp}/rr-paged.XXXXXX")" || exit 1
trap 'rm -rf "$WORK"' EXIT

# make_box <dir> <mode>: mode = empty | paged | paged-noquery
make_box() {
  _box="$1"; _oc="$_box/.openclaw"
  mkdir -p "$_oc/skills/65-rescue-receiver" "$_oc/skills/shared-utils" "$_oc/secrets" "$_oc/state" "$_box/bin"
  cp "$RECEIVER/wire.sh" "$RECEIVER/rr-intake-auth-check.sh" "$RECEIVER/rr_escalate.py" "$_oc/skills/65-rescue-receiver/"
  cp "$REPO_ROOT/shared-utils/rescue-env.sh" "$_oc/skills/shared-utils/"
  printf 'RR_RECEIVER_URL=http://127.0.0.1:1/rr\nRR_BOX_SLUG=box-synthetic\n' > "$_oc/secrets/.env"
  chmod 600 "$_oc/secrets/.env"
  cat > "$_box/bin/openclaw" <<'SH'
#!/usr/bin/env python3
import json, os, sys
argv = sys.argv[1:]
with open(os.environ["RR_STUB_LOG"], "a", encoding="utf-8") as fh:
    fh.write(json.dumps(argv) + "\n")
def opt(k):
    return argv[argv.index(k) + 1] if k in argv else None
mode = os.environ["RR_STUB_MODE"]
if mode == "store":
    st = os.environ["RR_STUB_STORE"]
    jobs = json.load(open(st))
    if argv[:2] == ["cron", "add"]:
        jobs.append({"id": "new-%d" % len(jobs), "name": opt("--name"), "enabled": True,
                     "schedule": {"kind": "cron", "expr": opt("--cron")},
                     "payload": {"kind": "command", "argv": ["sh", "-lc", opt("--command")]},
                     "delivery": {"mode": "none" if "--no-deliver" in argv else "announce"}})
    elif argv[:2] == ["cron", "edit"]:
        j = [j for j in jobs if j["id"] == argv[2]][0]
        if opt("--cron"): j["schedule"] = {"kind": "cron", "expr": opt("--cron")}
        if opt("--command"): j["payload"] = {"kind": "command", "argv": ["sh", "-lc", opt("--command")]}
        if "--no-deliver" in argv: j["delivery"] = {"mode": "none"}
        if "--enable" in argv: j["enabled"] = True
        if "--disable" in argv: j["enabled"] = False
    elif argv[:2] == ["cron", "rm"]:
        jobs = [j for j in jobs if j["id"] != argv[2]]
    elif argv[:2] == ["cron", "list"]:
        q = opt("--query") if not os.environ.get("RR_STUB_NOQUERY") else None
        hit = [j for j in jobs if q in j["name"]] if q else jobs[:200]
        print(json.dumps({"jobs": hit, "total": len(hit) if q else len(jobs), "hasMore": not q and len(jobs) > 200}))
    json.dump(jobs, open(st, "w"))
    sys.exit(0)
if argv[:2] == ["cron", "list"]:
    if mode == "empty":
        print(json.dumps({"jobs": []})); sys.exit(0)
    jobs = [{"id": "f%03d" % i, "name": "filler-%d" % i, "enabled": True} for i in range(240)]
    jobs += [{"id": "auth-1", "name": "rr-intake-auth-check", "enabled": True},
             {"id": "flush-1", "name": "rr-escalate-flush", "enabled": True}]
    total = len(jobs)
    q = argv[argv.index("--query") + 1] if "--query" in argv else None
    if q is not None and mode == "paged":
        hit = [j for j in jobs if q in j["name"]]
        print(json.dumps({"jobs": hit, "total": len(hit), "offset": 0, "limit": 200, "hasMore": False, "nextOffset": None}))
    else:
        print(json.dumps({"jobs": jobs[:200], "total": total, "offset": 0, "limit": 200, "hasMore": True, "nextOffset": 200}))
sys.exit(0)
SH
  chmod +x "$_box/bin/openclaw"; : > "$_box/argv.jsonl"
}

run_wire() { # <box> <mode>
  env RR_ROOT="$1/.openclaw" OC_CONFIG_ROOT="$1/.openclaw" OC_PLATFORM=mac OC_TARGET_MODE=launchd \
    OC_TARGET_ID=ai.openclaw.gateway OC_SERVICE_LABEL=ai.openclaw.gateway OC_SKIP_CLI_PROBE=1 \
    RR_STUB_NOQUERY="${RR_STUB_NOQUERY:-}" RR_STUB_LOG="$1/argv.jsonl" RR_STUB_MODE="$2" RR_STUB_STORE="$1/store.json" HOME="$1" PATH="$1/bin:$PATH" \
    bash "$1/.openclaw/skills/65-rescue-receiver/wire.sh" 2>&1
}

adds() { # <argv.jsonl> <name> -> number of `cron add` calls naming it
  RR_LOG="$1" RR_NAME="$2" python3 -c '
import json,os
n=0
for l in open(os.environ["RR_LOG"]):
    c=json.loads(l)
    if c[:2]==["cron","add"] and os.environ["RR_NAME"] in c: n+=1
print(n)'
}

check() { # <label> <mode> <expect-intake> <expect-flush>
  _b="$WORK/$1"; make_box "$_b"; run_wire "$_b" "$2" >/dev/null
  _ai="$(adds "$_b/argv.jsonl" rr-intake-auth-check)"; _af="$(adds "$_b/argv.jsonl" rr-escalate-flush)"
  if [ "$_ai" = "$3" ] && [ "$_af" = "$4" ]; then
    pass "$1: intake adds=$_ai flush adds=$_af"
  else
    fail "$1: expected intake adds=$3 flush adds=$4, got intake=$_ai flush=$_af"
  fi
}

check K1-control-empty-list empty 1 1
check P1-jobs-past-page-one paged 0 0
check P2-truncated-page-is-unknown paged-noquery 0 0

# ---- stateful store --------------------------------------------------------
calls() { # <argv.jsonl> <verb> -> number of `cron <verb>` calls
  RR_LOG="$1" RR_VERB="$2" python3 -c '
import json,os
print(sum(1 for l in open(os.environ["RR_LOG"]) if json.loads(l)[:2]==["cron",os.environ["RR_VERB"]]))'
}
jobs_named() { # <store> <name> -> "id enabled expr|command|delivery" per job
  RR_ST="$1" RR_NAME="$2" python3 -c '
import json,os
for j in json.load(open(os.environ["RR_ST"])):
    if j["name"]==os.environ["RR_NAME"]:
        print(j["id"], j["enabled"], "%s|%s|%s" % (j["schedule"]["expr"], j["payload"]["argv"][2], j["delivery"]["mode"]))'
}
seed_store() { # <box> <extra-jobs-json>
  RR_ST="$1/store.json" RR_EXTRA="$2" python3 -c '
import json,os
j=[{"id":"f%03d"%i,"name":"filler-%d"%i,"enabled":True,"schedule":{"kind":"cron","expr":"0 0 * * *"},"payload":{"kind":"command","argv":["sh","-lc","true"]},"delivery":{"mode":"none"}} for i in range(240)]
json.dump(j+json.loads(os.environ["RR_EXTRA"]),open(os.environ["RR_ST"],"w"))'
}

B="$WORK/S1"; make_box "$B"; seed_store "$B" '[]'
run_wire "$B" store >/dev/null; run_wire "$B" store >/dev/null
_nf="$(jobs_named "$B/store.json" rr-escalate-flush | wc -l | tr -d ' ')"
_ni="$(jobs_named "$B/store.json" rr-intake-auth-check | wc -l | tr -d ' ')"
[ "$_nf" = 1 ] && [ "$_ni" = 1 ] \
  && pass "S1: two installs leave exactly one flush ($_nf) and one intake ($_ni)" \
  || fail "S1: after two installs flush=$_nf intake=$_ni (want 1 and 1)"

B="$WORK/S2"; make_box "$B"; OCD="$B/.openclaw"
FLUSH_WANT="*/5 * * * *|python3 $OCD/skills/65-rescue-receiver/rr_escalate.py flush|none"
AUTH_WANT="23 7 * * *|bash $OCD/skills/65-rescue-receiver/rr-intake-auth-check.sh|none"
seed_store "$B" '[{"id":"flush-old","name":"rr-escalate-flush","enabled":false,"schedule":{"kind":"cron","expr":"*/10 * * * *"},"payload":{"kind":"command","argv":["sh","-lc","python3 /old/rr_escalate.py flush"]},"delivery":{"mode":"announce"}},
 {"id":"auth-cur","name":"rr-intake-auth-check","enabled":true,"schedule":{"kind":"cron","expr":"23 7 * * *"},"payload":{"kind":"command","argv":["sh","-lc","bash '"$OCD"'/skills/65-rescue-receiver/rr-intake-auth-check.sh"]},"delivery":{"mode":"none"}}]'
run_wire "$B" store >/dev/null
[ "$(jobs_named "$B/store.json" rr-escalate-flush)" = "flush-old False $FLUSH_WANT" ] \
  && pass "S2: a changed flush job is updated in place (same id, still off)" \
  || fail "S2: flush job after install: $(jobs_named "$B/store.json" rr-escalate-flush)"
[ "$(calls "$B/argv.jsonl" add)" = 0 ] && [ "$(jobs_named "$B/store.json" rr-intake-auth-check)" = "auth-cur True $AUTH_WANT" ] \
  && pass "S2: nothing added and the current intake job is untouched" \
  || fail "S2: adds=$(calls "$B/argv.jsonl" add) intake=$(jobs_named "$B/store.json" rr-intake-auth-check)"

: > "$B/argv.jsonl"; run_wire "$B" store >/dev/null
[ "$(calls "$B/argv.jsonl" add)" = 0 ] && [ "$(calls "$B/argv.jsonl" edit)" = 0 ] \
  && pass "S3: a re-run on current jobs adds nothing and edits nothing" \
  || fail "S3: re-run made adds=$(calls "$B/argv.jsonl" add) edits=$(calls "$B/argv.jsonl" edit)"

# ---- duplicates ------------------------------------------------------------
dup() { # <id> <name> <enabled> <createdAtMs> <expr> <command> <delivery>
  printf '{"id":"%s","name":"%s","enabled":%s,"createdAtMs":%s,"schedule":{"kind":"cron","expr":"%s"},"payload":{"kind":"command","argv":["sh","-lc","%s"]},"delivery":{"mode":"%s"}}' "$@"
}
mk_dups() { # <box> -> store with 3 copies of each name + similar-name jobs, dups listed FIRST
  OCD="$1/.openclaw"; FC="python3 $OCD/skills/65-rescue-receiver/rr_escalate.py flush"; AC="bash $OCD/skills/65-rescue-receiver/rr-intake-auth-check.sh"
  _x="[$(dup f-old rr-escalate-flush true 100 '*/5 * * * *' "$FC" none),$(dup f-new-off rr-escalate-flush false 300 '*/5 * * * *' "$FC" none),$(dup f-mid rr-escalate-flush true 200 '*/5 * * * *' "$FC" none),
$(dup a-old rr-intake-auth-check true 100 '23 7 * * *' "$AC" none),$(dup a-new-off rr-intake-auth-check false 300 '23 7 * * *' "$AC" none),$(dup a-mid rr-intake-auth-check true 200 '23 7 * * *' "$AC" none),
$(dup similar-1 rr-escalate-flush-extra true 50 '0 1 * * *' true none),$(dup similar-2 my-rr-intake-auth-check true 60 '0 2 * * *' true none)]"
  RR_ST="$1/store.json" RR_X="$_x" python3 -c '
import json,os
f=[{"id":"f%03d"%i,"name":"filler-%d"%i,"enabled":True,"schedule":{"kind":"cron","expr":"0 0 * * *"},"payload":{"kind":"command","argv":["sh","-lc","true"]},"delivery":{"mode":"none"}} for i in range(240)]
json.dump(json.loads(os.environ["RR_X"])+f,open(os.environ["RR_ST"],"w"))'
}
ids() { RR_ST="$1" python3 -c '
import json,os
print(" ".join(sorted(j["id"] for j in json.load(open(os.environ["RR_ST"])) if "rr-" in j["name"])))'; }

B="$WORK/S4"; make_box "$B"; mk_dups "$B"; run_wire "$B" store >/dev/null
[ "$(ids "$B/store.json")" = "a-mid f-mid similar-1 similar-2" ] && [ "$(calls "$B/argv.jsonl" add)" = 0 ] \
  && pass "S4: 3 copies -> 1 each (newest enabled), similar names untouched, nothing added" \
  || fail "S4: left: $(ids "$B/store.json") adds=$(calls "$B/argv.jsonl" add)"

B="$WORK/S5"; make_box "$B"; mk_dups "$B"; RR_STUB_NOQUERY=1 run_wire "$B" store >/dev/null
[ "$(calls "$B/argv.jsonl" rm)" = 0 ] && [ "$(ids "$B/store.json" | wc -w | tr -d ' ')" = 8 ] \
  && pass "S5: unknown (truncated) count -> nothing removed" \
  || fail "S5: rm calls=$(calls "$B/argv.jsonl" rm) left: $(ids "$B/store.json")"

echo "pass=$PASS fail=$FAIL"
[ "$FAIL" -eq 0 ]
