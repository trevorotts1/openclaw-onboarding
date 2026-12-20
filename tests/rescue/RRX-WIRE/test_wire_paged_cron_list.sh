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
if argv[:2] == ["cron", "list"]:
    mode = os.environ["RR_STUB_MODE"]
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
    RR_STUB_LOG="$1/argv.jsonl" RR_STUB_MODE="$2" HOME="$1" PATH="$1/bin:$PATH" \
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

echo "pass=$PASS fail=$FAIL"
[ "$FAIL" -eq 0 ]
