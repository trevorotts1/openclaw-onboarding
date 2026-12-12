#!/usr/bin/env bash
# ROUND C C4: H7 outer 1800s bound + CC per-request timeout/retry/deadline compose.
# Stub node + fake health only. No live network, counts/ids only.
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
US="${US_OVERRIDE:-$ROOT/update-skills.sh}"
PASS=0; FAIL=0
ok(){ printf '  ok   %s\n' "$1"; PASS=$((PASS+1)); }
bad(){ printf '  FAIL %s\n' "$1"; FAIL=$((FAIL+1)); }
T="$(mktemp -d "${TMPDIR:-/tmp}/c4r.XXXXXX")" || exit 1; trap 'rm -rf "$T"' EXIT
extract_block(){ awk -v b="$1" -v e="$2" 'index($0,b)==1{f=1} f{print} f&&index($0,e)==1{exit}' "$US"; }
LIB="$T/lib.sh"; { extract_block '#=== BEGIN DEC8-UPDATE-ORDER-V1' '#=== END DEC8-UPDATE-ORDER-V1'; extract_block '#=== BEGIN ONB-RUNRECORD ===' '#=== END ONB-RUNRECORD ==='; } > "$LIB"
bash -n "$LIB" || { bad "lib parse"; echo "=== $PASS passed, $FAIL failed ==="; exit 1; }
SB="$T/box"; SK="$SB/skills"; OC="$SB/oc"; WS="$SB/ws"; CC="$SB/cc"
mkdir -p "$SK/shared-utils" "$OC/logs" "$WS" "$CC/scripts" "$T/bin" "$T/state" "$T/home"
export H7_STATE="$T/state" H7_DB="$T/state/fixture.db"
cat > "$SK/shared-utils/embedding_health.py" <<'PYEOF'
import json,os,sqlite3,sys
con=sqlite3.connect(os.environ["H7_DB"])
missing=[r[0] for r in con.execute("SELECT s.id FROM sops s WHERE s.deleted_at IS NULL AND NOT EXISTS (SELECT 1 FROM sop_embeddings e WHERE e.sop_id=s.id) ORDER BY s.id")]
total=con.execute("SELECT COUNT(*) FROM sops WHERE deleted_at IS NULL").fetchone()[0]
con.close()
print(json.dumps({"overall":"pass" if not missing else "fail","errors":[] if not missing else [{"reason":"missing"}],"indexes":{"cc_sop":{"live_sops_without_vector":len(missing),"missing_ids":missing,"cc_db_path":os.environ["H7_DB"],"cc_db_state":"live"}},"cc_db_path":os.environ["H7_DB"],"cc_db_state":"live"}))
PYEOF
cp "$ROOT/32-command-center-setup/scripts/run-bounded.sh" "$SK/run-bounded.sh" 2>/dev/null || printf '#!/usr/bin/env bash\nexec "$@"\n' > "$SK/run-bounded.sh"
# fake CC advertises --timeout-ms= (post-fix) and records argv
printf '%s\n' '--timeout-ms= flag' > "$CC/scripts/backfill-sop-embeddings.ts"
python3 -I - "$H7_DB" <<'PYEOF'
import sqlite3,sys
con=sqlite3.connect(sys.argv[1]); con.executescript("CREATE TABLE sops(id TEXT PRIMARY KEY,name TEXT,deleted_at TEXT);CREATE TABLE sop_embeddings(sop_id TEXT PRIMARY KEY,embedding BLOB,embedding_model TEXT,embedding_dims INTEGER);")
for i in range(1,4): con.execute("INSERT INTO sops VALUES(?,?,NULL)",(f"sop-{i}",f"SOP {i}"))
con.commit();con.close()
PYEOF
cat > "$T/stub.py" <<'PYEOF'
import os,sqlite3,sys
with open(os.path.join(os.environ["H7_STATE"],"calls"),"a") as f: f.write(" ".join(sys.argv[1:])+"\n")
if "--force" in sys.argv: raise SystemExit(99)
mode=os.environ.get("C4R_STUB_MODE","ok")
con=sqlite3.connect(os.environ["DATABASE_PATH"])
missing=[r[0] for r in con.execute("SELECT s.id FROM sops s WHERE s.deleted_at IS NULL AND NOT EXISTS (SELECT 1 FROM sop_embeddings e WHERE e.sop_id=s.id) ORDER BY s.id")]
counts={}
for sid in missing:
    n=counts.get(sid,0)+1; counts[sid]=n
    if mode=="hang-then-ok" and sid=="sop-2" and n==1: continue
    if mode=="always-fail" and sid=="sop-2": continue
    con.execute("INSERT INTO sop_embeddings VALUES(?,?,?,3072)",(sid,b"\x01"*8,"gemini-embedding-2"))
con.commit();con.close()
if mode=="always-fail": raise SystemExit(1)
PYEOF
cp "$T/stub.py" "$T/state/stub.py"
cat > "$T/bin/node" <<'EOF'
#!/usr/bin/env bash
case " $* " in *backfill-sop-embeddings*) exec python3 -I "$H7_STATE/stub.py" scripts/backfill-sop-embeddings.ts "$@";; esac
exit 0
EOF
chmod +x "$T/bin/node"
run_step(){ ( set +e; export OC_CONFIG="$OC" SKILLS_DIR="$SK" OC_JSON="$SB/openclaw.json" LOG_FILE="$T/log.txt" PATH="$T/bin:$PATH" H7_STATE="$H7_STATE" H7_DB="$H7_DB" HOME="$T/home" CC_APP_DIR="$CC" BLACKCEO_COMMAND_CENTER_ROOT="$CC"; . "$LIB"; oc_dec8_embeddings_step ) >/dev/null 2>&1; }
missing_now(){ python3 -I -c 'import sqlite3,os;c=sqlite3.connect(os.environ["H7_DB"]);print(c.execute("SELECT COUNT(*) FROM sops s WHERE s.deleted_at IS NULL AND NOT EXISTS (SELECT 1 FROM sop_embeddings e WHERE e.sop_id=s.id)").fetchone()[0])'; }
reset_db(){ python3 -I -c 'import sqlite3,os;c=sqlite3.connect(os.environ["H7_DB"]);c.execute("DELETE FROM sop_embeddings");c.commit()'; rm -f "$H7_STATE/calls"; }

export C4R_STUB_MODE=ok; reset_db; run_step
[ "$(missing_now)" = "0" ] && ok "C4Ra ok stub fills all missing" || bad "C4Ra missing=$(missing_now)"
grep -q -- "--timeout-ms=30000" "$H7_STATE/calls" && grep -q -- "--retries=2" "$H7_STATE/calls" && grep -q -- "--deadline-ms=1740000" "$H7_STATE/calls" && ok "C4Rb H7 passes timeout/retries/deadline flags" || bad "C4Rb calls: $(cat "$H7_STATE/calls" 2>/dev/null)"
grep -q -- "--force" "$H7_STATE/calls" && bad "C4Rc --force passed" || ok "C4Rc no --force"
run_step; [ "$(grep -c backfill "$H7_STATE/calls")" = "1" ] && ok "C4Rd rerun zero missing zero calls" || bad "C4Rd calls=$(grep -c backfill "$H7_STATE/calls" 2>/dev/null)"

export C4R_STUB_MODE=always-fail; reset_db; T0=$(python3 -I -c 'import time;print(time.time())'); run_step; DUR=$(python3 -I -c "import time;print(int(time.time()-$T0))")
[ "$(missing_now)" = "1" ] && ok "C4Re permanent-fail item left missing, step recorded bounded (${DUR}s)" || bad "C4Re missing=$(missing_now) dur=$DUR"
grep -rq "sop-backfill-failed" "$OC/logs" "$T/log.txt" 2>/dev/null && ok "C4Rf failure named sop-backfill-failed" || bad "C4Rf no named record in OC logs/log"

echo "=== $PASS passed, $FAIL failed ==="; [ "$FAIL" -eq 0 ] || exit 1
