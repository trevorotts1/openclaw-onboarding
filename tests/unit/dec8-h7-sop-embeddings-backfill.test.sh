#!/usr/bin/env bash
# dec8-h7-sop-embeddings-backfill.test.sh (HOTFIX H7, 2026-12-11)
#
# Canary evidence: Mac live CC 3435 sops, 3434 vectors, 1 missing vector; Monique
# VPS 688 procedures without vectors. The updater embeddings step reported the
# gap but never ran the CC repo's own scripts/backfill-sop-embeddings.ts, so the
# fleet never filled missing SOP vectors on its own. This test proves the step
# 9 wiring in update-skills.sh:
#   before: missing SOPs present -> stub backfill called exactly once, no
#           --force, DATABASE_PATH = the resolved live CC DB, missing ids only
#           (the stub inserts precisely the ids the health JSON named missing).
#   after:  rerun with zero missing -> stub NOT called again.
# Hermetic: fake health script, fake CC checkout, stub node. No network, no
# real embedding call, no secret value ever printed (only presence tested).
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
US="${US_OVERRIDE:-$ROOT/update-skills.sh}"
PASS=0; FAIL=0
ok()  { printf '  ok   %s\n' "$1"; PASS=$((PASS+1)); }
bad() { printf '  FAIL %s\n' "$1"; FAIL=$((FAIL+1)); }
T="$(mktemp -d "${TMPDIR:-/tmp}/h7.XXXXXX")" || { echo "FAIL no temp dir"; exit 1; }
trap 'rm -rf "$T"' EXIT
mkdir -p "$T/lane-tmp-ok"
export TMPDIR="$T/lane-tmp-ok"

extract_block() {
  awk -v b="$1" -v e="$2" 'index($0, b) == 1 { f = 1 } f { print } f && index($0, e) == 1 { exit }' "$US"
}
LIB="$T/dec8lib.sh"
{
  extract_block '#=== BEGIN DEC8-UPDATE-ORDER-V1' '#=== END DEC8-UPDATE-ORDER-V1'
  extract_block '#=== BEGIN ONB-RUNRECORD ===' '#=== END ONB-RUNRECORD ==='
} > "$LIB"
bash -n "$LIB" || { bad "extracted library does not parse"; echo "=== $PASS passed, $FAIL failed ==="; exit 1; }

# --- sandbox box ---------------------------------------------------------
SB="$T/box"; SK="$SB/skills"; OC="$SB/oc"; WS="$SB/ws"; CC="$SB/cc"
mkdir -p "$SK/shared-utils" "$OC/logs" "$WS" "$CC/scripts" "$CC/node_modules/.bin" "$T/bin" "$T/state"
printf '{"env":{"vars":{"GOOGLE_API_KEY":"fixture-google-key-not-real"}}}' > "$SB/openclaw.json"
printf 'fake-key\n' > "$T/fixture-visible-not-secret"

# --- fake embedding_health.py: honest JSON from the fixture DB -----------
cat > "$SK/shared-utils/embedding_health.py" <<'PYEOF'
import json, os, sqlite3, sys
state = os.environ["H7_STATE"]
db_path = os.environ["H7_DB"]
with open(os.path.join(state, "health-calls"), "a") as fh:
    fh.write("call\n")
if "--json" in sys.argv:
    con = sqlite3.connect(db_path)
    missing = [r[0] for r in con.execute(
        "SELECT s.id FROM sops s WHERE s.deleted_at IS NULL AND NOT EXISTS "
        "(SELECT 1 FROM sop_embeddings e WHERE e.sop_id=s.id) ORDER BY s.id")]
    total = con.execute("SELECT COUNT(*) FROM sops WHERE deleted_at IS NULL").fetchone()[0]
    emb = con.execute("SELECT COUNT(*) FROM sop_embeddings").fetchone()[0]
    con.close()
    overall = "pass" if not missing else "fail"
    print(json.dumps({
        "overall": overall,
        "errors": [] if not missing else [{"reason": f"{len(missing)} SOP(s) without a vector"}],
        "indexes": {"cc_sop": {
            "live_sops_total": total,
            "live_sops_without_vector": len(missing),
            "missing_ids": missing,
            "cc_db_path": db_path,
            "cc_db_state": "live",
        }},
        "cc_db_path": db_path, "cc_db_state": "live",
    }))
raise SystemExit(0)
PYEOF
cp "$ROOT/32-command-center-setup/scripts/run-bounded.sh" "$SK/run-bounded.sh" 2>/dev/null || printf '#!/usr/bin/env bash\nexec "$@"\n' > "$SK/run-bounded.sh"

# --- stub backfill in a fake CC checkout ---------------------------------
# Records argv + DATABASE_PATH, then inserts vectors for exactly the ids that
# were missing at call time (main's backfill contract: skip existing, embed
# missing only; never --force from the updater).
cat > "$CC/scripts/backfill-sop-embeddings.ts" <<'USEOF'
PLACEHOLDER
USEOF

# --- fixture DB: 5 live SOPs, 2 embedded, 3 missing (ids m-1..m-3) --------
export H7_STATE="$T/state" H7_DB="$T/state/fixture.db"
python3 -I - "$H7_DB" <<'PYEOF'
import sqlite3, sys
con = sqlite3.connect(sys.argv[1])
con.executescript("""
CREATE TABLE sops (id TEXT PRIMARY KEY, name TEXT, deleted_at TEXT);
CREATE TABLE sop_embeddings (sop_id TEXT PRIMARY KEY, embedding BLOB, embedding_model TEXT, embedding_dims INTEGER);
""")
for i in range(1, 6):
    con.execute("INSERT INTO sops VALUES (?,?,NULL)", (f"sop-{i}", f"SOP {i}"))
for i in (4, 5):
    con.execute("INSERT INTO sop_embeddings VALUES (?,?,?,3072)", (f"sop-{i}", b"\x00"*8, "gemini-embedding-2"))
con.commit(); con.close()
PYEOF
mkdir -p "$CC/scripts"
cat > "$CC/scripts/backfill-sop-embeddings.ts" <<'USEOF'
USEOF
cat > "$T/stub-backfill.py" <<'PYEOF'
import os, sqlite3, sys
state = os.environ["H7_STATE"]
with open(os.path.join(state, "backfill-calls"), "a") as fh:
    fh.write(" ".join(sys.argv[1:]) + "\nDATABASE_PATH=" + os.environ.get("DATABASE_PATH", "") + "\n")
if "--force" in sys.argv:
    raise SystemExit(99)
db_path = os.environ["DATABASE_PATH"]
con = sqlite3.connect(db_path)
missing = [r[0] for r in con.execute(
    "SELECT s.id FROM sops s WHERE s.deleted_at IS NULL AND NOT EXISTS "
    "(SELECT 1 FROM sop_embeddings e WHERE e.sop_id=s.id) ORDER BY s.id")]
for sid in missing:
    con.execute("INSERT INTO sop_embeddings VALUES (?,?,?,3072)", (sid, b"\x01"*8, "gemini-embedding-2"))
con.commit(); con.close()
with open(os.path.join(state, "backfill-embedded"), "a") as fh:
    for sid in missing:
        fh.write(sid + "\n")
PYEOF

# stub node: last-resort. The wiring under test calls the CC script through
# `node --import tsx scripts/...`; the fake node here runs the python stub so
# the fixture proves selection, invocation and idempotence without any real
# embedding provider. A real box has tsx in devDependencies (CC package.json).
cat > "$T/bin/node" <<'EOF'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "$H7_STATE/node-calls"
case " $* " in
  *"backfill-sop-embeddings"*)
    [ "${H7_FAIL_BACKFILL:-0}" = "1" ] && exit 1
    exec python3 -I "$H7_STATE/stub-backfill.py" scripts/backfill-sop-embeddings.ts
    ;;
esac
exit 0
EOF
chmod +x "$T/bin/node"
cp "$T/stub-backfill.py" "$H7_STATE/stub-backfill.py"

run_step() {
  (
    set +e
    export OC_CONFIG="$OC" SKILLS_DIR="$SK" OC_JSON="$SB/openclaw.json" LOG_FILE="$T/log.txt"
    export PATH="$T/bin:$PATH" H7_STATE="$H7_STATE" H7_DB="$H7_DB" HOME="$T/home"
    export CC_APP_DIR="$CC" BLACKCEO_COMMAND_CENTER_ROOT="$CC"
    mkdir -p "$T/home"
    . "$LIB"
    oc_dec8_embeddings_step
  ) >/dev/null 2>&1
  return 0
}
calls() { [ -f "$H7_STATE/$1" ] && grep -c '^scripts/backfill' "$H7_STATE/$1" || echo 0; }
missing_now() {
  python3 -I -c 'import sqlite3,os; c=sqlite3.connect(os.environ["H7_DB"]); print(c.execute("SELECT COUNT(*) FROM sops s WHERE s.deleted_at IS NULL AND NOT EXISTS (SELECT 1 FROM sop_embeddings e WHERE e.sop_id=s.id)").fetchone()[0])'
}

# --- before: 3 missing -> exactly 1 backfill call, missing ids only ------
rm -f "$H7_STATE/backfill-calls" "$H7_STATE/backfill-embedded" "$H7_STATE/node-calls"
BEFORE="$(missing_now)"
run_step
AFTER="$(missing_now)"
[ "$BEFORE" = "3" ] && [ "$AFTER" = "0" ] \
  && ok "H7a before=3 missing, after=0 missing (fixture DB)" \
  || bad "H7a before=$BEFORE after=$AFTER"
[ "$(calls backfill-calls)" = "1" ] \
  && ok "H7b stub backfill called exactly once" \
  || bad "H7b backfill calls file: $(cat "$H7_STATE/backfill-calls" 2>/dev/null)"
grep -q "backfill-sop-embeddings" "$H7_STATE/backfill-calls" 2>/dev/null \
  && ok "H7c invoked scripts/backfill-sop-embeddings.ts" \
  || bad "H7c backfill script path not in stub argv"
if grep -q -- "--force" "$H7_STATE/backfill-calls" 2>/dev/null; then
  bad "H7d updater must never pass --force"
else
  ok "H7d no --force (missing-only contract)"
fi
grep -q "DATABASE_PATH=$H7_DB" "$H7_STATE/backfill-calls" 2>/dev/null \
  && ok "H7e DATABASE_PATH is the health-resolved live DB" \
  || bad "H7e DATABASE_PATH mismatch: $(cat "$H7_STATE/backfill-calls" 2>/dev/null)"
EMBEDDED="$(sort "$H7_STATE/backfill-embedded" 2>/dev/null | paste -sd, -)"
[ "$EMBEDDED" = "sop-1,sop-2,sop-3" ] \
  && ok "H7f embedded exactly the before-missing set ($EMBEDDED)" \
  || bad "H7f embedded set: [$EMBEDDED]"
grep -q "fixture-google-key-not-real" "$T/log.txt" 2>/dev/null \
  && bad "H7g a secret value leaked into the log" \
  || ok "H7g no secret value in the updater log"

# --- after: rerun with zero missing -> zero further calls ----------------
run_step
[ "$(calls backfill-calls)" = "1" ] \
  && ok "H7h rerun with zero missing made zero backfill calls" \
  || bad "H7h backfill calls after rerun: $(calls backfill-calls)"
[ "$(missing_now)" = "0" ] \
  && ok "H7i still zero missing after rerun" \
  || bad "H7i missing after rerun: $(missing_now)"

echo "=== $PASS passed, $FAIL failed ==="
[ "$FAIL" -eq 0 ] || exit 1
exit 0
