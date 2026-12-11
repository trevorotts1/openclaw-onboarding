#!/usr/bin/env bash
# tests/unit/canary-r4-g3-parity-docker.test.sh
# G3 (round 4, CANARY-RERUN3 item 3): registry-parity gate on a Docker box
# refused rc=78 counting converter folds as identity loss, while the same
# retirements pass on Mac. Roll-4 evidence (fleet-roll-20261211T174724Z-
# bfr-canary4, Monique openclaw-jdbv): receipt at
# /data/.openclaw/workspace/.core-company-convert.receipt.json with
# phase=convert, completed=false; pre=65 post=55, the 10 missing ids are the
# fold list the converter recorded before removing each one.
#
# _fold_one flushes the retired row (entry + head) to the receipt BEFORE the
# agent is removed and sets done=true only after the delete proves out, so a
# run killed or failed mid-fold leaves rows with done=false for agents that
# are already gone. The gate required done=true, so those recorded planned
# retirements counted as IDENTITY LOSS on Docker.
#
# This suite extracts the REAL gate functions verbatim from update-skills.sh
# (brace-matched, same technique as registry-parity-gate.test.sh) and drives
# pre/post pairs with the Monique input shape: entries registry, folders for
# every pre id, a convert-phase receipt whose fold rows carry entry+head
# with done=false (killed mid-fold), plus the journal fallback.
# Acceptance rule under test: a missing id is an expected absence only when
# the receipt records that id's planned retirement (entry+head recorded,
# not restored) or the deletion journal records it. An id vanishing with NO
# such record still refuses rc=78.
#
# FULLY OFFLINE. HOME redirected per scenario; nothing under real $HOME or
# /data is read or written. The /data layout is simulated by overriding
# _oc_root_dir to a sandbox root (the converter writes the same receipt
# under <root>/workspace/ in both layouts; resolve_root picks /data first).
set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
UPDATER="$REPO_ROOT/update-skills.sh"
[ -f "$UPDATER" ] || { echo "FATAL: $UPDATER not found"; exit 2; }
[ -n "${BASH_VERSION:-}" ] || { echo "FATAL: bash required"; exit 2; }

PASS=0; FAIL=0
ok() { PASS=$((PASS+1)); echo "  ok $1"; }
bad() { FAIL=$((FAIL+1)); echo "  FAIL $1"; }

WORK="$(mktemp -d -t canary-r4-g3-XXXXXX)" || { echo "FATAL: mktemp failed"; exit 2; }
trap 'rm -rf "$WORK"' EXIT

extract_fn() {
  awk -v fn="$1() {" '$0==fn{p=1} p{print} p&&$0=="}"{exit}' "$UPDATER"
}
FUNCS="_oc_root_dir _oc_receipt_path _oc_retired_ids _oc_journal_deleted_ids _oc_half_converted _registry_parity_ocjson _registry_parity_agentsdir _registry_snapshot _registry_agent_dirs _registry_parity_refuse _registry_parity_escalate registry_parity_gate"
: > "$WORK/gate.inc"
for fn in $FUNCS; do
  out="$(extract_fn "$fn")"
  [ -n "$out" ] || { echo "FATAL: $fn not found verbatim (drift?)"; exit 2; }
  printf '%s\n' "$out" >> "$WORK/gate.inc"
  echo >> "$WORK/gate.inc"
done
bash -n "$WORK/gate.inc" || { echo "FATAL: extracted gate syntax"; exit 2; }

# The 10 fold ids from rerun3 item 3 (Monique pass 1: 65 -> 55).
FOLDS="dept-audio,dept-customer-success,dept-finance-legal,dept-leadership-planning,dept-marketing-growth,dept-operations-delivery,dept-personal-assistance,dept-quality-reliability,dept-sales-partnerships,dept-technology-automation"
KEPT="main,dept-ceo,dept-general-task,dept-creative-media,dept-hr"

mkbox() {
  local tag="$1" sbx="$WORK/$1"
  mkdir -p "$sbx/.openclaw/agents" "$sbx/.openclaw/workspace" "$sbx/.openclaw/state"
  printf '%s' "$sbx"
}
write_cfg() {
  python3 -I - "$1" "$2" <<'PY'
import json, sys
ids = [i for i in sys.argv[2].split(",") if i]
cfg = {"agents": {"entries": {i: {"id": i} for i in ids}}}
open(sys.argv[1], "w").write(json.dumps(cfg))
PY
}
add_dirs() {
  python3 -I - "$1" "$2" <<'PY'
import os, sys
for d in sys.argv[2].split(","):
    if d:
        os.makedirs(os.path.join(sys.argv[1], d), exist_ok=True)
PY
}
# Receipt row shapes mirroring core-company-convert.py flushes:
#   done    -> {"id","done":true,"entry","head"}
#   planned -> {"id","done":false,"entry","head"}  (flushed before removal;
#              a killed/failed run never flips done, or a later run heals it)
#   planned only in convert phase rows still carry entry+head.
write_receipt() {
  # $1 = receipt path, $2 = folds csv, $3 = shape (done|planned|mixed)
  python3 -I - "$1" "$2" "$3" <<'PY'
import json, sys
rows = []
for i, agent_id in enumerate(x for x in sys.argv[2].split(",") if x):
    shape = sys.argv[3]
    done = shape == "done" or (shape == "mixed" and i % 2 == 0)
    rows.append({"id": agent_id, "done": bool(done),
                 "entry": {"id": agent_id, "model": "m"},
                 "head": "dept-general-task"})
rec = {"phase": "convert", "completed": False, "retired": rows}
open(sys.argv[1], "w").write(json.dumps(rec))
PY
}
write_journal() {
  python3 -I - "$1" "$2" <<'PY'
import sqlite3, sys
con = sqlite3.connect(sys.argv[1])
con.execute("CREATE TABLE agent_deletion_journal(agent_id TEXT PRIMARY KEY, operation_id TEXT, agent_dir TEXT, workspace_dir TEXT, sessions_dir TEXT, database_paths_json TEXT, cleanup_paths_json TEXT, created_at INTEGER, cleanup_completed INTEGER, delete_files INTEGER, phase TEXT)")
for i in sys.argv[2].split(","):
    if i:
        con.execute("INSERT INTO agent_deletion_journal(agent_id,operation_id,agent_dir,workspace_dir,sessions_dir,created_at) VALUES (?,\"\",\"\",\"\",\"\",0)", (i,))
con.commit(); con.close()
PY
}

run_pair() {
  # run_pair <pre-HOME> <post-HOME> [forced-root override]
  # When $3 is set, _oc_root_dir is overridden to that sandbox root so the
  # receipt resolves the way the Docker /data layout resolves on a box
  # (root/workspace/.core-company-convert.receipt.json) without touching /data.
  local forced_root="${3:-}"
  (
    HOME="$1"; export HOME
    unset RESCUE_RANGERS_WEBHOOK_URL RESCUE_RANGERS_WEBHOOK_SECRET
    source "$WORK/gate.inc"
    if [ -n "$forced_root" ]; then
      _oc_root_dir() { printf '%s' "$forced_root"; }
    fi
    registry_parity_gate pre; echo "preRC=$?"
    HOME="$2"; export HOME
    registry_parity_gate post; echo "RC=$?"
  ) 2>&1
}

echo "== G3-1 Docker folds as planned rows (done=false, convert receipt) pass =="
pre="$(mkbox g31pre)"; post="$(mkbox g31post)"
write_cfg "$pre/.openclaw/openclaw.json" "$KEPT,$FOLDS"
write_cfg "$post/.openclaw/openclaw.json" "$KEPT"
add_dirs "$pre/.openclaw/agents" "$KEPT,$FOLDS"
add_dirs "$post/.openclaw/agents" "$KEPT,$FOLDS"
write_receipt "$pre/.openclaw/workspace/.core-company-convert.receipt.json" "$FOLDS" planned
write_receipt "$post/.openclaw/workspace/.core-company-convert.receipt.json" "$FOLDS" planned
out="$(run_pair "$pre" "$post")"
echo "$out" | sed 's/^/    /'
rc="$(printf '%s\n' "$out" | tail -1 | sed 's/^RC=//')"
if [ "$rc" = "0" ] && printf '%s' "$out" | grep -q "converter-retired" && ! printf '%s' "$out" | grep -q "IDENTITY LOSS:"; then
  ok "planned folds (done=false rows) accepted as expected absences, gate passes"
else bad "planned folds: expected rc0, got rc=$rc"; fi

echo "== G3-2 Docker root override resolves /data-style receipt path =="
dig_pre="$(mkbox g32pre)"; dig_post="$(mkbox g32post)"
# Registry lives under the sandbox root itself (simulating /data/.openclaw):
# config + agents + workspace all under $root, HOME points elsewhere.
write_cfg "$dig_pre/.openclaw/openclaw.json" "$KEPT,$FOLDS"
write_cfg "$dig_post/.openclaw/openclaw.json" "$KEPT"
add_dirs "$dig_pre/.openclaw/agents" "$KEPT,$FOLDS"
add_dirs "$dig_post/.openclaw/agents" "$KEPT,$FOLDS"
write_receipt "$dig_pre/.openclaw/workspace/.core-company-convert.receipt.json" "$FOLDS" planned
write_receipt "$dig_post/.openclaw/workspace/.core-company-convert.receipt.json" "$FOLDS" planned
# Point the gate at the Docker-layout root: _oc_root_dir override returns the
# sandbox root; ocjson/agentsdir still resolve via HOME fallbacks, so also
# point HOME at the sandbox (HOME/.openclaw == the forced root here).
out="$(run_pair "$dig_pre" "$dig_post" "$dig_post/.openclaw")"
echo "$out" | sed 's/^/    /'
rc="$(printf '%s\n' "$out" | tail -1 | sed 's/^RC=//')"
if [ "$rc" = "0" ]; then
  ok "receipt resolved under forced root layout, planned folds pass"
else bad "forced-root layout: expected rc0, got rc=$rc"; fi

echo "== G3-3 mixed done/planned rows pass =="
pre3="$(mkbox g33pre)"; post3="$(mkbox g33post)"
write_cfg "$pre3/.openclaw/openclaw.json" "$KEPT,$FOLDS"
write_cfg "$post3/.openclaw/openclaw.json" "$KEPT"
add_dirs "$pre3/.openclaw/agents" "$KEPT,$FOLDS"
add_dirs "$post3/.openclaw/agents" "$KEPT,$FOLDS"
write_receipt "$pre3/.openclaw/workspace/.core-company-convert.receipt.json" "$FOLDS" mixed
write_receipt "$post3/.openclaw/workspace/.core-company-convert.receipt.json" "$FOLDS" mixed
out="$(run_pair "$pre3" "$post3")"
rc="$(printf '%s\n' "$out" | tail -1 | sed 's/^RC=//')"
if [ "$rc" = "0" ]; then ok "mixed done/planned rows pass"; else bad "mixed rows: expected rc0, got rc=$rc"; fi

echo "== G3-4 unrecorded loss (no receipt at all) still rc=78 =="
pre4="$(mkbox g34pre)"; post4="$(mkbox g34post)"
write_cfg "$pre4/.openclaw/openclaw.json" "$KEPT,$FOLDS"
write_cfg "$post4/.openclaw/openclaw.json" "$KEPT"
add_dirs "$pre4/.openclaw/agents" "$KEPT,$FOLDS"
add_dirs "$post4/.openclaw/agents" "$KEPT,$FOLDS"
out="$(run_pair "$pre4" "$post4")"
echo "$out" | sed 's/^/    /'
rc="$(printf '%s\n' "$out" | tail -1 | sed 's/^RC=//')"
if [ "$rc" = "78" ]; then ok "unrecorded loss still refused rc78"; else bad "unrecorded loss: expected 78 got $rc"; fi

echo "== G3-5 partial record: one unrecorded id among folds still rc=78 =="
pre5="$(mkbox g35pre)"; post5="$(mkbox g35post)"
PARTIAL="dept-audio,dept-customer-success,dept-finance-legal,dept-leadership-planning,dept-marketing-growth,dept-operations-delivery,dept-personal-assistance,dept-quality-reliability,dept-sales-partnerships"
write_cfg "$pre5/.openclaw/openclaw.json" "$KEPT,$FOLDS"
write_cfg "$post5/.openclaw/openclaw.json" "$KEPT"
add_dirs "$pre5/.openclaw/agents" "$KEPT,$FOLDS"
add_dirs "$post5/.openclaw/agents" "$KEPT,$FOLDS"
write_receipt "$pre5/.openclaw/workspace/.core-company-convert.receipt.json" "$PARTIAL" planned
write_receipt "$post5/.openclaw/workspace/.core-company-convert.receipt.json" "$PARTIAL" planned
out="$(run_pair "$pre5" "$post5")"
echo "$out" | sed 's/^/    /'
rc="$(printf '%s\n' "$out" | tail -1 | sed 's/^RC=//')"
if [ "$rc" = "78" ] && printf '%s' "$out" | grep -q "dept-technology-automation"; then
  ok "partial record: unrecorded dept-technology-automation named, rc78"
else bad "partial record: expected 78 naming dept-technology-automation, got rc=$rc"; fi

echo "== G3-6 journal-only deletion (no receipt rows) passes =="
pre6="$(mkbox g36pre)"; post6="$(mkbox g36post)"
write_cfg "$pre6/.openclaw/openclaw.json" "$KEPT,$FOLDS"
write_cfg "$post6/.openclaw/openclaw.json" "$KEPT"
add_dirs "$pre6/.openclaw/agents" "$KEPT,$FOLDS"
add_dirs "$post6/.openclaw/agents" "$KEPT,$FOLDS"
write_journal "$pre6/.openclaw/state/openclaw.sqlite" "$FOLDS"
write_journal "$post6/.openclaw/state/openclaw.sqlite" "$FOLDS"
out="$(run_pair "$pre6" "$post6")"
echo "$out" | sed 's/^/    /'
rc="$(printf '%s\n' "$out" | tail -1 | sed 's/^RC=//')"
if [ "$rc" = "0" ]; then ok "journal-recorded deletions accepted as expected absences"; else bad "journal-only: expected rc0, got rc=$rc"; fi

echo "== G3-7 restored row (done=false + restored=true) does NOT excuse a loss =="
pre7="$(mkbox g37pre)"; post7="$(mkbox g37post)"
write_cfg "$pre7/.openclaw/openclaw.json" "$KEPT,dept-audio"
write_cfg "$post7/.openclaw/openclaw.json" "$KEPT"
add_dirs "$pre7/.openclaw/agents" "$KEPT,dept-audio"
add_dirs "$post7/.openclaw/agents" "$KEPT,dept-audio"
python3 -I - "$pre7/.openclaw/workspace/.core-company-convert.receipt.json" <<'PY'
import json, sys
rec = {"phase": "convert", "completed": False,
       "retired": [{"id": "dept-audio", "done": False, "restored": True,
                    "entry": {"id": "dept-audio"}, "head": "dept-general-task"}]}
open(sys.argv[1], "w").write(json.dumps(rec))
PY
python3 -I - "$post7/.openclaw/workspace/.core-company-convert.receipt.json" <<'PY'
import json, sys
rec = {"phase": "convert", "completed": False,
       "retired": [{"id": "dept-audio", "done": False, "restored": True,
                    "entry": {"id": "dept-audio"}, "head": "dept-general-task"}]}
open(sys.argv[1], "w").write(json.dumps(rec))
PY
out="$(run_pair "$pre7" "$post7")"
echo "$out" | sed 's/^/    /'
rc="$(printf '%s\n' "$out" | tail -1 | sed 's/^RC=//')"
if [ "$rc" = "78" ]; then ok "restored row does not excuse loss, rc78"; else bad "restored row: expected 78 got $rc"; fi

echo "== G3-8 planned row with no entry/head (bare id) does NOT excuse a loss =="
pre8="$(mkbox g38pre)"; post8="$(mkbox g38post)"
write_cfg "$pre8/.openclaw/openclaw.json" "$KEPT,dept-audio"
write_cfg "$post8/.openclaw/openclaw.json" "$KEPT"
add_dirs "$pre8/.openclaw/agents" "$KEPT,dept-audio"
add_dirs "$post8/.openclaw/agents" "$KEPT,dept-audio"
printf '{"phase":"convert","completed":false,"retired":[{"id":"dept-audio","done":false}]}' > "$pre8/.openclaw/workspace/.core-company-convert.receipt.json"
printf '{"phase":"convert","completed":false,"retired":[{"id":"dept-audio","done":false}]}' > "$post8/.openclaw/workspace/.core-company-convert.receipt.json"
out="$(run_pair "$pre8" "$post8")"
rc="$(printf '%s\n' "$out" | tail -1 | sed 's/^RC=//')"
if [ "$rc" = "78" ]; then ok "bare planned id without entry/head record still rc78"; else bad "bare planned id: expected 78 got $rc"; fi

echo ""
echo "RESULT: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
