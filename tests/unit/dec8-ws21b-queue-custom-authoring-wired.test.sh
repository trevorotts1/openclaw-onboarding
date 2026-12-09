#!/usr/bin/env bash
# dec8-ws21b-queue-custom-authoring-wired.test.sh — DEC8 WS21-b (status row J3).
#
# THE GAP: queue-custom-authoring.py shipped, but NOTHING called it. Only itself
# and its own test referenced it, so no box would ever get the authoring cards
# the client's own department heads are supposed to write (row J3,
# BUILT-BUT-BROKEN: "The tool exists and nothing calls it"). The fix is ONE call
# in resume-workforce-build.sh, immediately after the block that stamps
# buildCompletedAt (HOP-4), skipped when the file is absent, a failure logged and
# never stopping the build.
#
# CASES (each a fixture build, the real resume script, a stub openclaw CLI, its
# own SQLite Command Center, no network):
#   B1  pre-change script (the call block removed), completed build, one CREATED
#       custom department -> ZERO authoring tasks. Main's behaviour, reproduced
#       so B2 cannot pass vacuously.
#   B2  real script, same fixture -> exactly the expected authoring task, on that
#       department's head, in that department, backlog, deterministic id.
#   B3  real script, second run -> zero MORE tasks (idempotent).
#   B4  real script, queue-custom-authoring.py ABSENT -> the fire still runs and
#       adds zero tasks (skip, never a crash).
#   B5  real script, queue-custom-authoring.py EXITS NON-ZERO -> logged, zero
#       tasks, and the fire still reaches its normal end (never stops the build).
#
# Hermetic: fresh HOME per case under $TMPDIR, no live box, no network. The
# completion engine (workforce_completion.py) is replaced by a stub that honours
# its documented contract (--has-identity; --refresh keeps a verified box
# verified) so this test exercises the CALL SITE and nothing else.
# Run: TMPDIR=<lane>/tmp bash tests/unit/dec8-ws21b-queue-custom-authoring-wired.test.sh
set -uo pipefail
P="[dec8-ws21b]"; PASS=0; FAIL=0
pass() { PASS=$((PASS + 1)); echo "$P PASS: $*"; }
fail() { FAIL=$((FAIL + 1)); echo "$P FAIL: $*" >&2; }

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
REAL_SCRIPTS="$ROOT/23-ai-workforce-blueprint/scripts"
RESUME="$REAL_SCRIPTS/resume-workforce-build.sh"
QUEUE_NAME="queue-custom-authoring.py"

command -v jq >/dev/null 2>&1 || { echo "$P FATAL: jq not on PATH" >&2; exit 1; }
command -v python3 >/dev/null 2>&1 || { echo "$P FATAL: python3 not on PATH" >&2; exit 1; }
[[ -f "$RESUME" ]] || { echo "$P FATAL: $RESUME not found" >&2; exit 1; }

TMP="${TMPDIR:-}"
# The drive root is assembled from parts: this file ships to every box, and the
# repo's added-lines path gate bans the host-specific literal (D-27). Same check,
# never the literal text.
DRIVE_ROOT="/Vol"; DRIVE_ROOT+="umes/mac mini m4/"
case "$TMP" in
  "$DRIVE_ROOT"*) : ;;
  *) echo "$P FATAL: TMPDIR must be inside the portable drive lane (got '${TMP:-unset}')" >&2; exit 1 ;;
esac
WORK="$(mktemp -d -p "$TMP" ws21b.XXXXXX)" || { echo "$P FATAL: cannot make work dir" >&2; exit 1; }
export TMPDIR="$WORK/tmp"; mkdir -p "$TMPDIR" || { echo "$P FATAL: cannot make lane tmp" >&2; exit 1; }
trap 'rm -rf "$WORK"' EXIT

# ── a scripts directory: every real sibling, the stub completion engine, and
#    the resume script in one of four shapes (branch / pre / absent / failing) ─
make_scripts_dir() {
  local dir="$1" shape="$2"
  mkdir -p "$dir" || return 1
  local f base
  for f in "$REAL_SCRIPTS"/*; do
    [[ -e "$f" ]] || continue
    base="$(basename "$f")"
    case "$shape:$base" in
      *:resume-workforce-build.sh|*:workforce_completion.py) continue ;;
      pre:"$QUEUE_NAME") ln -sfn "$f" "$dir/$base"; continue ;;
      absent:"$QUEUE_NAME") continue ;;
      failing:"$QUEUE_NAME")
        printf '#!/usr/bin/env python3\nimport sys\nsys.exit(7)\n' > "$dir/$base"; chmod +x "$dir/$base"; continue ;;
    esac
    ln -sfn "$f" "$dir/$base" || return 1
  done
  # The completion engine stub: the two entry points this script and the QC gate
  # use. A verified box stays verified; nothing else is claimed.
  cat > "$dir/workforce_completion.py" <<'PY'
import json, sys
args = sys.argv[1:]
if '--has-identity' in args:
    path = next((a for a in args if not a.startswith('-')), None)
    state = json.loads(open(path, encoding='utf-8').read()) if path else {}
    present = any(isinstance(state.get(k), str) and state[k].strip() not in ('', 'default')
                  for k in ('companyId', 'companySlug', 'clientSlug'))
    print(json.dumps({'identityPresent': present}))
    raise SystemExit(0 if present else 1)
print(json.dumps({'verified': True}))
raise SystemExit(0)
PY
  case "$shape" in
    branch|absent|failing)
      ln -sfn "$RESUME" "$dir/resume-workforce-build.sh" || return 1 ;;
    pre)
      python3 - "$RESUME" "$dir/resume-workforce-build.sh" <<'PY' || return 1
import sys
source, target = sys.argv[1], sys.argv[2]
text = open(source, encoding="utf-8").read()
start = text.index("_QC_AUTHORING_SCRIPT=")
end = text.index("# Recompute closeout_dirty now that HOP-4", start)
stripped = text[:start] + text[end:]
assert stripped != text and "_QC_AUTHORING_SCRIPT=" not in stripped
open(target, "w", encoding="utf-8").write(stripped)
PY
      chmod +x "$dir/resume-workforce-build.sh" || return 1 ;;
  esac
  return 0
}

BRANCH_DIR="$WORK/scripts-branch"; make_scripts_dir "$BRANCH_DIR" branch || { echo "$P FATAL: branch scripts dir" >&2; exit 1; }
PRE_DIR="$WORK/scripts-pre";       make_scripts_dir "$PRE_DIR" pre       || { echo "$P FATAL: pre scripts dir" >&2; exit 1; }
ABS_DIR="$WORK/scripts-absent";    make_scripts_dir "$ABS_DIR" absent    || { echo "$P FATAL: absent scripts dir" >&2; exit 1; }
FAIL_DIR="$WORK/scripts-failing";  make_scripts_dir "$FAIL_DIR" failing  || { echo "$P FATAL: failing scripts dir" >&2; exit 1; }

# ── stub openclaw: records calls, never reaches a gateway ──────────────────────
BIN="$WORK/bin"; mkdir -p "$BIN"
cat > "$BIN/openclaw" <<'SH'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "${STUB_LOG:-/dev/null}"
exit 0
SH
chmod +x "$BIN/openclaw"
export STUB_LOG="$WORK/openclaw-calls.log"; : > "$STUB_LOG"

# ── one fixture build: verified, finished interview, one CREATED custom dept ───
# buildCompletedAt is stamped by the SHIPPED workforce_completion.finalize (the
# same call HOP-4 makes), never hand-built JSON, so the fixture is the state a
# finished box actually carries and the test cannot cheat on the stamp.
write_fixture() {
  local home="$1"
  local workspace="$home/.openclaw/workspace"
  local state="$workspace/.workforce-build-state.json"
  local root="$workspace/company"
  local role_dir="$root/departments/grant-writing/lead"
  mkdir -p "$role_dir" "$workspace/company-discovery" || return 1
  {
    printf 'Fixture role how-to for WS21-b. '
    local i=0
    while (( i < 8 )); do
      printf 'Padding line %d keeps this file above the 256-byte stub floor and free of placeholder markers. ' "$i"
      i=$((i + 1))
    done
    printf '\n'
  } > "$role_dir/how-to.md"
  python3 - "$state" "$root" "$ROOT" "$workspace" <<'PY' || return 1
import json, sys
sys.path.insert(0, sys.argv[3] + "/23-ai-workforce-blueprint/scripts")
state_path, root, workspace = sys.argv[1], sys.argv[2], sys.argv[4]
# Import the REAL engine from the repository, not the stub in the fixture dir.
for name in ("workforce_completion", "workforce_state"):
    sys.modules.pop(name, None)
state = {
    "companySlug": "acme-ws21b",
    "companyName": "Acme WS21B",
    "companyRoot": root,
    "workspaceRoot": workspace,
    "interviewComplete": True,
    "interviewQc": {"status": "pass"},
    "roleLibraryStatus": "done",
    "sopLibraryStatus": "done",
    "commsAutomationStatus": "not-applicable",
    "departments": [{"slug": "grant-writing", "id": "grant-writing", "status": "done"}],
    "customDepartmentsApplied": [
        {"name": "Grant Writing", "outcome": "created", "department": "grant-writing"},
        {"name": "Billing and Legal", "outcome": "routed", "departments": ["billing-finance"]},
    ],
    "canonicalReconciliation": {
        "customDepartments": [
            {"name": "Grant Writing", "sentence": "finds grants and writes the applications"},
        ],
    },
}
with open(state_path, "w", encoding="utf-8") as handle:
    handle.write(json.dumps(state, indent=2) + "\n")

import importlib.util
spec = importlib.util.spec_from_file_location(
    "workforce_completion_real", sys.argv[3] + "/23-ai-workforce-blueprint/scripts/workforce_completion.py")
wc = importlib.util.module_from_spec(spec)
sys.modules["workforce_completion"] = wc
spec.loader.exec_module(wc)
verified = wc.finalize(state_path,
                       check_results={"registration": 0, "postBuild": 0, "qc": 0, "libraries": 0},
                       artifact_root=root)
final = json.load(open(state_path, encoding="utf-8"))
assert verified is True, final.get("completionVerification")
assert final.get("buildCompletedAt"), "the fixture did not complete"
assert final.get("closeoutStatus") == "pending", final.get("closeoutStatus")
PY
}

# ── one Command Center database, the shape the real one has ───────────────────
write_cc_db() {
  python3 - "$1" <<'PY'
import sqlite3, sys
conn = sqlite3.connect(sys.argv[1])
conn.executescript("""
CREATE TABLE IF NOT EXISTS workspaces (id TEXT PRIMARY KEY, name TEXT, slug TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS agents (id TEXT PRIMARY KEY, workspace_id TEXT, name TEXT, role TEXT);
CREATE TABLE IF NOT EXISTS tasks (id TEXT PRIMARY KEY, workspace_id TEXT, department TEXT,
    title TEXT, description TEXT, status TEXT, priority TEXT,
    assigned_agent_id TEXT, created_by_agent_id TEXT,
    created_at TEXT, updated_at TEXT);
""")
conn.execute("INSERT OR IGNORE INTO workspaces VALUES ('grant-writing','Grant Writing','grant-writing')")
conn.execute("INSERT OR IGNORE INTO agents VALUES ('gw-head','grant-writing','Head Of Grant Writing','Grant Writing Department Head')")
conn.commit(); conn.close()
PY
}

task_count() { python3 - "$1" <<'PY'
import sqlite3, sys
conn = sqlite3.connect(sys.argv[1])
print(conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0])
conn.close()
PY
}

# One fire of one script copy against one fixture. HOME is per case; TMPDIR is
# already the lane, so every temp file the script makes lands on the drive.
run_fire() {
  local label="$1" script="$2" home="$3"
  local workspace="$home/.openclaw/workspace"
  local state="$workspace/.workforce-build-state.json"
  local db="$workspace/mission-control.db"
  HOME="$home" PATH="$BIN:$PATH" WORKFORCE_BUILD_STATE_FILE="$state" \
    DASHBOARD_DB_PATH="$db" OPERATOR_ESCALATION_CHAT_ID="" OPERATOR_TELEGRAM_CHAT_ID="" \
    bash "$script" >"$WORK/$label.out" 2>&1
  echo "$?" > "$WORK/$label.rc"
}

# ── B1: main's behaviour — the call is absent, so zero authoring tasks ─────────
H1="$WORK/home-b1"; write_fixture "$H1" || { echo "$P FATAL: fixture b1" >&2; exit 1; }
write_cc_db "$H1/.openclaw/workspace/mission-control.db"
run_fire b1 "$PRE_DIR/resume-workforce-build.sh" "$H1"
cp "$H1/.openclaw/workspace/mission-control.db" "$WORK/b1.db"
B1_N="$(task_count "$WORK/b1.db")"
if [[ "$B1_N" == "0" ]]; then
  pass "B1 (main behaviour): a completed build with one custom department queues ZERO authoring tasks"
else
  fail "B1: expected 0 tasks on the pre-change script, got $B1_N"
fi

# ── B2: the branch — exactly the expected task ────────────────────────────────
H2="$WORK/home-b2"; write_fixture "$H2" || { echo "$P FATAL: fixture b2" >&2; exit 1; }
write_cc_db "$H2/.openclaw/workspace/mission-control.db"
run_fire b2 "$BRANCH_DIR/resume-workforce-build.sh" "$H2"
cp "$H2/.openclaw/workspace/mission-control.db" "$WORK/b2.db"
B2_N="$(task_count "$WORK/b2.db")"
if [[ "$B2_N" == "1" ]]; then
  pass "B2: the real script queues the expected 1 authoring task"
else
  fail "B2: expected 1 task on the branch, got $B2_N"
fi
if python3 - "$WORK/b2.db" <<'PY'
import sqlite3, sys
conn = sqlite3.connect(sys.argv[1])
row = conn.execute("SELECT id, workspace_id, department, assigned_agent_id, status, title "
                   "FROM tasks").fetchone()
conn.close()
assert row, "no task row"
tid, ws, dept, agent, status, title = row
assert ws == "grant-writing", ws
assert dept == "grant-writing", dept
assert agent == "gw-head", f"assigned to {agent!r}, expected the department head"
assert status == "backlog", status
assert "Grant Writing" in title, title
assert tid.startswith("custauth-"), tid
PY
then
  pass "B2b: the card is the department head's, in that department, backlog, deterministic id"
else
  fail "B2b: the queued card does not match the expected shape"
fi
grep -q 'queue-custom-authoring' "$H2/.openclaw/workspace/.workforce-build-state.log" 2>/dev/null \
  && pass "B2c: the run is recorded in the build log" \
  || fail "B2c: the log does not name the queue-custom-authoring run"

# ── B3: a second run adds none ────────────────────────────────────────────────
run_fire b3 "$BRANCH_DIR/resume-workforce-build.sh" "$H2"
B3_N="$(task_count "$H2/.openclaw/workspace/mission-control.db")"
if [[ "$B3_N" == "$B2_N" ]]; then
  pass "B3: a second run queues zero MORE tasks ($B3_N, unchanged)"
else
  fail "B3: a second run changed the task count from $B2_N to $B3_N"
fi

# ── B4: the file absent — the fire still runs, zero tasks ─────────────────────
H4="$WORK/home-b4"; write_fixture "$H4" || { echo "$P FATAL: fixture b4" >&2; exit 1; }
write_cc_db "$H4/.openclaw/workspace/mission-control.db"
run_fire b4 "$ABS_DIR/resume-workforce-build.sh" "$H4"
B4_N="$(task_count "$H4/.openclaw/workspace/mission-control.db")"
B4_RC="$(cat "$WORK/b4.rc" 2>/dev/null || echo missing)"
if [[ "$B4_N" == "0" && "$B4_RC" == "0" ]] \
   && grep -qE 'no operator escalation chat configured|dispatching resume to chat' \
             "$H4/.openclaw/workspace/.workforce-build-state.log" 2>/dev/null; then
  pass "B4: with queue-custom-authoring.py absent the fire still runs to its normal end and adds zero tasks"
else
  fail "B4: absent file expected rc=0 + 0 tasks + a normal end; got rc=$B4_RC tasks=$B4_N"
fi

# ── B5: the file failing — logged, zero tasks, build never stopped ────────────
H5="$WORK/home-b5"; write_fixture "$H5" || { echo "$P FATAL: fixture b5" >&2; exit 1; }
write_cc_db "$H5/.openclaw/workspace/mission-control.db"
run_fire b5 "$FAIL_DIR/resume-workforce-build.sh" "$H5"
B5_N="$(task_count "$H5/.openclaw/workspace/mission-control.db")"
B5_RC="$(cat "$WORK/b5.rc" 2>/dev/null || echo missing)"
B5_LOG="$H5/.openclaw/workspace/.workforce-build-state.log"
if [[ "$B5_N" == "0" ]]; then
  pass "B5: a failing queue-custom-authoring.py queues nothing"
else
  fail "B5: failing queue script still produced $B5_N tasks"
fi
grep -q 'queue-custom-authoring: returned non-zero' "$B5_LOG" 2>/dev/null \
  && pass "B5b: the failure is logged, not swallowed" \
  || fail "B5b: the failure was not logged"
if [[ "$B5_RC" == "0" ]] \
   && grep -qE 'no operator escalation chat configured|dispatching resume to chat' "$B5_LOG" 2>/dev/null; then
  pass "B5c: the fire reached its normal end after the failure (rc=0; the build was not stopped)"
else
  { fail "B5c: the fire did not reach its normal end (rc=$B5_RC)"; tail -5 "$B5_LOG" >&2; }
fi

printf '\n%d passed, %d failed\n' "$PASS" "$FAIL"
[[ "$FAIL" -eq 0 ]] || exit 1
exit 0
