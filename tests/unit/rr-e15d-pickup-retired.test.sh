#!/usr/bin/env bash
# tests/unit/rr-e15d-pickup-retired.test.sh
#
# DEC6 RR-E15d. The 2-minute pick-up client and its helpers are gone (Trevor
# ordered the pick-up job and its tests removed, 7E). This test pins what this
# unit is responsible for; it fails on main (where the files exist and are
# referenced) and passes on the head.
#
# What it asserts:
#   A. the pick-up half is gone from the tree
#   B. nothing that remains in the tree refers to it
#   C. the installer's own required-file list no longer demands it, and its
#      selftest still discriminates (a green that cannot go red is not a check)
#   D. the gates/tests that were removed with it are gone, and the gates that
#      remain are recorded in fast-guards.json with no dangling entry
#   E. the SENDING half is untouched and still carries its own weight
#
# Hermetic: reads the repository only. HOME is a temp dir. No network.

set -uo pipefail
REPO="${REPO:-$(cd "$(dirname "$0")/../.." && pwd)}"
cd "$REPO" || { echo "FATAL: cannot cd to $REPO"; exit 2; }
# Hermetic HOME: delete only the folder mktemp just made, and only when it is
# non-empty and under the temp root. `trap 'rm -rf "$HOME"'` deleted the REAL
# home on 2026-12-07 whenever mktemp failed and HOME was never replaced.
TEST_HOME="$(mktemp -d)" || { echo "FATAL: cannot mktemp"; exit 2; }
export HOME="$TEST_HOME"
trap 'case "$TEST_HOME" in ""|/) ;; *) [ -d "$TEST_HOME" ] && rm -rf "$TEST_HOME" ;; esac' EXIT

PASS=0; FAIL=0
ok()  { PASS=$((PASS+1)); echo "  ok $*"; }
bad() { FAIL=$((FAIL+1)); echo "  FAIL $*"; }

echo "--- A. the pick-up half is gone"
for f in \
  65-rescue-receiver/rescue-poll.sh \
  65-rescue-receiver/rescue-notification.py \
  65-rescue-receiver/rr_owner_message.py \
  65-rescue-receiver/rr_journal_check.py \
  65-rescue-receiver/rr_e2e_canary.py \
  shared-utils/rescue-supervise.py ; do
  [ ! -e "$f" ] && ok "deleted: $f" || bad "still present: $f"
done
for d in tests/rescue/RR-004 tests/rescue/RR-008 tests/rescue/RR-021 \
         tests/rescue/RR-025 tests/rescue/RR-026 tests/rescue/RR-029 \
         tests/rescue/RRX-POLL ; do
  [ ! -e "$d" ] && ok "deleted folder: $d" || bad "still present: $d"
done

echo "--- B. nothing kept refers to the pick-up half"
# The poll's own name may still appear where RR-E15a owns the line (wire.sh,
# the readiness engine, its tests and the history files); everywhere else it
# must be gone. N6 exception: the retired shared-utils ledger, its reconciler
# tests and the N6 guard name rescue-supervise.py only to prove the removed
# file is quarantined from boxes — the file itself stays deleted (section A).
REF_RE='rescue-poll|rescue-notification|rr_owner_message|rr_journal_check|rr_e2e_canary|rescue-supervise'
hits="$(git grep -n -I -E "$REF_RE" -- . \
        ':!evidence/' ':!run/' ':!*CHANGELOG.md' \
        ':!65-rescue-receiver/wire.sh' ':!65-rescue-receiver/rr-readiness.sh' \
        ':!shared-utils/rr-readiness.sh' ':!shared-utils/rescue-env.sh' \
        ':!shared-utils/_retired-shared-utils.json' \
        ':!shared-utils/test_reconcile_orphan_shared_utils.py' \
        ':!tests/unit/dec9-n6-retired-shared-utils-really-quarantine.test.sh' \
        ':!scripts/ci/fast-guards.d/dec9-n6-retired-shared-utils-guard.sh' \
        ':!tests/rescue/RR-028/' ':!tests/unit/rr-e15d-pickup-retired.test.sh' \
        ':!working/dec8-ws25/25-c/packets/main-red-fix2-4158.md' 2>/dev/null)"
[ -z "$hits" ] && ok "no kept file refers to a removed script" || { bad "kept files still refer to removed scripts"; echo "$hits" | head -10; }
# the retired intake route the pick-up client polled
v2="$(git grep -n -I 'rr-v2-receiver' -- . ':!evidence/' ':!*CHANGELOG.md' ':!tests/unit/rr-e15d-pickup-retired.test.sh' 2>/dev/null)"
[ -z "$v2" ] && ok "no reference to /webhook/rr-v2-receiver" || bad "rr-v2-receiver still referenced: $v2"

echo "--- C. the installer stops requiring it, and still rejects a bad tree"
IV=65-rescue-receiver/rr_install_verify.py
[ -f "$IV" ] && ok "installer still exists (wire.sh calls it)" || bad "installer missing"
iv_hits="$(grep -nE "rescue-poll|rescue-notification|rescue-supervise|rr_journal_check|rr_owner_message" "$IV" || true)"
[ -z "$iv_hits" ] && ok "installer requires none of the removed files" || { bad "installer still requires removed files"; echo "$iv_hits"; }
out="$(timeout 120 python3 -I "$IV" --selftest 2>&1)"; rc=$?
[ "$rc" -eq 0 ] && echo "$out" | grep -q 'selftest PASS' \
  && ok "installer selftest PASS (it still fails an empty/corrupt required file)" \
  || bad "installer selftest rc=$rc out=$out"

echo "--- D. gates and their registration"
for f in \
  .github/workflows/rescue-rangers-rr025-rr026-gates.yml \
  .github/workflows/rescue-rangers-rr029-notifications.yml \
  scripts/ci/fast-guards.d/rescue-rangers-rr025-rr026-gates.sh \
  scripts/ci/fast-guards.d/rescue-rangers-rr029-notifications.sh \
  tests/unit/rescue-contract-rr013.test.py \
  tests/unit/rescue-contract-rr014.test.py \
  tests/unit/rr027-no-credential-in-child-env.test.sh ; do
  [ ! -e "$f" ] && ok "removed: $f" || bad "still present: $f"
done
python3 - "$REPO" <<'PY'
import json,os,sys
repo=sys.argv[1]
d=json.load(open(os.path.join(repo,"scripts/ci/fast-guards.json")))
names=[e["name"] for e in d]
bad=[]
for e in d:
    s=e.get("script")
    if s and not os.path.isfile(os.path.join(repo,s)):
        bad.append("entry %s names a missing script %s" % (e["name"],s))
for gone in ("rescue-rangers-rr025-rr026-gates","rescue-rangers-rr029-notifications"):
    if gone in names: bad.append("entry still registered: %s" % gone)
for e in d:
    for ev in ("push","pull_request"):
        n=(e.get("events") or {}).get(ev) or {}
        for p in (n.get("paths") or []):
            for dead in ("65-rescue-receiver/rescue-poll.sh","shared-utils/rescue-supervise.py",
                         "tests/rescue/RR-004/**","tests/rescue/RR-025/**","tests/rescue/RR-026/**",
                         "tests/rescue/RR-029/**"):
                if p==dead: bad.append("entry %s still watches %s" % (e["name"],dead))
print("  ok every registered guard names a script that exists, and no entry watches a removed file"
      if not bad else "  FAIL " + "; ".join(bad[:6]))
sys.exit(1 if bad else 0)
PY
[ $? -eq 0 ] && PASS=$((PASS+1)) || FAIL=$((FAIL+1))

echo "--- E. the sending half is intact and still works"
for f in \
  65-rescue-receiver/rr_escalate.py \
  65-rescue-receiver/rr_intake_classify.py \
  65-rescue-receiver/rr-intake-auth-check.sh \
  65-rescue-receiver/wire.sh \
  65-rescue-receiver/rr-readiness.sh \
  shared-utils/rescue-env.sh \
  shared-utils/rr-readiness.sh ; do
  [ -s "$f" ] && ok "kept: $f" || bad "missing or empty: $f"
done
for c in send flush resolve status selftest ; do
  python3 -I 65-rescue-receiver/rr_escalate.py "$c" --help >/dev/null 2>&1 \
    && ok "rr_escalate.py keeps its '$c' sub-command" \
    || bad "rr_escalate.py lost the '$c' sub-command"
done
esout="$(timeout 120 python3 -I 65-rescue-receiver/rr_escalate.py selftest 2>&1)"
echo "$esout" | grep -q 'selftest PASS' \
  && ok "rr_escalate.py selftest PASS (the one command still works)" \
  || bad "rr_escalate.py selftest failed: $esout"

echo
echo "RESULT: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
