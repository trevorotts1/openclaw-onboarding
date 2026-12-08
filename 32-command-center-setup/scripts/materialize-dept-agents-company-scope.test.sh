#!/bin/bash
#
# materialize-dept-agents-company-scope.test.sh
#
# 2026-08-04 "WANTED Woman" incident follow-up. materialize-dept-agents.sh's
# canonical ZHC dept scan used to iterate EVERY company subdirectory under
# zero-human-company/ with no scoping at all:
#
#   for _company_dir in "$_mf_root"/*/; do ...
#
# On an operator/demo box that hosts more than one client's ZHC build side by
# side, that registered ALL of their departments into THIS box's single
# openclaw.json agents.list[] — not just the box's own. This test proves the
# fix: the scan is now scoped to the box's own company slug (resolved from
# .workforce-build-state.json's companySlug/clientSlug, same convention
# run-full-install.sh / seed-workspaces.py already use), and only falls back
# to the old glob-all behavior (with a loud warning) when that slug cannot be
# resolved at all.
#
# Usage:
#   bash 32-command-center-setup/scripts/materialize-dept-agents-company-scope.test.sh
#
# Pass criteria (all must hold):
#   1. bash -n materialize-dept-agents.sh passes.
#   2. With companySlug set in build-state: only THIS box's own company's
#      department folders are scanned/registered; a second company's
#      department folder on the same box is NEVER mentioned.
#   3. Without a resolvable companySlug: the OLD glob-all behavior is
#      preserved (both companies scanned) — no regression for boxes that
#      predate this field — AND a loud warning is printed.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
SCRIPT="$REPO_ROOT/32-command-center-setup/scripts/materialize-dept-agents.sh"

pass() { echo "[PASS] $*"; }
fail() { echo "[FAIL] $*" >&2; exit 1; }

# ─── GUARD: bash -n ───────────────────────────────────────────────────────────
bash -n "$SCRIPT" || fail "bash -n materialize-dept-agents.sh failed"
pass "bash -n materialize-dept-agents.sh passes"

# ─── Hermetic fixture: a fake $HOME with its own .openclaw + ZHC tree ────────
setup_fixture() {
  local tmp
  tmp="$(mktemp -d)"
  mkdir -p "$tmp/.openclaw/workspace"
  echo '{"agents":{"list":[]}}' > "$tmp/.openclaw/openclaw.json"

  # Two DIFFERENT companies' ZHC builds sharing the same box (the hazard case).
  mkdir -p "$tmp/Downloads/openclaw-master-files/zero-human-company/wanted-woman/departments/marketing"
  echo 'role-definition' > "$tmp/Downloads/openclaw-master-files/zero-human-company/wanted-woman/departments/marketing/role-definition.md"
  mkdir -p "$tmp/Downloads/openclaw-master-files/zero-human-company/other-client/departments/legal"
  echo 'role-definition' > "$tmp/Downloads/openclaw-master-files/zero-human-company/other-client/departments/legal/role-definition.md"

  printf '%s' "$tmp"
}

# ─── Test 1: companySlug resolvable — scoped to THIS box's own company ───────
TMP1="$(setup_fixture)"
trap 'rm -rf "$TMP1"' EXIT
printf '{"interviewComplete": true, "companySlug": "wanted-woman"}' > "$TMP1/.openclaw/workspace/.workforce-build-state.json"

OUT1="$(HOME="$TMP1" bash "$SCRIPT" --dry-run 2>&1)" || fail "Test 1: script exited non-zero: $OUT1"

echo "$OUT1" | grep -q "scoping the canonical ZHC dept scan to this box's own company: wanted-woman" \
  || fail "Test 1: expected the company-scope log line, got: $OUT1"
echo "$OUT1" | grep -q "including ZHC dept path:.*wanted-woman/departments" \
  || fail "Test 1: expected wanted-woman's departments path to be scanned, got: $OUT1"
echo "$OUT1" | grep -q "dept-marketing" \
  || fail "Test 1: expected dept-marketing (wanted-woman's own dept) to be discovered, got: $OUT1"
if echo "$OUT1" | grep -qi "other-client\|dept-legal"; then
  fail "Test 1: FOREIGN company 'other-client' / its 'legal' dept leaked into the scan — cross-company glob hazard NOT fixed. Output: $OUT1"
fi
pass "Test 1: company-scoped scan registers ONLY the box's own company's departments (other-client never mentioned)"

rm -rf "$TMP1"
trap - EXIT

# ─── Test 2: no resolvable companySlug — falls back to glob-all (with warning), no regression ──
TMP2="$(setup_fixture)"
trap 'rm -rf "$TMP2"' EXIT
printf '{"interviewComplete": true}' > "$TMP2/.openclaw/workspace/.workforce-build-state.json"

OUT2="$(HOME="$TMP2" bash "$SCRIPT" --dry-run 2>&1)" || fail "Test 2: script exited non-zero: $OUT2"

echo "$OUT2" | grep -qi "could not resolve this box's own company slug" \
  || fail "Test 2: expected the no-slug-resolved warning, got: $OUT2"
echo "$OUT2" | grep -q "dept-marketing" \
  || fail "Test 2: fallback must still discover wanted-woman's marketing dept, got: $OUT2"
echo "$OUT2" | grep -q "dept-legal" \
  || fail "Test 2: fallback (no scoping possible) must preserve the OLD glob-all behavior — other-client's legal dept must still be found, got: $OUT2"
pass "Test 2: with no resolvable company slug, falls back to the old glob-all behavior (no regression) and warns loudly"

rm -rf "$TMP2"
trap - EXIT

# ─── Test 3 (WS3/m2): half-converted box — heads added, receipt shows 10
# retired, the marker has NOT landed. That is exactly the window WS3 names:
# the heads are registered, the receipt records 10 retired specialties, and the
# build state carries no `rosterModel` yet (the converter pops the marker on a
# failed add and writes it only at the end). The retired folders are still on
# disk by design. On main every discovered folder is registered in this state,
# so all 10 come back; on the branch the receipt stops them.
TMP3="$(setup_fixture)"
trap 'rm -rf "$TMP3"' EXIT
# Ten shipped specialty folders still on disk (by design: retire keeps files).
TEN="graphics video audio research crm social-media paid-advertisement engineering content-clips accounting"
for s in $TEN; do
  mkdir -p "$TMP3/Downloads/openclaw-master-files/zero-human-company/wanted-woman/departments/$s"
  echo 'role-definition' > "$TMP3/Downloads/openclaw-master-files/zero-human-company/wanted-woman/departments/$s/role-definition.md"
done
printf '{"interviewComplete": true, "companySlug": "wanted-woman"}' \
  > "$TMP3/.openclaw/workspace/.workforce-build-state.json"
python3 - "$TMP3/.openclaw/workspace/.core-company-convert.receipt.json" $TEN <<'PY'
import json, sys
ten = sys.argv[2:]
json.dump({"version": 1, "phase": "convert", "completed": False,
           "added": [{"id": "dept-marketing-growth", "entry": {}},
                     {"id": "dept-general-task", "entry": {}}],
           "retired": [{"id": "dept-%s" % s, "entry": {}, "done": True} for s in ten]},
          open(sys.argv[1], "w"))
PY
# The heads are already registered and one carries the client's own name.
python3 - "$TMP3/.openclaw/openclaw.json" <<'PY'
import json, sys
p = sys.argv[1]
cfg = json.load(open(p))
cfg["agents"] = {"ownership": "explicit", "entries": {
    "main": {"name": "Main", "workspace": "~/.openclaw/workspace"},
    "dept-marketing-growth": {"name": "Ana - Marketing Lead",
                              "workspace": "~/.openclaw/workspace"},
    "dept-general-task": {"name": "Head Of General",
                          "workspace": "~/.openclaw/workspace"}}}
json.dump(cfg, open(p, "w"), indent=2)
PY
printf '[]' > "$TMP3/cron-jobs.json"
OUT3="$(HOME="$TMP3" OC_CRON_JSON="$TMP3/cron-jobs.json" bash "$SCRIPT" 2>&1)" \
  || fail "Test 3: script exited non-zero: $OUT3"
RC3=0
python3 - "$TMP3/.openclaw/openclaw.json" $TEN <<'PY' || RC3=1
import json, sys
cfg = json.load(open(sys.argv[1]))
entries = cfg["agents"]["entries"]
ten = ["dept-%s" % s for s in sys.argv[2:]]
back = [i for i in ten if i in entries]
if back:
    print("RE-CREATED: %s" % ", ".join(back)); raise SystemExit(1)
if entries["dept-marketing-growth"]["name"] != "Ana - Marketing Lead":
    print("NAME CHANGED: %r" % entries["dept-marketing-growth"]["name"]); raise SystemExit(1)
bad = [k for k, v in entries.items() if isinstance(v, dict)
       and ({"model", "thinkingDefault", "provider"} & set(v))]
if bad:
    print("MODEL SETTING WRITTEN: %s" % bad); raise SystemExit(1)
PY
[ "$RC3" -eq 0 ] || fail "Test 3: m2 failed on the half-converted box (see above). Output: $OUT3"
echo "$OUT3" | grep -q "dept-graphics .*retired by the converter's receipt" \
  || fail "Test 3: a retired id was skipped without saying why. Output: $OUT3"
pass "Test 3: half-converted box (heads added, receipt lists 10 retired, no marker) re-creates none of the 10 and changes no name"

rm -rf "$TMP3"
trap - EXIT

echo ""
echo "All materialize-dept-agents.sh company-scope tests passed."
