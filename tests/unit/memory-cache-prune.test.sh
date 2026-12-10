#!/usr/bin/env bash
# tests/unit/memory-cache-prune.test.sh — Skill 31 memory maintenance.
# Drives the real scripts against throwaway agent DBs and a fake `openclaw` CLI.
# No gateway, no network, never touches ~/.openclaw.
#
#   A. memory-cache-prune.sh deletes stale-key rows and old orphans, keeps live
#      rows and orphans inside the grace period, and judges each agent against
#      ITS OWN index stamp (an agent re-stamped first keeps its fresh rows).
#   B. --dry-run writes nothing.
#   C. a DB holding free pages but no dead rows is compacted.
#   D. memory-index-check.sh is read-only and exits 1 on drift, 0 when healthy.
#   E. install.sh schedules both jobs as silent command crons, is idempotent,
#      and honors a tombstone.
#   F. E6 (DEC 8): memory-index-check.sh reports the memory index PER REGISTERED
#      AGENT — an agent whose store holds no chunks, and a registered agent with
#      no store at all, are named and exit 1; a fully built roster exits 0; with
#      no roster on disk it says coverage is UNKNOWN instead of guessing.
#   G. octet_length fallback (DEC 10, spec item 2): agent DBs at schema 45 use
#      octet_length() (SQLite >= 3.43 only); on older SQLite any statement that
#      prepares that schema dies "no such function: octet_length". The prune
#      registers a Python fallback right after connect. G seeds a DB whose
#      schema uses octet_length() in a generated column + CHECK + expression
#      index (seeded WITH the function registered on the setup connection —
#      old SQLite rejects the schema before the prune could ever run if it is
#      absent there), then runs the real prune under a faithful missing-function
#      mock (sitecustomize deletes the builtin, so the schema cannot be
#      prepared without the prune's fallback). A control copy of the prune with
#      the fallback line stripped must FAIL under the same mock, rows untouched.
#      G also checks --dry-run writes nothing and the fallback lambda semantics.
set -uo pipefail
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
S="$REPO/31-upgraded-memory-system"
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
export OPENCLAW_AGENTS_DIR="$T/agents" MEMORY_PRUNE_LOG_DIR="$T/logs"
fail=0
check() { if [ "$2" = "$3" ]; then echo "PASS $1"; else echo "FAIL $1: got '$2' want '$3'"; fail=1; fi; }

# seed <agent> <index-key> — cache rows: live, stale key, old orphan, fresh orphan
seed() {
  mkdir -p "$T/agents/$1/agent"
  python3 - "$T/agents/$1/agent/openclaw-agent.sqlite" "$2" <<'PY'
import sqlite3, sys, time
db, key = sys.argv[1:]
now = int(time.time() * 1000); old = now - 30 * 86400000
c = sqlite3.connect(db)
c.executescript("""
CREATE TABLE memory_index_meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE memory_index_chunks(id TEXT PRIMARY KEY, hash TEXT NOT NULL);
CREATE TABLE memory_embedding_cache(provider TEXT, model TEXT, provider_key TEXT, hash TEXT,
  embedding BLOB, dims INTEGER, updated_at INTEGER, PRIMARY KEY(provider, model, provider_key, hash));
INSERT INTO memory_index_chunks VALUES('c1', 'h-live');""")
c.execute("INSERT INTO memory_index_meta VALUES('memory_index_meta_v1', ?)",
          ('{"provider":"gemini","providerKey":"%s","vectorDims":3072}' % key,))
for k, h, t in ((key, "h-live", old), ("stalekey", "h-live", old),
                (key, "h-gone-old", old), (key, "h-gone-new", now)):
    c.execute("INSERT INTO memory_embedding_cache VALUES('gemini','m',?,?,x'00',1,?)", (k, h, t))
c.commit()
PY
}
left() { python3 -c "import sqlite3,sys;print(','.join(k+':'+h for k,h in sqlite3.connect(sys.argv[1]).execute('select provider_key,hash from memory_embedding_cache order by 1,2')))" "$T/agents/$1/agent/openclaw-agent.sqlite"; }
sha() { shasum "$T/agents/$1/agent/openclaw-agent.sqlite" | cut -d' ' -f1; }

seed main keyA; seed dept-x keyB

# ---- B. dry run ----
bash "$S/scripts/memory-cache-prune.sh" --dry-run >/dev/null
check "B dry-run leaves rows" "$(left main)" "keyA:h-gone-new,keyA:h-gone-old,keyA:h-live,stalekey:h-live"

# ---- A. prune ----
bash "$S/scripts/memory-cache-prune.sh" >/dev/null; rc=$?
check "A exit code" "$rc" "0"
check "A main pruned" "$(left main)" "keyA:h-gone-new,keyA:h-live"
check "A dept-x judged by its own key" "$(left dept-x)" "keyB:h-gone-new,keyB:h-live"
check "A ledger summary" "$(tail -1 "$T/logs/memory-cache-prune.jsonl" | python3 -c 'import json,sys;print(json.load(sys.stdin)["rows"])')" "4"

# ---- C. compaction of free pages with nothing to delete ----
python3 - "$T/agents/main/agent/openclaw-agent.sqlite" <<'PY'
import sqlite3, sys
c = sqlite3.connect(sys.argv[1])
c.execute("CREATE TABLE junk(b BLOB)"); c.executemany("INSERT INTO junk VALUES(zeroblob(4096))", [()] * 600)
c.commit(); c.execute("DROP TABLE junk"); c.commit()
PY
free() { python3 -c "import sqlite3,sys;print(sqlite3.connect(sys.argv[1]).execute('pragma freelist_count').fetchone()[0] > 0)" "$T/agents/main/agent/openclaw-agent.sqlite"; }
check "C free pages seeded" "$(free)" "True"
VACUUM_FREE_MB=1 bash "$S/scripts/memory-cache-prune.sh" >/dev/null
check "C compacted" "$(free)" "False"
check "C rows untouched" "$(left main)" "keyA:h-gone-new,keyA:h-live"

# ---- D. index check ----
before="$(sha dept-x)"
bash "$S/scripts/memory-index-check.sh" >/dev/null; rc=$?
check "D drift detected (dept-x keyB vs main keyA)" "$rc" "1"
check "D read-only" "$(sha dept-x)" "$before"
python3 -c "import sqlite3,sys;c=sqlite3.connect(sys.argv[1]);c.execute(\"update memory_index_meta set value=replace(value,'keyB','keyA')\");c.commit()" "$T/agents/dept-x/agent/openclaw-agent.sqlite"
bash "$S/scripts/memory-index-check.sh" >/dev/null; rc=$?
check "D healthy" "$rc" "0"

# ---- E. installer against a fake openclaw CLI ----
mkdir -p "$T/bin" "$T/home"
cat > "$T/bin/openclaw" <<'SH'
#!/usr/bin/env bash
# fake: `cron list --json` serves $FAKE_JOBS; `cron add` appends a job and logs argv
[ "$1 $2" = "cron list" ] || [ "$1 $2" = "cron add" ] || exit 0
if [ "$2" = "list" ]; then [ "${3:-}" = "--help" ] && exit 0; cat "$FAKE_JOBS"; exit 0; fi
printf '%s\n' "$*" >> "$FAKE_LOG"
python3 - "$FAKE_JOBS" "$@" <<'PY'
import json, sys
path, args = sys.argv[1], sys.argv[2:]
jobs = json.load(open(path)); jobs["jobs"].append({"name": args[args.index("--name") + 1]})
json.dump(jobs, open(path, "w"))
PY
SH
chmod +x "$T/bin/openclaw"
export FAKE_JOBS="$T/jobs.json" FAKE_LOG="$T/cron-add.log"
echo '{"jobs":[]}' > "$FAKE_JOBS"; : > "$FAKE_LOG"
run_install() { HOME="$T/home" PATH="$T/bin:$PATH" bash "$S/install.sh" --idempotent >/dev/null; }
run_install; rc=$?
check "E install exit" "$rc" "0"
check "E two jobs added" "$(wc -l < "$FAKE_LOG" | tr -d ' ')" "2"
check "E all silent command crons" "$(grep -c -- '--no-deliver --command bash ' "$FAKE_LOG")" "2"
check "E check job is the read-only script" "$(grep -c 'memory-index-check.sh' "$FAKE_LOG")" "1"
check "E nothing re-embeds" "$(grep -c -E 'memory index|--force' "$FAKE_LOG")" "0"
run_install
check "E idempotent re-run" "$(wc -l < "$FAKE_LOG" | tr -d ' ')" "2"
echo '{"jobs":[]}' > "$FAKE_JOBS"; : > "$FAKE_LOG"
mkdir -p "$T/home/.openclaw/workspace/.cron-tombstones"
touch "$T/home/.openclaw/workspace/.cron-tombstones/memory-cache-prune"
run_install
check "E tombstone honored" "$(grep -c 'name memory-cache-prune' "$FAKE_LOG")" "0"

# ---- F. E6: the index is reported per REGISTERED agent ----
# A store that exists but holds no chunks is not an index. Before this, the
# check skipped it (and any registered agent with no store) and still exited 0.
F="$T/f"; rm -rf "$F"; mkdir -p "$F/agents"
fmk() { # fmk <agent> <chunks> <providerKey>
  mkdir -p "$F/agents/$1/agent"; rm -f "$F/agents/$1/agent/openclaw-agent.sqlite"
  python3 - "$F/agents/$1/agent/openclaw-agent.sqlite" "$2" "$3" <<'PY'
import json, sqlite3, sys
db, n, key = sys.argv[1], int(sys.argv[2]), sys.argv[3]
c = sqlite3.connect(db)
c.executescript("""CREATE TABLE memory_index_meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE memory_index_chunks(id TEXT PRIMARY KEY);""")
c.executemany("INSERT INTO memory_index_chunks VALUES(?)", [(f"c{i}",) for i in range(n)])
c.execute("INSERT INTO memory_index_meta VALUES('memory_index_meta_v1', ?)",
          (json.dumps({"provider": "ollama", "providerKey": key, "vectorDims": 768}),))
c.commit()
PY
}
froster() { python3 -c "import json,sys;json.dump({'agents':{'entries':{a:{} for a in sys.argv[1].split(',')}}},open(sys.argv[2],'w'))" "$1" "$F/openclaw.json"; }
fcheck() { env -u OPENCLAW_AGENTS_DIR -u OPENCLAW_CONFIG OPENCLAW_STATE_DIR="$F" MEMORY_PRUNE_LOG_DIR="$F/logs" bash "$S/scripts/memory-index-check.sh"; }

fmk main 3 k-main; fmk dept-built 2 k-main; fmk dept-empty 0 k-main
froster "main,dept-built,dept-empty,dept-nostore"
out="$(fcheck)"; rc=$?
check "F unbuilt agent fails the run" "$rc" "1"
check "F zero-chunk agent is named" "$(grep -c 'UNBUILT dept-empty' <<<"$out")" "1"
check "F registered agent with no store is named" "$(grep -c 'UNBUILT dept-nostore' <<<"$out")" "1"
check "F a built agent is not named" "$(grep -c 'UNBUILT dept-built' <<<"$out")" "0"

froster "main,dept-built"
fmk dept-empty 4 k-main; fmk dept-nostore 1 k-main
out="$(fcheck)"; rc=$?
check "F fully built roster exits 0" "$rc" "0"
check "F coverage is counted" "$(grep -c 'registered agents: 2   with no store: 0' <<<"$out")" "1"

# No roster on disk: say UNKNOWN, never imply the agents were checked.
rm -f "$F/openclaw.json"
out="$(fcheck)"; rc=$?
check "F missing roster is UNKNOWN, not a silent pass" "$(grep -c 'registered agents: UNKNOWN' <<<"$out")" "1"
check "F missing roster keeps the drift answer" "$rc" "0"

# ---- G. octet_length fallback: prune works on a schema-45 style DB ----
# Correct on old SQLite the fixture itself must register octet_length on its
# setup connection: preparing a generated column / expression index that names
# an unknown function is rejected before any row exists, so an unregistered
# fixture never reaches the prune (and a seeded-without-it DB would be a
# malformed file, not the production schema-45 DB the runtime created).
# The prune run then happens under PYTHONPATH sitecustomize, which deletes the
# modern builtin on every new connection (create_function(name, 1, None)) —
# the faithful simulation of pre-3.43 SQLite, where octet_length simply does
# not exist. On such a connection the schema cannot even be prepared
# (sqlite_master read fails "malformed database schema") unless the prune
# registers its fallback right after connect. The stripped-prune control below
# fails under the identical mock, so this test cannot pass on the builtin.
G="$T/g"; mkdir -p "$G/agents/oct/agent" "$G/logs" "$G/mockold"
cat > "$G/mockold/sitecustomize.py" <<'PY'
import sqlite3

_orig_connect = sqlite3.connect


def _connect(*args, **kwargs):
    con = _orig_connect(*args, **kwargs)
    con.create_function("octet_length", 1, None)
    return con


sqlite3.connect = _connect
PY
gseed() { # gseed <db> — octet_length registered on THIS setup connection only
python3 - "$1" <<'PY'
import sqlite3, sys, time
db = sys.argv[1]
now = int(time.time() * 1000); old = now - 30 * 86400000
c = sqlite3.connect(db)
c.create_function("octet_length", 1, lambda v: None if v is None else len(v.encode("utf-8") if isinstance(v, str) else bytes(v)), deterministic=True)
c.executescript("""
CREATE TABLE memory_index_meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE memory_index_chunks(id TEXT PRIMARY KEY, hash TEXT NOT NULL);
CREATE TABLE memory_embedding_cache(provider TEXT, model TEXT, provider_key TEXT, hash TEXT,
  embedding BLOB, dims INTEGER, updated_at INTEGER, PRIMARY KEY(provider, model, provider_key, hash));
CREATE TABLE transcript_events(session_id TEXT NOT NULL, seq INTEGER NOT NULL, body TEXT,
  oct INTEGER GENERATED ALWAYS AS (octet_length(coalesce(body,''))) VIRTUAL,
  PRIMARY KEY(session_id, seq), CHECK(octet_length(coalesce(body,''))>=0));
CREATE INDEX te_oct ON transcript_events(octet_length(coalesce(body,'')));
INSERT INTO memory_index_chunks VALUES('c1', 'h-live');
INSERT INTO transcript_events(session_id, seq, body) VALUES('s1', 1, 'héllo'), ('s2', 2, 'abc'), ('s3', 3, NULL);""")
c.execute("INSERT INTO memory_index_meta VALUES('memory_index_meta_v1', ?)",
          ('{"provider":"gemini","providerKey":"keyA","vectorDims":3072}',))
for h, t in (("h-live", old), ("h-gone-old", old)):
    c.execute("INSERT INTO memory_embedding_cache VALUES('gemini','m','keyA',?,x'00',1,?)", (h, t))
c.commit()
PY
}
gseed "$G/agents/oct/agent/openclaw-agent.sqlite"
gleft() { python3 -c "import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); c.create_function('octet_length',1,lambda v: None if v is None else len(v.encode('utf-8') if isinstance(v,str) else bytes(v)),deterministic=True); print(','.join(r[0] for r in c.execute('select hash from memory_embedding_cache order by 1')))" "$1"; }
# Prune runs under the missing-function mock: without the prune's own fallback
# registration the schema cannot be prepared and the run must fail.
OPENCLAW_AGENTS_DIR="$G/agents" MEMORY_PRUNE_LOG_DIR="$G/logs" PYTHONPATH="$G/mockold" bash "$S/scripts/memory-cache-prune.sh" --dry-run >/dev/null; rc=$?
check "G dry-run under missing octet_length exits 0" "$rc" "0"
check "G dry-run writes nothing" "$(gleft "$G/agents/oct/agent/openclaw-agent.sqlite")" "h-gone-old,h-live"
OPENCLAW_AGENTS_DIR="$G/agents" MEMORY_PRUNE_LOG_DIR="$G/logs" PYTHONPATH="$G/mockold" bash "$S/scripts/memory-cache-prune.sh" >/dev/null; rc=$?
check "G prune under missing octet_length exits 0" "$rc" "0"
check "G prune still prunes dead rows" "$(gleft "$G/agents/oct/agent/openclaw-agent.sqlite")" "h-live"
# Before/after control: the same prune with the fallback line stripped MUST
# fail under the identical mock (rc 1, rows untouched). If this control ever
# passes rc 0, the mock has stopped simulating old SQLite and G above is void.
sed '/create_function("octet_length"/d' "$S/scripts/memory-cache-prune.sh" > "$G/prune-no-fallback.sh"
check "G control stripped of fallback" "$(grep -c 'create_function("octet_length"' "$G/prune-no-fallback.sh" || true)" "0"
mkdir -p "$G/agents-ctl/oct/agent" "$G/logs-ctl"
gseed "$G/agents-ctl/oct/agent/openclaw-agent.sqlite"
OPENCLAW_AGENTS_DIR="$G/agents-ctl" MEMORY_PRUNE_LOG_DIR="$G/logs-ctl" PYTHONPATH="$G/mockold" bash "$G/prune-no-fallback.sh" >/dev/null 2>&1; rc=$?
check "G control without fallback fails under mock" "$rc" "1"
check "G control leaves rows untouched" "$(gleft "$G/agents-ctl/oct/agent/openclaw-agent.sqlite")" "h-gone-old,h-live"
# The fallback lambda itself (extracted semantics): utf-8 str, blob, NULL.
check "G fallback lambda semantics" "$(python3 -c "
import sqlite3
c = sqlite3.connect(':memory:')
c.create_function('octet_length', 1, lambda v: None if v is None else len(v.encode('utf-8') if isinstance(v, str) else bytes(v)), deterministic=True)
print(c.execute(\"select octet_length('héllo'), octet_length(x'00ff'), octet_length(NULL)\").fetchone())" | tr -d ' ')" "(6,2,None)"
# Registration must sit right after the (only) connect in the prune script.
check "G octet_length registered after connect" "$(grep -A2 'sqlite3.connect' "$S/scripts/memory-cache-prune.sh" | grep -c 'create_function(\"octet_length\"')" "1"
check "G exactly one connect site" "$(grep -c 'sqlite3.connect' "$S/scripts/memory-cache-prune.sh")" "1"

exit $fail
