#!/usr/bin/env bash
# WS2 (DEC 8) — the roll really runs the consolidation, with the REAL tools.
#
# Replaces the old test whose stand-in tool accepted `--check` and returned 1
# (defect 16: the real tool did neither, so the test was a false green). This
# file sources the real `oc_convert_core_company` / departments step out of the
# checkout's update-skills.sh and runs the REAL
# 23-ai-workforce-blueprint/scripts/core-company-convert.py and
# core_roster.py against a temp box built here. The only stand-in is a fake
# `openclaw` on PATH: no real gateway, no real box, no network.
#
# Every check must FAIL on main and PASS on the branch:
#   u1 an unconverted box ends with STATUS=consolidated and fewer agents
#   u2 the tool is never called with an argument it rejects
#   u3 a refused conversion leaves a core-company entry in the record warnings
#   u4 a mergeable half-moved tree merges (reindex-pending warning), and a
#      genuinely unclassifiable tree still refuses (refused warning)
#   u5 a converted box with one extra shipped agent fails the count check
#   u6 the limit step's line number is lower than the conversion call's, and
#      the shared-file unify step runs AFTER the one conversion (spec WS2 item
#      2: every new head has byte-identical AGENTS.md/TOOLS.md/USER.md)
#   u7 OC_CORE_COMPANY=off and =check change nothing
#   u8 two departments trees: the second tree's refusal reaches the record
#      even when the first tree printed "already" (spec WS2 item 6)
#   u10 a box with no Command Center at all converts, records consolidated and
#      does not trip the run's failure latch; an unreadable one still does
#
# Temporary paths come from TMPDIR, which the build rules pin to the lane tmp.
set -u
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
US="$REPO/update-skills.sh"
SCRIPTS="$REPO/23-ai-workforce-blueprint/scripts"
T="$(mktemp -d "${TMPDIR:-/tmp}/oc-ws2-roll.XXXXXX")" || { echo "FAIL no temp dir"; exit 1; }
cleanup() { [ -n "$T" ] && [ -d "$T" ] && rm -rf "$T"; }
trap cleanup EXIT
REAL_PATH="$PATH"
fail=0
ok() { echo "PASS $1"; }
bad() { echo "FAIL $1"; fail=1; }

extract_block() {  # $1 = BEGIN marker ; $2 = END marker; prints the block
  awk -v b="$1" -v e="$2" 'index($0, b) == 1 { f = 1 } f { print } f && index($0, e) == 1 { exit }' "$US"
}
extract_fn() {  # $1 = function name; prints its definition from update-skills.sh
  awk -v n="$1" 'index($0, n "() {") == 1 { f = 1 } f { print } f && /^\}$/ { exit }' "$US"
}

# ---- the fake gateway ------------------------------------------------------
# Models the MEASURED real build (OpenClaw 2026.12.5 on the operator Mac):
# `gateway call --help` prints Usage/Arguments and never a method list;
# agents.delete validates params before resolving a target, requires agentId,
# and rejects an "id" key as unexpected.
mkdir -p "$T/bin"
cat > "$T/bin/openclaw" <<'EOF'
#!/usr/bin/env bash
# The only stand-in in this test: OpenClaw's CLI, backed by OC_FAKE_BOX.
box="${OC_FAKE_BOX:?}"
if [ "${1:-}" = "cron" ] && [ "${2:-}" = "list" ] && { [ "${3:-}" = "--help" ] || [ "${3:-}" = "-h" ]; }; then
  echo "usage: openclaw cron list [--json] [--agent <id>] --all"
  exit 0
fi
if [ "${1:-}" = "gateway" ] && [ "${2:-}" = "call" ] && [ "${3:-}" = "--help" ]; then
  echo "Usage: openclaw gateway call [options] <method>"
  echo "Arguments:"
  echo "  method   Method name (health/status/system-presence/cron.*)"
  exit 0
fi
case "${1:-} ${2:-}" in
  "gateway call")
    method="${3:-}"
    # The real 2026.12.5 build lists only health/status/system-presence/cron.*
    # in `gateway call --help`; agents.delete is a registered method but is
    # NOT printed there (A1, measured on the operator Mac 2026-12-09).
    if [ "$method" = "--help" ]; then
      echo "method (health/status/system-presence/cron.*)"
      exit 0
    fi
    case "$method" in
      health) echo '{"ok": true}'; exit 0 ;;
      agents.delete)
        python3 -I -c '
import json, os, sys
box = os.environ["OC_FAKE_BOX"]
argv = sys.argv[1:]
raw = "{}"
if "--params" in argv:
    i = argv.index("--params")
    if i + 1 < len(argv):
        raw = argv[i + 1]
params = json.loads(raw or "{}")
if not isinstance(params, dict) or "agentId" not in params:
    extra = "; at root: unexpected property \"id\"" if "id" in params else ""
    print(json.dumps({"ok": False, "error": {
        "type": "gateway_request_error", "code": "INVALID_REQUEST",
        "message": "invalid agents.delete params: must have required property "
                   "\"agentId\"" + extra, "retryable": False}}))
    raise SystemExit(1)
path = os.path.join(box, "openclaw.json")
cfg = json.load(open(path))
entries = (cfg.get("agents") or {}).get("entries") or {}
if params.get("deleteFiles") is not False:
    print("refused: deleteFiles must be false on this box"); raise SystemExit(1)
if params["agentId"] in entries:
    del entries[params["agentId"]]
    cfg["bindings"] = [b for b in (cfg.get("bindings") or [])
                       if str(b.get("agentId") or "") != params["agentId"]]
    json.dump(cfg, open(path, "w"), indent=2)
    print("deleted"); raise SystemExit(0)
print("not found"); raise SystemExit(1)
' "${@:3}" ; exit $? ;;
      *) echo "{\"ok\": false, \"error\": {\"code\": \"INVALID_REQUEST\", \"message\": \"unknown method: $method\"}}"; exit 1 ;;
    esac ;;
  "agents delete")
    # The real 2026.12.5 build ships this subcommand; it is the proof signal
    # the converter reads (it prunes files, so the converter never calls it).
    if [ "${3:-}" = "--help" ]; then
      echo "usage: openclaw agents delete [options] <id>"
      exit 0
    fi
    echo "refused: the converter must not use this path (deleteFiles: true)" >&2
    exit 3 ;;
  "sessions list") echo '[]'; exit 0 ;;
  "config validate") echo 'ok'; exit 0 ;;
  "cron list") echo '{"jobs": [], "hasMore": false}'; exit 0 ;;
  "agents list") echo '{"agents": []}'; exit 0 ;;
esac
echo "unsupported: $*" >&2
exit 2
EOF
chmod +x "$T/bin/openclaw"

# ---- skills dir the function looks in (symlink to the real scripts) --------
mkdir -p "$T/skills/23-ai-workforce-blueprint"
ln -s "$SCRIPTS" "$T/skills/23-ai-workforce-blueprint/scripts"

# ---- the box ---------------------------------------------------------------
# The shipped specialty ids come from the repository's own table (the same
# list the planner uses), never a hand-copied one.
SHIPPED="$(python3 -I - "$SCRIPTS" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
import core_roster
table = core_roster.department_table()
heads = {str(d.get("agent") or "dept-%s" % i) for i, d in table["departments"].items()}
special = set(core_roster.KEPT_THREE) | {core_roster.DESK_AGENT, core_roster.GENERAL_ID}
ids = sorted(i for i in core_roster.shipped_agent_ids(table) if i not in heads and i not in special)
print(" ".join(ids[:14]))
PY
)"
[ -n "$SHIPPED" ] || { echo "FAIL could not read shipped ids from core_roster"; exit 1; }

make_box() {  # $1 dir ; $2 interviewComplete ("true"|"false")
  local box="$1" incomplete="${2:-true}"
  mkdir -p "$box/workspace" "$box/agents/main"
  python3 -I - "$box" "$incomplete" $SHIPPED <<'PY'
import json, os, sys
box, incomplete = sys.argv[1], sys.argv[2]
shipped = sys.argv[3:]
entries = {"main": {"name": "CEO"},
           "dept-rescue-rangers": {"name": "Rescue Rangers"},
           "buzz": {"name": "Buzz"},
           "dept-presentations": {"name": "dept-presentations"},
           "dept-podcast": {"name": "dept-podcast"},
           "dept-master-orchestrator": {"name": "dept-master-orchestrator"}}
for name in shipped:
    entries[name] = {"name": name}
cfg = {"agents": {"entries": entries, "ownership": "explicit"},
       "cron": {"sessionRetention": "7d"}}
json.dump(cfg, open(os.path.join(box, "openclaw.json"), "w"), indent=2)
state = {"status": "complete", "finalized": True,
         "completionVerification": {"verdict": "complete"},
         "interviewComplete": incomplete == "true",
         "commandCenterRoot": os.path.join(box, "command-center")}
json.dump(state, open(os.path.join(box, "workspace", ".workforce-build-state.json"), "w"), indent=2)
PY
  for name in AGENTS.md TOOLS.md USER.md; do
    printf 'shared %s\n' "$name" > "$box/agents/main/$name"
  done
  # Shaped folders for every shipped specialty (a real agent always has one;
  # a folderless fold can never archive, prove condition 3).
  for name in $SHIPPED; do
    mkdir -p "$box/agents/$name/agent" "$box/agents/$name/sessions"
    printf 'db-%s\n' "$name" > "$box/agents/$name/agent/openclaw-agent.sqlite"
    printf 'sess-%s\n' "$name" > "$box/agents/$name/sessions/sessions.jsonl"
    printf 'mem-%s\n' "$name" > "$box/agents/$name/MEMORY.md"
  done
  # The board a delivered box carries, at the HOME data spot the resolver
  # scans (~/.openclaw/data): without it prove conditions 5/9 are unproven
  # and no run may say consolidated. One board per test run (same box shape).
  local board="$(dirname "$box")/home/.openclaw/data/mission-control.db"
  mkdir -p "$(dirname "$board")"
  if [ ! -f "$board" ]; then
  python3 -I - "$board" <<'PY'
import sqlite3, sys
con = sqlite3.connect(sys.argv[1])
con.executescript("""
CREATE TABLE workspaces (id TEXT PRIMARY KEY, name TEXT, slug TEXT, company_id TEXT,
  head_agent_id TEXT, department_group TEXT, archived_at TEXT);
CREATE TABLE agents (id TEXT PRIMARY KEY, workspace_id TEXT DEFAULT 'default', name TEXT,
  role TEXT, is_master INTEGER DEFAULT 0, openclaw_agent_id TEXT, is_active INTEGER DEFAULT 1);
CREATE TABLE tasks (id TEXT PRIMARY KEY, workspace_id TEXT, title TEXT, status TEXT,
  assigned_agent_id TEXT, assignment_version INTEGER DEFAULT 0, archived_at TEXT, updated_at TEXT);
INSERT INTO workspaces VALUES ('default','Default','default','default','','',NULL);
""")
con.commit()
con.close()
PY
  fi
  mkdir -p "$box/command-center/src/lib/routing"
  printf "export const DEPARTMENT_HEAD_FALLBACK = 'core-v1';\n" \
    > "$box/command-center/src/lib/routing/executor-runtime.ts"
  # Delivered boxes carry scripts/oc-sqlite-store-cap.py; stub proves cover.
  mkdir -p "$box/scripts"
  printf 'import sys; sys.exit(0)\n' > "$box/scripts/oc-sqlite-store-cap.py"
}

make_ten_tree() {  # $1 = departments root, in the ten-department layout
  local root="$1" d
  for d in creative-media customer-success finance-legal leadership-planning \
           marketing-growth operations-delivery personal-assistance \
           quality-reliability sales-partnerships technology-automation general; do
    mkdir -p "$root/$d"
    : > "$root/$d/.department-container"
  done
}

run_step() {  # $1 = box dir ; $2 = shell line to run ; $3.. = KEY=VAL env
  local box="$1" call="$2"; shift 2
  { echo 'set -u'
    echo '_OC_RUN_RECORD_STARTED_AT=""; _OC_RUN_RECORD_ARMED=1'
    extract_block '#=== BEGIN ONB-RUNRECORD ===' '#=== END ONB-RUNRECORD ==='
    extract_fn oc_departments_status
    extract_fn oc_departments_progress_running
    extract_fn oc_migrate_departments_to_ten
    extract_fn _oc_cc_field
    extract_fn oc_convert_core_company
    printf '%s\n' "$call"
  } > "$T/step.sh"
  env -i HOME="$T/home" TMPDIR="$T/tmp" PATH="${STEP_PATH:-$T/bin:$REAL_PATH}" \
    SKILLS_DIR="$T/skills" LOG_FILE="$T/roll.log" \
    OC_CONFIG="$box" OPENCLAW_ROOT="$box" OC_FAKE_BOX="$box" \
    "$@" bash "$T/step.sh" 2>&1
}

count_agents() {  # $1 box
  python3 -I -c 'import json,sys; e=(json.load(open(sys.argv[1]))["agents"] or {}).get("entries") or {}; print(len(e))' \
    "$1/openclaw.json"
}
box_sha() { (cd "$1" && find . -path ./logs -prune -o -type f -print0 | sort -z | xargs -0 shasum -a 256 | shasum -a 256 | cut -d' ' -f1); }  # ./logs is the roll's own log dir, not box state
status_word() { grep -o 'STATUS=[a-z-]*' <<<"$1" | tail -1 | cut -d= -f2; }
record_status() {  # coreCompany.status from the record, or empty
  python3 -I - "$T/skills/.onboarding-last-run.json" <<'PY'
import json, sys
try:
    rec = json.load(open(sys.argv[1]))
except (OSError, ValueError):
    raise SystemExit(0)
print((rec.get("coreCompany") or {}).get("status") or "")
PY
}
warn_word() {  # $1 = step; first warning word for it in the record, or empty
  python3 -I - "$T/skills/.onboarding-last-run.json" "${1:-core-company}" <<'PY'
import json, sys
try:
    rec = json.load(open(sys.argv[1]))
except (OSError, ValueError):
    raise SystemExit(0)
for row in rec.get("warnings") or []:
    if isinstance(row, dict) and row.get("step") == sys.argv[2]:
        print(row.get("word") or "")
        break
PY
}
call_site() {  # the single call the roll makes, from main(), without comments
  python3 -I - "$US" <<'PY'
import io, sys
lines = io.open(sys.argv[1], encoding="utf-8").read().splitlines()
start = next((i for i, l in enumerate(lines) if l.startswith("main() {")), 0)
for line in lines[start:]:
    stripped = line.strip()
    if stripped.startswith("#") or "oc_convert_core_company" not in stripped or "()" in stripped:
        continue
    call = stripped.split("#", 1)[0]
    call = call.split("||", 1)[0].split("&&", 1)[0]
    print(call.strip())
    break
else:
    print("oc_convert_core_company")
PY
}
real_convert() {  # $1 box: run the REAL converter to shrink it; prints its output
  local box="$1" out rc
  out="$(env -i HOME="$T/home" TMPDIR="$T/tmp" PATH="$T/bin:$REAL_PATH" \
      OC_FAKE_BOX="$box" python3 -I "$SCRIPTS/core-company-convert.py" --root "$box" \
      --apply --phase convert 2>&1)"; rc=$?
  if [ "$rc" -eq 2 ] && grep -q 'invalid choice' <<<"$out"; then
    env -i HOME="$T/home" TMPDIR="$T/tmp" PATH="$T/bin:$REAL_PATH" OC_FAKE_BOX="$box" \
      python3 -I "$SCRIPTS/core-company-convert.py" --root "$box" --apply --phase add >/dev/null 2>&1
    out="$(env -i HOME="$T/home" TMPDIR="$T/tmp" PATH="$T/bin:$REAL_PATH" OC_FAKE_BOX="$box" \
      python3 -I "$SCRIPTS/core-company-convert.py" --root "$box" --apply --phase retire 2>&1)"
  fi
  printf '%s\n' "$out"
}
converter_speaks_status() { grep -q 'STATUS=' <<<"$1"; }

mkdir -p "$T/home" "$T/tmp"
CALL="$(call_site)"
[ -n "$CALL" ] || { echo "FAIL no call site found in main()"; exit 1; }

# ===========================================================================
# u1: an unconverted box ends STATUS=consolidated with fewer agents
# ===========================================================================
B="$T/box"; make_box "$B" true; make_ten_tree "$B/workspace/departments"
START="$(count_agents "$B")"
PLAN_BEFORE="$(env -i HOME="$T/home" TMPDIR="$T/tmp" PATH="$T/bin:$REAL_PATH" OC_FAKE_BOX="$B" \
  python3 -I "$SCRIPTS/core-company-convert.py" --root "$B" 2>&1)"
CONV_OUT="$(real_convert "$B")"
MID="$(count_agents "$B")"
[ "$MID" -lt "$START" ] \
  && ok "u1 the real converter retires agents on conversion ($START -> $MID)" \
  || bad "u1 the real converter retired nothing ($START -> $MID); tail: $(tail -3 <<<"$CONV_OUT" | tr '\n' ' ')"
if converter_speaks_status "$CONV_OUT$(printf '\n')$(printf '%s' "$PLAN_BEFORE")"; then
  # WS1's contract is in the tree: the roll must see consolidated here.
  rm -f "$T/skills/.onboarding-last-run.json"
  OUT="$(run_step "$B" "$CALL; oc_run_record_write running \"\"; oc_run_record_write finished 0" OC_CORE_COMPANY=full)"
  WORD="$(status_word "$OUT")"; REC_WORD="$(record_status)"
  [ "$WORD" = "consolidated" ] || [ "$REC_WORD" = "consolidated" ] \
    && ok "u1 a converted box ends STATUS=consolidated (printed='${WORD:-none}' record='${REC_WORD:-none}')" \
    || bad "u1 converted box is not consolidated (printed='${WORD:-none}' record='${REC_WORD:-none}')"
else
  # WS1 not merged yet: no converter can speak the word. The updater must say
  # so honestly (a missing word is failed in 3.0), never claim consolidated.
  rm -f "$T/skills/.onboarding-last-run.json"
  OUT="$(run_step "$B" "$CALL; oc_run_record_write running \"\"; oc_run_record_write finished 0" OC_CORE_COMPANY=full)"
  REC_WORD="$(record_status)"
  [ "$REC_WORD" = "failed" ] \
    && ok "u1 (WS1 not merged: converter has no STATUS contract) the roll records failed, never a false consolidated" \
    || bad "u1 converter speaks no STATUS and the roll recorded '${REC_WORD:-nothing}' instead of failed"
fi

# ===========================================================================
# u2: the tool is never called with an argument it rejects (set -e on it)
# ===========================================================================
B="$T/box2"; make_box "$B" true; make_ten_tree "$B/workspace/departments"
SET_E_OUT="$(run_step "$B" "set -e; $CALL" OC_CORE_COMPANY=full)"
if grep -Eq 'unrecognized arguments|invalid choice' <<<"$SET_E_OUT"; then
  bad "u2 the tool was called with an argument it rejects: $(grep -E 'unrecognized arguments|invalid choice' <<<"$SET_E_OUT" | head -1)"
else
  ok "u2 the tool never rejected an argument"
fi

# ---- u7 = off: nothing invoked, nothing changed, even behind python3 -----
B="$T/box3"; make_box "$B" true; make_ten_tree "$B/workspace/departments"
mkdir -p "$T/shims"
printf '#!/usr/bin/env bash\nprintf "%%s\\n" "$*" >> "${OC_PYLOG:-/dev/null}"\nexec %s "$@"\n' \
  "$(command -v python3)" > "$T/shims/python3"
chmod +x "$T/shims/python3"
sha_before="$(box_sha "$B")"
: > "$T/py.log"
OUT="$(STEP_PATH="$T/shims:$T/bin:$REAL_PATH" run_step "$B" "$CALL" \
       OC_CORE_COMPANY=off OC_PYLOG="$T/py.log")"
[ "$(box_sha "$B")" = "$sha_before" ] && [ ! -s "$T/py.log" ] \
  && ok "u7 OC_CORE_COMPANY=off invokes nothing and changes nothing" \
  || bad "u7 off mode invoked the tool or changed the box"

# ---- u7 = check: read-only, box byte-identical, never applies, and the plan
# call is one the tool accepts (main passes --check, which the tool rejects:
# defect 1, twice per roll).
B="$T/box4"; make_box "$B" true; make_ten_tree "$B/workspace/departments"
sha_before="$(box_sha "$B")"
: > "$T/py.log"
OUT="$(STEP_PATH="$T/shims:$T/bin:$REAL_PATH" run_step "$B" "$CALL" \
       OC_CORE_COMPANY=check OC_PYLOG="$T/py.log")"
[ "$(box_sha "$B")" = "$sha_before" ] \
  && ok "u7 check mode changes nothing" || bad "u7 check mode changed the box"
grep -q -- '--apply' "$T/py.log" && bad "u7 check mode applied" || ok "u7 check mode never applies"
grep -Eq -- '--check|--role|--fix' "$T/py.log" \
  && bad "u7 check mode passed a flag the tool rejects: $(grep -E -- '--check|--role|--fix' "$T/py.log" | head -1)" \
  || ok "u7 check mode calls the plan with no flag the tool rejects"

# ===========================================================================
# u3: a refused conversion leaves a core-company entry in the record warnings.
# The refusal is real and needs nothing from WS1: openclaw.json is a directory,
# so the tool refuses ("no openclaw.json") and no mode can write anything.
# ===========================================================================
B="$T/box5"; make_box "$B" true; make_ten_tree "$B/workspace/departments"
rm -f "$B/openclaw.json"; mkdir "$B/openclaw.json"
sha_before="$(box_sha "$B")"
rm -f "$T/skills/.onboarding-last-run.json"
OUT="$(run_step "$B" "$CALL; oc_run_record_write running \"\"; oc_run_record_write finished 0" OC_CORE_COMPANY=full)"
[ "$(box_sha "$B")" = "$sha_before" ] \
  && ok "u3 a refused conversion changes nothing" || bad "u3 a refused conversion changed the box"
case "$(warn_word core-company)" in
  refused|failed) ok "u3 the record carries a core-company warning word=$(warn_word core-company)" ;;
  *) bad "u3 the record has no core-company warning (word='$(warn_word core-company)'; tail: $(tail -2 <<<"$OUT" | tr '\n' ' '))" ;;
esac

# ===========================================================================
# u4: departments outcome reaches the record for both post-B8 shapes.
# The roll now wires --merge-differing (H9 zero-loss merge), so the defect-17
# half-moved shape below (old-only file, empty destination folder) is a
# mergeable pair: the REAL tool merges it, then reports reindex-pending
# (apply rc=4; no reindex command in this fixture), never refused. A genuine
# unclassifiable clash (file vs dir at the same relative path) still refuses
# the whole run before anything moves (apply rc=2 -> refused).
# ===========================================================================
DEP="$(python3 -I - "$SCRIPTS" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
import department_layout
print(department_layout.department_of("graphics"))
PY
)"
B="$T/box6"; make_box "$B" true
D="$B/workspace/departments"; mkdir -p "$D"
mkdir -p "$D/graphics" "$D/$DEP/graphics"
: > "$D/$DEP/.department-container"
printf 'old\n' > "$D/graphics/notes.md"
rm -f "$T/skills/.onboarding-last-run.json"
OUT="$(run_step "$B" 'oc_migrate_departments_to_ten; oc_run_record_write running ""; oc_run_record_write finished 0')"
grep -Eq '\[departments\] reindex-pending' <<<"$OUT" \
  && ok "u4 the real departments step merges the mergeable tree (reindex-pending)" \
  || bad "u4 mergeable tree did not reach reindex-pending (tail: $(tail -3 <<<"$OUT" | tr '\n' ' '))"
case "$(warn_word departments)" in
  reindex-pending)
    ok "u4 the record carries a departments reindex-pending warning" ;;
  *) bad "u4 the record has no departments reindex-pending warning (word='$(warn_word departments)')" ;;
esac
[ "$(cat "$D/$DEP/graphics/notes.md" 2>/dev/null)" = "old" ] \
  && ok "u4 the merged old-only file landed in the destination folder" \
  || bad "u4 the merged old-only file did not land in the destination folder"

B="$T/box6b"; make_box "$B" true
D="$B/workspace/departments"; mkdir -p "$D"
mkdir -p "$D/graphics" "$D/$DEP/graphics/notes.md"
: > "$D/$DEP/.department-container"
printf 'old\n' > "$D/graphics/notes.md"
printf 'x\n' > "$D/$DEP/graphics/notes.md/inside.md"
rm -f "$T/skills/.onboarding-last-run.json"
OUT="$(run_step "$B" 'oc_migrate_departments_to_ten; oc_run_record_write running ""; oc_run_record_write finished 0')"
grep -Eq '\[departments\] (refused|failed)' <<<"$OUT" \
  && ok "u4 the real departments step refuses the unclassifiable tree" \
  || bad "u4 unclassifiable tree did not refuse (tail: $(tail -3 <<<"$OUT" | tr '\n' ' '))"
case "$(warn_word departments)" in
  refused|failed)
    ok "u4 the record carries a departments refused warning word=$(warn_word departments)" ;;
  *) bad "u4 the record has no departments refused warning (word='$(warn_word departments)')" ;;
esac
[ "$(cat "$D/graphics/notes.md" 2>/dev/null)" = "old" ] && [ -f "$D/$DEP/graphics/notes.md/inside.md" ] \
  && ok "u4 the refused tree moved nothing" \
  || bad "u4 the refused tree moved something"

# ===========================================================================
# u5: a converted box with one extra shipped agent fails the count check
# (text-level: both count-check sites must fail on MORE than expected when the
# box is core-v1 and name the extras; main only fails on too few)
# ===========================================================================
python3 -I - "$US" <<'PY'
import io, sys
s = io.open(sys.argv[1], encoding="utf-8").read()
lines = s.splitlines()
hits = [i for i, line in enumerate(lines) if "expected_agent_count" in line]
# group nearby occurrences into count-check regions (a region is one site)
regions = []
for i in hits:
    if regions and i - regions[-1][-1] <= 40:
        regions[-1].append(i)
    else:
        regions.append([i])
bad = []
for region in regions:
    lo, hi = region[0] - 40, region[-1] + 60
    window = "\n".join(lines[max(0, lo):hi])
    lower = window.lower()
    has_more = "-gt" in window or "more than" in lower or " > " in window
    has_marker = "core-v1" in window or "rosterModel" in window
    has_extra = any(w in lower for w in ("extra", "additional", "over the", "above the"))
    if not (has_more and has_marker and has_extra):
        bad.append((region[0] + 1, has_more, has_marker, has_extra))
if len(regions) != 2:
    print("FAIL u5 expected 2 count-check sites, found %d (lines %s)"
          % (len(regions), [r[0] + 1 for r in regions]))
    sys.exit(1)
if bad:
    for ln, more, marker, extra in bad:
        print("FAIL u5 count-check site near line %d: more-than=%s core-v1=%s names-extras=%s"
              % (ln, more, marker, extra))
    sys.exit(1)
print("PASS u5 both count checks fail on more than expected and name the extras")
PY
[ $? -eq 0 ] || fail=1

# ===========================================================================
# u6: exactly one conversion call in main(), and the 200-limit step above it
# ===========================================================================
python3 -I - "$US" <<'PY'
import io, sys
lines = io.open(sys.argv[1], encoding="utf-8").read().splitlines()
start = next((i for i, l in enumerate(lines) if l.startswith("main() {")), 0)
calls, limit = [], None
for offset in range(start, len(lines)):
    stripped = lines[offset].strip()
    if stripped.startswith("#") or "()" in stripped:
        continue
    code = stripped.split("#", 1)[0]
    if "oc_convert_core_company" in code:
        calls.append((offset + 1, code.strip()))
    if limit is None and "oc-sqlite-store-cap" in code:
        limit = offset + 1
problems = []
if len(calls) != 1:
    problems.append("expected exactly 1 conversion call in main(), found %d: %s"
                    % (len(calls), [c for _, c in calls]))
if any(c.split()[:2] == ["oc_convert_core_company", "add"] for _, c in calls):
    problems.append("the early add call site is still present")
if limit is None:
    problems.append("no oc-sqlite-store-cap (200-limit) step found in main()")
elif calls and limit > calls[0][0]:
    problems.append("the 200-limit step (line %d) is below the conversion call (line %d)"
                    % (limit, calls[0][0]))
if problems:
    for p in problems:
        print("FAIL u6 " + p)
    sys.exit(1)
print("PASS u6 one conversion call (line %d) with the 200-limit step above it (line %d)"
      % (calls[0][0], limit))
PY
[ $? -eq 0 ] || fail=1

# ===========================================================================
# u6b: item 2's full chain. The single conversion call must sit AFTER the
# Command Center refresh (its retire proofs read that build) and BEFORE the
# shared-file unify step, so every head it registers gets byte-identical
# AGENTS.md, TOOLS.md and USER.md from link_shared_core_files in the SAME roll.
# On main this fails two ways: the conversion is called twice (8711 add, 13855
# retire) and the early add runs before the Command Center refresh, so heads
# registered there are outside this ordering contract.
# ===========================================================================
python3 -I - "$US" <<'PY'
import io, sys
lines = io.open(sys.argv[1], encoding="utf-8").read().splitlines()
start = next((i for i, l in enumerate(lines) if l.startswith("main() {")), 0)
conv, unify, cc_end, again, closed = [], None, None, [], None
for offset in range(start, len(lines)):
    stripped = lines[offset].strip()
    # The Command Center refresh end is a comment marker; read it before the
    # comment skip below.
    if cc_end is None and "TRAP3-CC-BOOTSTRAP-BRANCH-END" in stripped:
        cc_end = offset + 1
    if stripped.startswith("#") or "()" in stripped:
        continue
    code = stripped.split("#", 1)[0]
    if "oc_convert_core_company" in code:
        conv.append(offset + 1)
    if unify is None and code.strip().startswith("if link_shared_core_files"):
        unify = offset + 1
    if unify and closed is None and lines[offset] == "  else":
        closed = offset + 1
    if "_oc_convert_again_after_unify" in code:
        again.append(offset + 1)
problems = []
if not (unify and closed and len(again) == 1 and unify < again[0] < closed):
    problems.append("U35: the second pass must be called once, only where the unify step succeeded "
                    "(lines %s to %s), found at %s" % (unify, closed, again))
if len(conv) != 1:
    problems.append("exactly one conversion call is required for this ordering, found %d at %s"
                    % (len(conv), conv))
if unify is None:
    problems.append("no `if link_shared_core_files` step in main()")
if cc_end is None:
    problems.append("no Command Center refresh end marker in main()")
if len(conv) == 1 and unify and cc_end:
    if conv[0] < cc_end:
        problems.append("the conversion (line %d) runs BEFORE the Command Center refresh "
                        "ends (line %d)" % (conv[0], cc_end))
    if conv[0] > unify:
        problems.append("the conversion (line %d) runs AFTER the shared-file unify "
                        "(line %d): a new head would get no shared copies this roll"
                        % (conv[0], unify))
if problems:
    for p in problems:
        print("FAIL u6b " + p)
    sys.exit(1)
print("PASS u6b one conversion (line %d) after the Command Center refresh (line %d), "
      "before the shared-file unify (line %d); second pass inside its success branch (line %d)"
      % (conv[0], cc_end, unify, again[0]))
PY
[ $? -eq 0 ] || fail=1

# ===========================================================================
# u8: TWO departments trees. The first is already in the ten layout ("already",
# the "good" word) and the second is refused. On main the refusal of the second
# tree printed but never reached the run record; the record now carries the
# `departments` warning from the second tree, so a refusal cannot hide behind a
# first tree's "already" (spec WS2 item 6: every tree's word reaches the record).
# ===========================================================================
B="$T/box8"; make_box "$B" true
D1="$B/workspace/departments"; make_ten_tree "$D1"
D2="$B/workspace/second-company/departments"; mkdir -p "$D2"
DEP2="$(python3 -I - "$SCRIPTS" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
import department_layout
print(department_layout.department_of("graphics"))
PY
)"
mkdir -p "$D2/graphics" "$D2/$DEP2/graphics"
: > "$D2/$DEP2/.department-container"
printf 'old\n' > "$D2/graphics/notes.md"
# Prove the resolver sees BOTH trees first; otherwise this case proves nothing.
RESOLVED="$(env -i HOME="$T/home" TMPDIR="$T/tmp" PATH="$T/bin:$REAL_PATH" \
    OC_CONFIG="$B" ZERO_HUMAN_COMPANY_DIR="$B/workspace/second-company" \
    python3 -I "$SCRIPTS/migrate-departments-to-ten.py" --resolve 2>/dev/null)"
TREE_COUNT="$(printf '%s\n' "$RESOLVED" | grep -c . || true)"
rm -f "$T/skills/.onboarding-last-run.json"
OUT="$(run_step "$B" 'oc_migrate_departments_to_ten; oc_run_record_write running ""; oc_run_record_write finished 0' \
        ZERO_HUMAN_COMPANY_DIR="$B/workspace/second-company")"
if [ "${TREE_COUNT:-0}" -lt 2 ]; then
  bad "u8 the resolver saw ${TREE_COUNT:-0} tree(s), so item 6 (every tree's word reaches the record) cannot be proven here"
else
  # The proof is the SECOND tree's word specifically: a warning that names the
  # second tree's path. A first tree's own warning must not stand in for it.
  SEC_WARN="$(python3 -I - "$T/skills/.onboarding-last-run.json" <<'PY'
import json, sys
try:
    rec = json.load(open(sys.argv[1]))
except (OSError, ValueError):
    raise SystemExit(0)
for row in rec.get("warnings") or []:
    if isinstance(row, dict) and row.get("step") == "departments" \
       and "second-company" in (row.get("detail") or ""):
        print("%s|%s" % (row.get("word"), row.get("detail")))
        break
PY
)"
  case "${SEC_WARN%%|*}" in
    refused|failed|reindex-pending|workspace-rebind-pending)
      ok "u8 with $TREE_COUNT trees, the second tree's refusal reaches the record (word=${SEC_WARN%%|*})" ;;
    *)
      bad "u8 with $TREE_COUNT trees the record has no departments warning naming the second tree (got='${SEC_WARN:-none}'; first-word='$(warn_word departments)')" ;;
  esac
fi

# ===========================================================================
# u10 (U26): a box that TRULY has no Command Center. The updater's own call runs
# the real converter, the record says consolidated and the latch below the call
# site does not fail the run. The control is the same box with an unreadable
# board file: recorded failed, latched. (Before u9, which swaps the converter.)
# ===========================================================================
mkdir -p "$T/nocc"; B="$T/nocc/box"; make_box "$B" true; make_ten_tree "$B/workspace/departments"
rm -rf "$T/nocc/home" "$B/command-center"; mkdir -p "$T/nocc/home"
python3 -I - "$B/workspace/.workforce-build-state.json" <<'PY'
import json, sys
state = json.load(open(sys.argv[1])); state.pop("commandCenterRoot"); json.dump(state, open(sys.argv[1], "w"))
PY
# Another program's repository sits where a Command Center could be: the updater's currency probe
# records state=absent with that folder in dir=.
OTHER="$T/nocc/home/projects/command-center"; mkdir -p "$OTHER/.git" "$B/skills"
echo '{"name": "some-other-program"}' > "$OTHER/package.json"
printf 'state=absent\ndir=%s\nhead=\nbranch=\nchecked_utc=x\n' "$OTHER" > "$B/skills/.command-center-state"
LATCH="$(awk '/^  case "\$\{_OC_CC_STATUS:-\}" in$/{f=1} f{print} f && /^  esac$/{exit}' "$US")"
nocc_run() {
  rm -f "$T/skills/.onboarding-last-run.json"
  OUT="$(run_step "$B" "$CALL; oc_run_record_write running \"\"; _CC_CONVERT_FATAL=no
$LATCH
echo LATCH=\$_CC_CONVERT_FATAL; oc_run_record_write finished 0" OC_CORE_COMPANY=full HOME="$T/nocc/home")"
}
nocc_run
{ [ "$(record_status)" = consolidated ] && grep -q '^LATCH=no$' <<<"$OUT" && grep -q 'reason=no Command Center on this box' <<<"$OUT"; } \
  && ok "u10 a box with no Command Center is recorded consolidated and does not fail the run" \
  || bad "u10 no Command Center (record='$(record_status)' $(grep LATCH= <<<"$OUT"); tail: $(tail -3 <<<"$OUT" | tr '\n' ' '))"
nocc_run
{ [ "$(record_status)" = consolidated ] && grep -q '^LATCH=no$' <<<"$OUT"; } \
  && ok "u10 the next roll says the same" || bad "u10 second roll (record='$(record_status)'; $(tail -3 <<<"$OUT" | tr '\n' ' '))"
mkdir -p "$T/nocc/home/.openclaw/data"; echo "not a database" > "$T/nocc/home/.openclaw/data/mission-control.db"
nocc_run
{ [ "$(record_status)" = failed ] && grep -q '^LATCH=yes$' <<<"$OUT"; } \
  && ok "u10 a Command Center database that cannot be read still fails the run" \
  || bad "u10 unreadable board (record='$(record_status)' $(grep LATCH= <<<"$OUT"); tail: $(tail -3 <<<"$OUT" | tr '\n' ' '))"

# ===========================================================================
# u9: a client-chosen job name that contains `STATUS=consolidated` must never
# become the status. reason= is free text; the converter builds
# `retire-pending reason=scheduled job not moved: <name>` from the job's own
# name, so a job called `STATUS=consolidated` is a real, client-controlled
# input. On a reader that scans the whole line this records CONSOLIDATED for a
# box the converter called retire-pending -- a false green. The reader must
# anchor on the frozen `core-convert: STATUS=` prefix.
# ===========================================================================
B="$T/box9"; make_box "$B" true; make_ten_tree "$B/workspace/departments"
# This case needs a converter of ITS OWN. The tests above point
# $T/skills/23-ai-workforce-blueprint/scripts at the real checkout with a
# symlink; writing a stub through that link would overwrite the checkout's own
# core-company-convert.py. Remove the LINK (never the target) and use a real
# directory from here on.
rm -f "$T/skills/23-ai-workforce-blueprint/scripts"
mkdir -p "$T/skills/23-ai-workforce-blueprint/scripts"
cat > "$T/skills/23-ai-workforce-blueprint/scripts/core-company-convert.py" <<'EOF'
#!/usr/bin/env python3
import sys
print("core-convert: retire-pending: scheduled job not moved: STATUS=consolidated")
print("core-convert: STATUS=retire-pending live=18 expected=17 added=11 retired=0 kept=4 reason=scheduled job not moved: STATUS=consolidated")
raise SystemExit(3)
EOF
chmod +x "$T/skills/23-ai-workforce-blueprint/scripts/core-company-convert.py"
rm -f "$T/skills/.onboarding-last-run.json"
OUT="$(run_step "$B" "$CALL; oc_run_record_write running \"\"; oc_run_record_write finished 0" OC_CORE_COMPANY=full)"
REC_WORD="$(record_status)"
WARN_WORD="$(warn_word core-company)"
counts="$(python3 -I - "$T/skills/.onboarding-last-run.json" <<'PY'
import json, sys
try:
    cc = (json.load(open(sys.argv[1])).get("coreCompany") or {})
except (OSError, ValueError):
    cc = {}
print("%s|%s|%s" % (cc.get("status"), cc.get("live"), cc.get("expected")))
PY
)"
case "$REC_WORD" in
  consolidated)
    bad "u9 a job named STATUS=consolidated became the status (record='$REC_WORD' warning='$WARN_WORD') -- false green" ;;
  retire-pending)
    [ "$WARN_WORD" = "retire-pending" ] && [ "$counts" = "retire-pending|18|17" ] \
      && ok "u9 a STATUS= inside reason= never becomes the status (record/warning retire-pending, live=18 expected=17)" \
      || bad "u9 status is right but warning/counts are wrong (warning='$WARN_WORD' coreCompany='$counts')" ;;
  *)
    bad "u9 unexpected record status '$REC_WORD' (warning='$WARN_WORD' coreCompany='$counts')" ;;
esac
# u9 replaced the symlink with its own directory; nothing after it reads the
# checkout's scripts, so there is nothing to restore. The checkout is untouched
# either way: u9 never writes through a link.

exit $fail
