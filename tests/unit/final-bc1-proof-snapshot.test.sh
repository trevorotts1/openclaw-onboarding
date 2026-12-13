#!/usr/bin/env bash
# final-bc1-proof-snapshot (BC1): the roll runs consolidation-proof.py
# snapshot BEFORE the convert step, idempotently, and a snapshot failure
# blocks the convert with an honest record word instead of converting into
# a box whose verify can never run (verify reads UNREAD rc=2 with no
# --before snapshot).
#
# Sources the REAL oc_convert_core_company + _oc_proof_* helpers out of the
# checkout's update-skills.sh and drives them with a scripted converter and
# a scripted consolidation-proof.py. No real box, no gateway, no network.
#
# Fails on pre-BC1 main: no _oc_proof_snapshot_before_convert exists, no
# state-snapshots file is written, and a missing proof script never blocks
# the convert.
set -u
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
US="${US_OVERRIDE:-$REPO/update-skills.sh}"
T="$(mktemp -d "${TMPDIR:-/tmp}/bc1-proof-snapshot.XXXXXX")" || { echo "FAIL no temp dir"; exit 1; }
cleanup() { [ -n "$T" ] && [ -d "$T" ] && rm -rf "$T"; }
trap cleanup EXIT
fail=0
ok() { echo "PASS $1"; }
bad() { echo "FAIL $1"; fail=1; }

extract_block() {
  awk -v b="$1" -v e="$2" 'index($0, b) == 1 { f = 1 } f { print } f && index($0, e) == 1 { exit }' "$US"
}
extract_fn() {
  awk -v n="$1" 'index($0, n "() {") == 1 { f = 1 } f { print } f && /^\}$/ { exit }' "$US"
}

mkdir -p "$T/skills/23-ai-workforce-blueprint/scripts" "$T/skills/scripts" "$T/bin" "$T/box/logs" "$T/home" "$T/tmp"
printf '#!/usr/bin/env bash\nexit 0\n' > "$T/bin/openclaw"
chmod +x "$T/bin/openclaw"

# Scripted converter: plan says work; --apply records the call.
cat > "$T/skills/23-ai-workforce-blueprint/scripts/core-company-convert.py" <<'EOF'
#!/usr/bin/env python3
import os, sys
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write("convert " + " ".join(sys.argv[1:]) + "\n")
if "--apply" in sys.argv:
    print("core-convert: STATUS=consolidated live=10 expected=10 added=0 retired=0 kept=0 reason=-")
    raise SystemExit(0)
if os.environ.get("FAKE_PLAN_CONSOLIDATED"):
    print("core-convert: STATUS=consolidated live=10 expected=10 added=0 retired=0 kept=0 reason=-")
    raise SystemExit(0)
print("core-convert: STATUS=work live=54 expected=10 added=0 retired=0 kept=0 reason=-")
raise SystemExit(1)
EOF
chmod +x "$T/skills/23-ai-workforce-blueprint/scripts/core-company-convert.py"

# Scripted consolidation-proof.py: snapshot writes a valid proof file and
# appends to the same log so ordering vs convert --apply is observable.
# PROOF_FAIL_RC=1 makes snapshot exit 1 without writing.
cat > "$T/skills/scripts/consolidation-proof.py" <<'EOF'
#!/usr/bin/env python3
import json, os, sys
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write("proof " + " ".join(sys.argv[1:]) + "\n")
if os.environ.get("PROOF_FAIL_RC"):
    print("snapshot failed (scripted)", file=sys.stderr)
    raise SystemExit(int(os.environ["PROOF_FAIL_RC"]))
out = sys.argv[sys.argv.index("--out") + 1]
with open(out, "w") as fh:
    json.dump({"tool": "consolidation-proof", "version": 1, "mode": "snapshot", "cc": {"status": "ok", "db_path": "/fake/cc.db"}}, fh)
print("consolidation-proof: snapshot written to " + out)
raise SystemExit(0)
EOF
chmod +x "$T/skills/scripts/consolidation-proof.py"

# N1O: updater writes updater-before-<tag-or-timestamp>.json ONLY.
snap_glob() { ls "$T"/box/state-snapshots/updater-before-*.json 2>/dev/null | head -1; }
TODAY="$(date -u +%Y%m%d)"
SNAP=""

run_convert() {
  # rest = KEY=VAL env for the run
  { echo 'set -u'
    echo '_OC_RUN_RECORD_STARTED_AT=""; _OC_RUN_RECORD_ARMED=1'
    extract_block '#=== BEGIN ONB-RUNRECORD ===' '#=== END ONB-RUNRECORD ==='
    extract_fn _oc_cc_field
    extract_fn _oc_proof_valid
    extract_fn _oc_proof_snapshot_before_convert
    extract_fn oc_convert_core_company
    echo 'oc_convert_core_company convert'
    echo 'oc_run_record_write running ""'
    echo 'oc_run_record_write finished 0'
  } > "$T/step.sh"
  rm -f "$T/box/logs/.update-warnings-"* 2>/dev/null || true
  rm -f "$T/skills/.onboarding-last-run.json"
  env -i HOME="$T/home" TMPDIR="$T/tmp" PATH="$T/bin:$PATH" \
    SKILLS_DIR="$T/skills" OC_CONFIG="$T/box" LOG_FILE="$T/roll.log" \
    OC_CORE_COMPANY=full FAKE_LOG="$T/fake.log" \
    "$@" bash "$T/step.sh" 2>&1
}

record_word() {
  python3 -I - "$T/skills/.onboarding-last-run.json" <<'PY'
import json, sys
try:
    rec = json.load(open(sys.argv[1]))
except (OSError, ValueError):
    raise SystemExit(0)
print((rec.get("coreCompany") or {}).get("status") or "")
PY
}
warn_word() {
  python3 -I - "$T/skills/.onboarding-last-run.json" <<'PY'
import json, sys
try:
    rec = json.load(open(sys.argv[1]))
except (OSError, ValueError):
    raise SystemExit(0)
for row in rec.get("warnings") or []:
    if isinstance(row, dict) and row.get("step") == "core-company":
        print(row.get("word") or "")
        break
PY
}

# ---- B1: missing snapshot -> created BEFORE convert --apply -----------------
: > "$T/fake.log"
rm -rf "$T/box/state-snapshots"
OUT="$(run_convert)"
SNAP="$(snap_glob)"
if [ -n "$SNAP" ] && [ -f "$SNAP" ] && python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1])); sys.exit(0 if d.get("tool")=="consolidation-proof" and d.get("mode")=="snapshot" else 1)' "$SNAP"; then
  ok "B1a valid proof snapshot written at $SNAP"
else
  bad "B1a no valid proof snapshot at $SNAP (out: $(printf '%s' "$OUT" | tail -2 | tr '\n' ' '))"
fi
PROOF_LINE="$(grep -n '^proof snapshot' "$T/fake.log" 2>/dev/null | head -1 | cut -d: -f1)"
APPLY_LINE="$(grep -n -- '--apply' "$T/fake.log" 2>/dev/null | head -1 | cut -d: -f1)"
if [ -n "$PROOF_LINE" ] && [ -n "$APPLY_LINE" ] && [ "$PROOF_LINE" -lt "$APPLY_LINE" ]; then
  ok "B1b snapshot ran before convert --apply (proof line $PROOF_LINE < apply line $APPLY_LINE)"
else
  bad "B1b ordering wrong (proof='${PROOF_LINE:-none}' apply='${APPLY_LINE:-none}'); log: $(tr '\n' ';' < "$T/fake.log")"
fi

# ---- B2: existing valid snapshot is kept, never overwritten -----------------
SNAP="$T/box/state-snapshots/updater-before-bc1test.json"
mkdir -p "$T/box/state-snapshots"
printf '{"tool":"consolidation-proof","mode":"snapshot","cc":{"status":"ok","db_path":"/fake/cc.db"},"marker":"KEEP-ME"}\n' > "$SNAP"
: > "$T/fake.log"
OUT="$(run_convert BFR_ROLL_TAG=bc1test)"
if grep -q 'KEEP-ME' "$SNAP" && ! grep -q '^proof ' "$T/fake.log"; then
  ok "B2 valid same-day snapshot kept verbatim, snapshot not re-run"
else
  bad "B2 valid snapshot was overwritten or re-taken: $(cat "$SNAP" 2>/dev/null | head -c 120)"
fi

# ---- B3: invalid existing snapshot is replaced ------------------------------
printf '{"not":"a proof snapshot"}\n' > "$SNAP"
: > "$T/fake.log"
OUT="$(run_convert BFR_ROLL_TAG=bc1test)"
if python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1])); sys.exit(0 if d.get("tool")=="consolidation-proof" and d.get("mode")=="snapshot" else 1)' "$SNAP" \
   && grep -q '^proof ' "$T/fake.log"; then
  ok "B3 invalid same-day snapshot replaced by a fresh valid one"
else
  bad "B3 invalid snapshot not replaced: $(cat "$SNAP" 2>/dev/null | head -c 120)"
fi

# ---- B4: snapshot failure blocks convert, record names it -------------------
rm -rf "$T/box/state-snapshots"
: > "$T/fake.log"
OUT="$(run_convert PROOF_FAIL_RC=1)"
REC="$(record_word)"; WRN="$(warn_word)"
if ! grep -q -- '--apply' "$T/fake.log" && [ "$REC" = "proof-snapshot-failed" ] && [ "$WRN" = "proof-snapshot-failed" ]; then
  ok "B4 snapshot failure blocks convert --apply with proof-snapshot-failed in record + warning"
else
  bad "B4 failure swallowed (record='$REC' warning='$WRN' log: $(tr '\n' ';' < "$T/fake.log"))"
fi

# ---- B5: missing proof script blocks convert too -----------------------------
mv "$T/skills/scripts/consolidation-proof.py" "$T/proof-off.py"
rm -rf "$T/box/state-snapshots"
: > "$T/fake.log"
OUT="$(run_convert)"
REC="$(record_word)"
mv "$T/proof-off.py" "$T/skills/scripts/consolidation-proof.py"
if ! grep -q -- '--apply' "$T/fake.log" && [ "$REC" = "proof-snapshot-failed" ]; then
  ok "B5 missing consolidation-proof.py blocks convert (never converts into an unverifiable box)"
else
  bad "B5 missing proof script still converted (record='$REC')"
fi

# ---- B6 (B4): pre-H1 same-day snapshot (cc ok, no db_path) is replaced ------
mkdir -p "$(dirname "$SNAP")"
printf '{"tool":"consolidation-proof","mode":"snapshot","cc":{"status":"ok"}}\n' > "$SNAP"
: > "$T/fake.log"
OUT="$(run_convert BFR_ROLL_TAG=bc1test)"
if grep -q '^proof ' "$T/fake.log" \
   && python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1])); cc=d.get("cc") or {}; sys.exit(0 if cc.get("db_path") else 1)' "$SNAP"; then
  ok "B6 pre-H1 snapshot without db_path pin replaced by fresh pinned snapshot"
else
  bad "B6 pre-H1 snapshot kept (log: $(tr '\n' ';' < "$T/fake.log")); snap: $(cat "$SNAP" 2>/dev/null | head -c 160)"
fi

# ---- B7 (C2R): roll tag names the snapshot; already-consolidated still snapshots ----
TAG="fleet-roll-20261212T084834Z-bfr-canary-final3"
TAG_SNAP="$T/box/state-snapshots/updater-before-$TAG.json"
ROLL_SNAP="$T/box/state-snapshots/consolidation-before-$TAG.json"
rm -rf "$T/box/state-snapshots"
: > "$T/fake.log"
OUT="$(run_convert BFR_ROLL_TAG="$TAG")"
if [ -f "$TAG_SNAP" ] && grep -q -- '--apply' "$T/fake.log"; then
  ok "B7a BFR_ROLL_TAG updater snapshot at updater-before-<tag>.json before apply"
else
  bad "B7a roll-tag snapshot missing at $TAG_SNAP (log: $(tr '\n' ';' < "$T/fake.log"))"
fi
rm -rf "$T/box/state-snapshots"
: > "$T/fake.log"
OUT="$(run_convert BFR_ROLL_TAG="$TAG" FAKE_PLAN_CONSOLIDATED=1)"
if [ -f "$TAG_SNAP" ] && ! grep -q -- '--apply' "$T/fake.log"; then
  ok "B7b already-consolidated plan still takes roll-tag snapshot, no convert apply"
else
  bad "B7b consolidated plan skipped snapshot or applied (log: $(tr '\n' ';' < "$T/fake.log"))"
fi


# ---- N1O: roll sentinel never touched; ready-check reads ROLL snapshot -------
# Real failure (CANARY5 item 8): updater wrote consolidation-proof into
# consolidation-before-<tag>.json, erasing tool=ready-check; verify then
# printed "not a ready-check snapshot" forever. The updater must leave a
# pre-existing roll snapshot byte-identical and write only updater-before-*.
TAG2="fleet-roll-20261213T000000Z-bfr-n1o"
ROLL_SNAP="$T/box/state-snapshots/consolidation-before-$TAG2.json"
mkdir -p "$T/box/state-snapshots"
cat > "$ROLL_SNAP" <<'JSON'
{"tool":"ready-check","version":1,"mode":"snapshot","created_at":"2026-12-13T00:00:00Z","roll_id":"fleet-roll-20261213T000000Z-bfr-n1o","root":"/sentinel-root","digests":{},"sop_row_ids":[],"cc_db_path":null,"live_agents":[],"custom_departments":[],"custom_folders":{},"kept_by_name":[],"receipt_kept":{},"trees":[],"archived_digests":{},"hash_set":{},"warnings":[]}
JSON
SENT_BEFORE="$(python3 -I -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$ROLL_SNAP")"
rm -f "$T/fake.log"; : > "$T/fake.log"
OUT="$(run_convert BFR_ROLL_TAG="$TAG2" BFR_SNAPSHOT_FILE="$ROLL_SNAP")"
SENT_AFTER="$(python3 -I -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$ROLL_SNAP")"
UPD_SNAP="$T/box/state-snapshots/updater-before-$TAG2.json"
if [ "$SENT_BEFORE" = "$SENT_AFTER" ] && [ -f "$UPD_SNAP" ]; then
  ok "N1Oa roll sentinel byte-identical after updater snapshot; updater file separate at updater-before-<tag>.json"
else
  bad "N1Oa roll snapshot touched or updater file missing (sentinel $SENT_BEFORE -> $SENT_AFTER; upd=$UPD_SNAP; log: $(tr '\n' ';' < "$T/fake.log"))"
fi
# ready-check verify against the ROLL snapshot must pass the tool check
# (no "not a ready-check snapshot"); other box-state warns are allowed.
RC_OUT="$(OC_CONFIG="$T/box" python3 -I "$REPO/scripts/ready-check.py" verify --before "$ROLL_SNAP" 2>&1)" || true
case "$RC_OUT" in
  *"not a ready-check snapshot"*) bad "N1Oa ready-check rejected roll snapshot after updater run: $(printf '%s' "$RC_OUT" | head -1)" ;;
  *) if [ "$SENT_BEFORE" = "$SENT_AFTER" ]; then ok "N1Oa ready-check verify against roll snapshot passes tool check (no not-a-ready-check-snapshot)"; else bad "N1Oa ready-check tool check only passed because sentinel was overwritten to ready-check shape? sentinel changed $SENT_BEFORE -> $SENT_AFTER out: $(printf '%s' "$RC_OUT" | head -1)"; fi ;;
esac
# Also: no-env run must not create/overwrite any consolidation-before-* file.
rm -rf "$T/box/state-snapshots"
: > "$T/fake.log"
OUT="$(run_convert)"
if ls "$T"/box/state-snapshots/consolidation-before-*.json >/dev/null 2>&1; then
  bad "N1Oa no-tag run wrote a consolidation-before-* file: $(ls "$T"/box/state-snapshots/)"
else
  ok "N1Oa no-tag run wrote no consolidation-before-* file (updater-before-* only)"
fi

# ---- W3: stale updater-before-* pruned to newest 3 after a fresh snapshot ----
# Seed 5 old updater snapshots + roll-owned files; one untagged run writes a
# new one and must prune to 3 updater files, never touching roll-owned names.
rm -rf "$T/box/state-snapshots"
mkdir -p "$T/box/state-snapshots"
for _i in 01 02 03 04 05; do
  printf '{"tool":"consolidation-proof","mode":"snapshot","cc":{"status":"ok","db_path":"/fake/cc.db"},"n":"old%s"}\n' "$_i" > "$T/box/state-snapshots/updater-before-2000010${_i}T000000Z.json"
done
printf '{"tool":"ready-check"}\n' > "$T/box/state-snapshots/consolidation-before-20000101T000000Z.json"
printf 'proof\n' > "$T/box/state-snapshots/consolidation-proof-fleet-roll-x.txt"
: > "$T/fake.log"
OUT="$(run_convert)"
N_UPD="$(ls -1 "$T"/box/state-snapshots/updater-before-*.json 2>/dev/null | wc -l | tr -d ' ')"
if [ "$N_UPD" -le 3 ] && [ -f "$T/box/state-snapshots/consolidation-before-20000101T000000Z.json" ] \
   && [ -f "$T/box/state-snapshots/consolidation-proof-fleet-roll-x.txt" ]; then
  ok "W3a updater snapshots pruned to newest 3 ($N_UPD left); roll-owned consolidation-* untouched"
else
  bad "W3a snapshot accumulation unbounded or roll file touched (updater-left=$N_UPD; ls: $(ls "$T"/box/state-snapshots/ 2>/dev/null | tr '\n' ' '))"
fi
# Rerun-twice: still <=3 (converges, does not grow).
OUT="$(run_convert)"
N_UPD2="$(ls -1 "$T"/box/state-snapshots/updater-before-*.json 2>/dev/null | wc -l | tr -d ' ')"
if [ "$N_UPD2" -le 3 ]; then
  ok "W3b snapshot prune converges on rerun ($N_UPD2 left)"
else
  bad "W3b snapshot prune did not converge (left=$N_UPD2)"
fi

[ "$fail" -eq 0 ] && echo "PASS final-bc1-proof-snapshot" || echo "FAIL final-bc1-proof-snapshot"
exit "$fail"
