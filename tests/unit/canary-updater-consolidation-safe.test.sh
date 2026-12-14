#!/usr/bin/env bash
# tests/unit/canary-updater-consolidation-safe.test.sh
# C2 proof: updater never undoes consolidation, never calls it identity loss.
# Extracts REAL functions verbatim from update-skills.sh + weekly inner script.
set -uo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
UPDATER="$REPO_ROOT/update-skills.sh"
WEEKLY="$REPO_ROOT/scripts/setup-weekly-update.sh"
[ -f "$UPDATER" ] && [ -f "$WEEKLY" ] || { echo "FATAL: sources missing"; exit 2; }
[ -n "${BASH_VERSION:-}" ] || { echo "FATAL: bash required"; exit 2; }
PASS=0; FAIL=0
ok() { PASS=$((PASS+1)); echo "  ok $1"; }
bad() { FAIL=$((FAIL+1)); echo "  FAIL $1"; }
WORK="$(mktemp -d -t canary-c2-XXXXXX)"
trap 'rm -rf "$WORK"' EXIT
extract_fn() {
  awk -v fn="$1() {" '$0==fn{p=1} p{print} p&&$0=="}"{exit}' "$UPDATER"
}
FUNCS="_oc_root_dir _oc_receipt_path _oc_retired_ids _oc_journal_deleted_ids _oc_half_converted _oc_strip_journal_deleted _oc_guard_before_registration _oc_apply_store_cap_inline _oc_agent_db_count _registry_parity_ocjson _registry_parity_agentsdir _registry_snapshot _registry_agent_dirs _registry_parity_refuse _registry_parity_escalate registry_parity_gate"
: > "$WORK/gate.inc"
for fn in $FUNCS; do
  out="$(extract_fn "$fn")"
  [ -n "$out" ] || { echo "FATAL: $fn not found verbatim"; exit 2; }
  printf '%s\n' "$out" >> "$WORK/gate.inc"
  echo >> "$WORK/gate.inc"
done
bash -n "$WORK/gate.inc" || { echo "FATAL: extracted gate syntax"; exit 2; }

mkbox() {
  local tag="$1" sbx
  sbx="$WORK/$tag"
  mkdir -p "$sbx/.openclaw/agents" "$sbx/.openclaw/workspace" "$sbx/.openclaw/state"
  printf '%s' "$sbx"
}
write_cfg() {
  python3 -I - "$1" "$2" <<'PY'
import json,sys
ids=sys.argv[2].split(",") if sys.argv[2] else []
cfg={"agents":{"entries":{i:{} for i in ids if i}}}
open(sys.argv[1],"w").write(json.dumps(cfg))
PY
}
add_dirs() {
  python3 -I - "$1" "$2" <<'PY'
import os,sys
for d in sys.argv[2].split(","):
    if d: os.makedirs(os.path.join(sys.argv[1],d),exist_ok=True)
PY
}
write_receipt() {
  python3 -I - "$1" "$2" <<'PY'
import json,sys
rows=[]
for part in sys.argv[2].split(";"):
    if not part: continue
    i,done=part.split(":")
    rows.append({"id":i,"done":done=="1"})
open(sys.argv[1],"w").write(json.dumps({"retired":rows}))
PY
}
write_journal() {
  python3 -I - "$1" "$2" <<'PY'
import sqlite3,sys
con=sqlite3.connect(sys.argv[1])
con.execute("CREATE TABLE agent_deletion_journal(agent_id TEXT PRIMARY KEY, operation_id TEXT, agent_dir TEXT, workspace_dir TEXT, sessions_dir TEXT, database_paths_json TEXT, cleanup_paths_json TEXT, created_at INTEGER, cleanup_completed INTEGER, delete_files INTEGER, phase TEXT)")
for i in sys.argv[2].split(","):
    if i: con.execute("INSERT INTO agent_deletion_journal(agent_id,operation_id,agent_dir,workspace_dir,sessions_dir,created_at) VALUES (?,\"\",\"\",\"\",\"\",0)",(i,))
con.commit(); con.close()
PY
}
run_pair() {
  python3 -I -c "import sys; open(sys.argv[1],'a').write('')" "$WORK/oc.log" 2>/dev/null || true
  (
    HOME="$1"; export HOME
    unset RESCUE_RANGERS_WEBHOOK_URL RESCUE_RANGERS_WEBHOOK_SECRET
    source "$WORK/gate.inc"
    registry_parity_gate pre; echo "preRC=$?"
    HOME="$2"; export HOME
    registry_parity_gate post; echo "RC=$?"
  ) 2>&1
}

echo "== T1 retired fixture passes gate =="
pre="$(mkbox t1pre)"; post="$(mkbox t1post)"
write_cfg "$pre/.openclaw/openclaw.json" "main,dept-x,dept-y,dept-z,dept-keep"
write_cfg "$post/.openclaw/openclaw.json" "main,dept-keep"
add_dirs "$pre/.openclaw/agents" "main,dept-x,dept-y,dept-z,dept-keep"
add_dirs "$post/.openclaw/agents" "main,dept-x,dept-y,dept-z,dept-keep"
write_receipt "$pre/.openclaw/workspace/.core-company-convert.receipt.json" "dept-x:1;dept-y:1;dept-z:1"
write_receipt "$post/.openclaw/workspace/.core-company-convert.receipt.json" "dept-x:1;dept-y:1;dept-z:1"
out="$(run_pair "$pre" "$post")"
echo "$out" | sed 's/^/    /'
rc="$(printf '%s\n' "$out" | tail -1 | sed 's/^RC=//')"
if [ "$rc" = "0" ] && printf '%s' "$out" | grep -q "converter-retired" && ! printf '%s' "$out" | grep -q "IDENTITY LOSS:"; then
  ok "receipt retiring 3 ids: post gate passes, no IDENTITY LOSS"
else bad "receipt retiring 3 ids: expected rc0 retired note, got rc=$rc"; fi

echo "== T2 non-retired loss still refused =="
pre2="$(mkbox t2pre)"; post2="$(mkbox t2post)"
write_cfg "$pre2/.openclaw/openclaw.json" "main,dept-a,dept-b"
write_cfg "$post2/.openclaw/openclaw.json" "main,dept-a"
add_dirs "$pre2/.openclaw/agents" "main,dept-a,dept-b"
add_dirs "$post2/.openclaw/agents" "main,dept-a,dept-b"
out="$(run_pair "$pre2" "$post2")"
rc="$(printf '%s\n' "$out" | tail -1 | sed 's/^RC=//')"
if [ "$rc" = "78" ]; then ok "non-retired loss still rc78"; else bad "non-retired loss expected 78 got $rc"; fi

echo "== T3 journal strip =="
sbx="$(mkbox t3)"
write_cfg "$sbx/.openclaw/openclaw.json" "main,dept-x,dept-keep"
write_journal "$sbx/.openclaw/state/openclaw.sqlite" "dept-x"
stripped="$(
  HOME="$sbx"; export HOME
  source "$WORK/gate.inc"
  _oc_strip_journal_deleted "$sbx/.openclaw/openclaw.json"
)"
if ! grep -q '"dept-x"' "$sbx/.openclaw/openclaw.json" && grep -q '"dept-keep"' "$sbx/.openclaw/openclaw.json" && [ "$stripped" = "dept-x" ]; then
  ok "journal dept-x stripped, keep stays"
else bad "journal strip failed stripped=$stripped cfg=$(cat "$sbx/.openclaw/openclaw.json")"; fi

echo "== T4 half-converted guard refuses, entries unchanged =="
sbx4="$(mkbox t4)"
mkdir -p "$sbx4/.openclaw/workspace"
printf '{"rosterModel":"core-v1","coreCompanyPhase":"convert"}' > "$sbx4/.openclaw/workspace/.workforce-build-state.json"
write_receipt "$sbx4/.openclaw/workspace/.core-company-convert.receipt.json" "dept-x:1"
write_cfg "$sbx4/.openclaw/openclaw.json" "main,dept-keep"
cp "$sbx4/.openclaw/openclaw.json" "$sbx4/before.json"
guard_out="$(
  HOME="$sbx4"; export HOME
  oc_convert_core_company() { echo "stub-converter-ran"; return 0; }
  source "$WORK/gate.inc"
  oc_convert_core_company() { echo "stub-converter-ran"; return 0; }
  _oc_guard_before_registration "$sbx4/.openclaw/openclaw.json"; echo "GRC=$?"
)" 2>&1
echo "$guard_out" | sed 's/^/    /'
if printf '%s' "$guard_out" | grep -q "GRC=1" && printf '%s' "$guard_out" | grep -q "stub-converter-ran" && cmp -s "$sbx4/before.json" "$sbx4/.openclaw/openclaw.json"; then
  ok "half-converted: converter ran first, guard refused, entries unchanged"
else bad "half-converted guard failed"; fi

echo "== T5 weekly retired handling =="
INNER="$WORK/inner.sh"
awk '/<< .OCUPDATE_EOF.$/{p=1;next} p&&$0=="OCUPDATE_EOF"{exit} p{print}' "$WEEKLY" > "$INNER"
[ -s "$INNER" ] || { echo "FATAL: weekly inner extract"; exit 2; }
extract_w() { awk -v fn="$1() {" '$0==fn{p=1} p{print} p&&$0=="}"{exit}' "$INNER"; }
: > "$WORK/wgate.inc"
for fn in oc_registry_snapshot oc_registry_dir_count oc_retired_ids oc_journal_deleted_ids oc_registry_parity_check; do
  o="$(extract_w "$fn")"
  [ -n "$o" ] || { echo "FATAL: weekly $fn missing"; exit 2; }
  printf '%s\n' "$o" >> "$WORK/wgate.inc"; echo >> "$WORK/wgate.inc"
done
bash -n "$WORK/wgate.inc" || { echo "FATAL: weekly gate syntax"; exit 2; }
wpre="$(mkbox wpre)"; wpost="$(mkbox wpost)"
write_cfg "$wpre/.openclaw/openclaw.json" "main,dept-x,dept-y,dept-z,dept-keep"
write_cfg "$wpost/.openclaw/openclaw.json" "main,dept-keep"
add_dirs "$wpre/.openclaw/agents" "main,dept-x,dept-y,dept-z,dept-keep"
add_dirs "$wpost/.openclaw/agents" "main,dept-x,dept-y,dept-z,dept-keep"
write_receipt "$wpre/.openclaw/workspace/.core-company-convert.receipt.json" "dept-x:1;dept-y:1;dept-z:1"
write_receipt "$wpost/.openclaw/workspace/.core-company-convert.receipt.json" "dept-x:1;dept-y:1;dept-z:1"
wout="$(
  (
    HOME="$wpre"; export HOME
    OC_CFG="$HOME/.openclaw/openclaw.json"; OC_AGENTS_DIR="$HOME/.openclaw/agents"; OC_ROOT_DIR="$HOME/.openclaw"; OC_LOG="$WORK/w.log"; OC_GATE_BLOCK=""
    source "$WORK/wgate.inc"
    oc_registry_parity_check pre; echo "preRC=$? BLOCK=[${OC_GATE_BLOCK}]"
    HOME="$wpost"; export HOME
    OC_CFG="$HOME/.openclaw/openclaw.json"; OC_AGENTS_DIR="$HOME/.openclaw/agents"; OC_ROOT_DIR="$HOME/.openclaw"; OC_GATE_BLOCK=""
    oc_registry_parity_check post; echo "RC=$? BLOCK=[${OC_GATE_BLOCK}]"
  ) 2>&1
)"
echo "$wout" | sed 's/^/    /'
wrc="$(printf '%s\n' "$wout" | grep -o 'RC=[0-9]*' | tail -1 | sed 's/^RC=//')"
if [ "$wrc" = "0" ] && grep -q "converter-retired" "$WORK/w.log" 2>/dev/null; then
  ok "weekly gate: retired ids pass post"
else bad "weekly gate expected rc0 retired note got rc=$wrc"; fi

echo "== T6 link-shared identical zero BACKUP =="
grep -q 'cmp -s "$LINKPATH" "$TARGET"' "$UPDATER" && ok "updater has cmp identical guard before BACKUP" || bad "cmp guard missing"
lsrc="$WORK/linksrc"
mkdir -p "$lsrc"
awk '/^link_shared_core_files\(\) \{/{f=1} f{print} f&&/^\}$/{exit}' "$UPDATER" > "$lsrc/fn.sh"
if [ -s "$lsrc/fn.sh" ] && bash -n "$lsrc/fn.sh"; then
  canon="$WORK/canon"; agent="$canon/agents/alpha"; home2="$WORK/linkhome"
  mkdir -p "$agent" "$home2"
  printf 'SAME\n' > "$canon/AGENTS.md"
  printf 'TOOLS\n' > "$canon/TOOLS.md"
  printf 'USER\n' > "$canon/USER.md"
  printf 'id\n' > "$agent/IDENTITY.md"
  printf 'SAME\n' > "$agent/AGENTS.md"
  printf 'TOOLS\n' > "$agent/TOOLS.md"
  printf 'USER\n' > "$agent/USER.md"
  lout="$(
    HOME="$home2"; export HOME
    OC_JSON="$WORK/nope.json"; OC_WORKSPACE_DEFAULT="$canon"
    source "$lsrc/fn.sh"
    link_shared_core_files "$canon"
  )" 2>&1
  nb="$(printf '%s\n' "$lout" | grep -c '\[link-shared\] BACKUP' || true)"
  if [ "$nb" = "0" ]; then ok "identical link-shared: zero BACKUP lines"; else bad "identical link-shared BACKUP lines=$nb out=$lout"; fi
else
  bad "link_shared extract failed"
fi

echo "== T7 store cap inline 2026.12.6 =="
prefix="$WORK/prefix"
dist="$prefix/lib/node_modules/openclaw/dist"
mkdir -p "$dist"
printf '{"version":"2026.12.8"}' > "$prefix/lib/node_modules/openclaw/package.json"
printf 'x({maxStores:64}); reserveSqliteWorkerClient(this.clients,this.stores.values(),64,y);' > "$dist/shared-worker-host-sqlite-worker-store-abc.mjs"
capout="$(
  HOME="$WORK/caphome"; export HOME
  OC_SQLITECAP_PREFIX="$prefix"
  export OC_SQLITECAP_PREFIX
  mkdir -p "$HOME/.openclaw"
  source "$WORK/gate.inc"
  _oc_apply_store_cap_inline "$HOME/.openclaw"; echo "CRC=$?"
)" 2>&1
echo "$capout" | sed 's/^/    /'
if grep -q "maxStores:200" "$dist/shared-worker-host-sqlite-worker-store-abc.mjs" && grep -q "values(),200" "$dist/shared-worker-host-sqlite-worker-store-abc.mjs" && printf '%s' "$capout" | grep -q "CRC=0"; then
  ok "inline cap: maxStores 64 to 200"
else bad "inline cap failed file=$(cat "$dist/shared-worker-host-sqlite-worker-store-abc.mjs")"; fi

echo "== T8 gateway twice + upgrade refusal wiring =="
grep -q "gateway-twice-failed" "$UPDATER" && grep -q "openclaw gateway restart" "$UPDATER" && ok "gateway twice-failed stop present" || bad "gateway twice wiring missing"
# Count restart attempts in the twice block: attempt1 then retry once.
nrestart="$(awk '/gateway-twice-failed/{c++} END{print c+0}' "$UPDATER")"
if [ "$nrestart" -ge 1 ]; then ok "twice-failed marker present"; else bad "twice-failed marker missing"; fi
grep -q "_oc_apply_store_cap_inline" "$UPDATER" && grep -q "_oc_agent_db_count" "$UPDATER" && grep -q "REFUSING OpenClaw upgrade" "$UPDATER" && ok "upgrade refusal on unraised cap present" || bad "upgrade refusal wiring missing"
# >64 db count function on fixture
dbroot="$WORK/dbroot"
mkdir -p "$dbroot/agents"
python3 -I -c "
import os
root='$dbroot'
for i in range(65):
    p=os.path.join(root,'agents','a%d'%i,'agent')
    os.makedirs(p,exist_ok=True)
    open(os.path.join(p,'openclaw-agent.sqlite'),'w').close()
"
printf '{"agents":{"entries":{}}}' > "$dbroot/openclaw.json"
dbn="$(
  HOME="$WORK/caphome"; export HOME
  source "$WORK/gate.inc"
  _oc_agent_db_count "$dbroot"
)"
if [ "$dbn" = "65" ]; then ok "agent db count 65"; else bad "agent db count expected 65 got $dbn"; fi

echo "== T9 inline cap alias form =="
prefix9="$WORK/prefix9"
dist9="$prefix9/lib/node_modules/openclaw/dist"
mkdir -p "$dist9"
printf '{"version":"2026.11.8"}' > "$prefix9/lib/node_modules/openclaw/package.json"
printf 'var yF=64;x({maxStores:yF});reserveSqliteWorkerClient(this.clients,this.stores.values(),yF,c);y({maxPendingOpens:yF})' > "$dist9/shared-worker-host-sqlite-worker-store-alias.mjs"
capout9="$(
  HOME="$WORK/caphome9"; export HOME
  OC_SQLITECAP_PREFIX="$prefix9"
  export OC_SQLITECAP_PREFIX
  mkdir -p "$HOME/.openclaw"
  source "$WORK/gate.inc"
  _oc_apply_store_cap_inline "$HOME/.openclaw"; echo "CRC=$?"
)" 2>&1
echo "$capout9" | sed 's/^/    /'
if grep -q 'yF=200' "$dist9/shared-worker-host-sqlite-worker-store-alias.mjs" && grep -q 'maxStores:yF' "$dist9/shared-worker-host-sqlite-worker-store-alias.mjs" && printf '%s' "$capout9" | grep -q "CRC=0"; then
  ok "inline alias: yF 64 to 200"
else bad "inline alias failed file=$(cat "$dist9/shared-worker-host-sqlite-worker-store-alias.mjs" 2>/dev/null)"; fi

echo "== T10 inline cap unknown form refused untouched =="
prefix10="$WORK/prefix10"
dist10="$prefix10/lib/node_modules/openclaw/dist"
mkdir -p "$dist10"
printf '{"version":"2026.11.8"}' > "$prefix10/lib/node_modules/openclaw/package.json"
printf 'x({maxStores:yF});' > "$dist10/shared-worker-host-sqlite-worker-store-unknown.mjs"
cp "$dist10/shared-worker-host-sqlite-worker-store-unknown.mjs" "$WORK/unknown-before.mjs"
capout10="$(
  HOME="$WORK/caphome10"; export HOME
  OC_SQLITECAP_PREFIX="$prefix10"
  export OC_SQLITECAP_PREFIX
  mkdir -p "$HOME/.openclaw"
  source "$WORK/gate.inc"
  _oc_apply_store_cap_inline "$HOME/.openclaw"; echo "CRC=$?"
)" 2>&1
echo "$capout10" | sed 's/^/    /'
if printf '%s' "$capout10" | grep -q "CRC=2" && printf '%s' "$capout10" | grep -q "REFUSED" && cmp -s "$WORK/unknown-before.mjs" "$dist10/shared-worker-host-sqlite-worker-store-unknown.mjs"; then
  ok "inline unknown-form: REFUSED rc2 untouched"
else bad "inline unknown-form failed out=$capout10"; fi

echo "== T11 inline cap const-only =="
prefix11="$WORK/prefix11"
dist11="$prefix11/lib/node_modules/openclaw/dist"
mkdir -p "$dist11"
printf '{"version":"2026.11.8"}' > "$prefix11/lib/node_modules/openclaw/package.json"
printf 'const MAX_STORES=64;' > "$dist11/shared-worker-host-sqlite-worker-store-const.mjs"
capout11="$(
  HOME="$WORK/caphome11"; export HOME
  OC_SQLITECAP_PREFIX="$prefix11"
  export OC_SQLITECAP_PREFIX
  mkdir -p "$HOME/.openclaw"
  source "$WORK/gate.inc"
  _oc_apply_store_cap_inline "$HOME/.openclaw"; echo "CRC=$?"
)" 2>&1
echo "$capout11" | sed 's/^/    /'
if grep -q 'MAX_STORES=200' "$dist11/shared-worker-host-sqlite-worker-store-const.mjs" && printf '%s' "$capout11" | grep -q "CRC=0"; then
  ok "inline const-only: MAX_STORES 64 to 200"
else bad "inline const-only failed file=$(cat "$dist11/shared-worker-host-sqlite-worker-store-const.mjs" 2>/dev/null)"; fi

echo "== T12 inline cap const+refs =="
prefix12="$WORK/prefix12"
dist12="$prefix12/lib/node_modules/openclaw/dist"
mkdir -p "$dist12"
printf '{"version":"2026.11.8"}' > "$prefix12/lib/node_modules/openclaw/package.json"
printf 'const MAX_STORES=64;x({maxStores:MAX_STORES});reserveSqliteWorkerClient(this.clients,this.stores.values(),MAX_STORES,c);y({maxPendingOpens:MAX_STORES})' > "$dist12/shared-worker-host-sqlite-worker-store-refs.mjs"
capout12="$(
  HOME="$WORK/caphome12"; export HOME
  OC_SQLITECAP_PREFIX="$prefix12"
  export OC_SQLITECAP_PREFIX
  mkdir -p "$HOME/.openclaw"
  source "$WORK/gate.inc"
  _oc_apply_store_cap_inline "$HOME/.openclaw"; echo "CRC=$?"
)" 2>&1
echo "$capout12" | sed 's/^/    /'
if grep -q 'MAX_STORES=200' "$dist12/shared-worker-host-sqlite-worker-store-refs.mjs" && printf '%s' "$capout12" | grep -q "CRC=0"; then
  ok "inline const+refs: MAX_STORES 64 to 200"
else bad "inline const+refs failed file=$(cat "$dist12/shared-worker-host-sqlite-worker-store-refs.mjs" 2>/dev/null)"; fi

echo "== T13 inline cap const+guard =="
prefix13="$WORK/prefix13"
dist13="$prefix13/lib/node_modules/openclaw/dist"
mkdir -p "$dist13"
printf '{"version":"2026.11.8"}' > "$prefix13/lib/node_modules/openclaw/package.json"
printf 'const MAX_STORES=64;if(this.clients.size>=MAX_STORES){}' > "$dist13/shared-worker-host-sqlite-worker-store-guard.mjs"
capout13="$(
  HOME="$WORK/caphome13"; export HOME
  OC_SQLITECAP_PREFIX="$prefix13"
  export OC_SQLITECAP_PREFIX
  mkdir -p "$HOME/.openclaw"
  source "$WORK/gate.inc"
  _oc_apply_store_cap_inline "$HOME/.openclaw"; echo "CRC=$?"
)" 2>&1
echo "$capout13" | sed 's/^/    /'
if grep -q 'MAX_STORES=200' "$dist13/shared-worker-host-sqlite-worker-store-guard.mjs" && printf '%s' "$capout13" | grep -q "CRC=0"; then
  ok "inline const+guard: MAX_STORES 64 to 200"
else bad "inline const+guard failed file=$(cat "$dist13/shared-worker-host-sqlite-worker-store-guard.mjs" 2>/dev/null)"; fi

echo "== T14 inline cap mixed literal+alias =="
prefix14="$WORK/prefix14"
dist14="$prefix14/lib/node_modules/openclaw/dist"
mkdir -p "$dist14"
printf '{"version":"2026.11.8"}' > "$prefix14/lib/node_modules/openclaw/package.json"
printf 'var yF=64;x({maxStores:64});reserveSqliteWorkerClient(this.clients,this.stores.values(),yF,c);y({maxPendingOpens:yF})' > "$dist14/shared-worker-host-sqlite-worker-store-mixed.mjs"
capout14="$(
  HOME="$WORK/caphome14"; export HOME
  OC_SQLITECAP_PREFIX="$prefix14"
  export OC_SQLITECAP_PREFIX
  mkdir -p "$HOME/.openclaw"
  source "$WORK/gate.inc"
  _oc_apply_store_cap_inline "$HOME/.openclaw"; echo "CRC=$?"
)" 2>&1
echo "$capout14" | sed 's/^/    /'
if grep -q 'yF=200' "$dist14/shared-worker-host-sqlite-worker-store-mixed.mjs" && grep -q 'maxStores:200' "$dist14/shared-worker-host-sqlite-worker-store-mixed.mjs" && printf '%s' "$capout14" | grep -q "CRC=0"; then
  ok "inline mixed: literal+alias 64 to 200"
else bad "inline mixed failed file=$(cat "$dist14/shared-worker-host-sqlite-worker-store-mixed.mjs" 2>/dev/null)"; fi

echo "== T15 inline cap already-200 alias untouched =="
prefix15="$WORK/prefix15"
dist15="$prefix15/lib/node_modules/openclaw/dist"
mkdir -p "$dist15"
printf '{"version":"2026.11.8"}' > "$prefix15/lib/node_modules/openclaw/package.json"
printf 'var yF=200;x({maxStores:yF})' > "$dist15/shared-worker-host-sqlite-worker-store-200.mjs"
cp "$dist15/shared-worker-host-sqlite-worker-store-200.mjs" "$WORK/already200-before.mjs"
capout15="$(
  HOME="$WORK/caphome15"; export HOME
  OC_SQLITECAP_PREFIX="$prefix15"
  export OC_SQLITECAP_PREFIX
  mkdir -p "$HOME/.openclaw"
  source "$WORK/gate.inc"
  _oc_apply_store_cap_inline "$HOME/.openclaw"; echo "CRC=$?"
)" 2>&1
echo "$capout15" | sed 's/^/    /'
if printf '%s' "$capout15" | grep -q "CRC=0" && cmp -s "$WORK/already200-before.mjs" "$dist15/shared-worker-host-sqlite-worker-store-200.mjs"; then
  ok "inline already-200 alias: untouched crc0"
else bad "inline already-200 failed out=$capout15"; fi

echo "== T16 inline cap duplicate-binding refused =="
prefix16="$WORK/prefix16"
dist16="$prefix16/lib/node_modules/openclaw/dist"
mkdir -p "$dist16"
printf '{"version":"2026.11.8"}' > "$prefix16/lib/node_modules/openclaw/package.json"
printf 'var yF=64;var yF=64;x({maxStores:yF})' > "$dist16/shared-worker-host-sqlite-worker-store-dup.mjs"
cp "$dist16/shared-worker-host-sqlite-worker-store-dup.mjs" "$WORK/dup-before.mjs"
capout16="$(
  HOME="$WORK/caphome16"; export HOME
  OC_SQLITECAP_PREFIX="$prefix16"
  export OC_SQLITECAP_PREFIX
  mkdir -p "$HOME/.openclaw"
  source "$WORK/gate.inc"
  _oc_apply_store_cap_inline "$HOME/.openclaw"; echo "CRC=$?"
)" 2>&1
echo "$capout16" | sed 's/^/    /'
if printf '%s' "$capout16" | grep -q "CRC=2" && printf '%s' "$capout16" | grep -q "REFUSED" && cmp -s "$WORK/dup-before.mjs" "$dist16/shared-worker-host-sqlite-worker-store-dup.mjs"; then
  ok "inline duplicate-binding: REFUSED rc2 untouched"
else bad "inline duplicate-binding failed out=$capout16"; fi

echo ""
echo "RESULT: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
