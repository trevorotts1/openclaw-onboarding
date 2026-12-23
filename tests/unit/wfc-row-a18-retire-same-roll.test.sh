#!/usr/bin/env bash
# ROW A18 (order P2#64): "Retire on the same roll (default "full")".
#
# The audit: the default is full, but the step never gets past its check.
# Measured cause (two links in one chain, both on main at 106dfcebb):
#
#   1. _proof_agents_delete read `openclaw gateway call --help` for the word
#      "agents.delete". The REAL build (OpenClaw 2026.12.5 on the operator Mac)
#      prints Usage/Arguments/Options there and never a method list, so the
#      proof said "unsupported" on a build that HAS the method. Every fold
#      waited: STATUS=retire-pending reason=unsupported, forever.
#   2. gateway_delete sent {"id": ...}. The REAL gateway requires "agentId"
#      ("must have required property 'agentId'; at root: unexpected property
#      'id'"), so even past the check every fold failed at the delete call.
#
# This test drives the REAL converter end to end against a fake gateway that
# models the measured build. It must FAIL on main and PASS on this branch:
#   a1 the proof reads a positive answer from a build whose --help lists no
#      methods (the measured real shape), and "unknown method" is negative
#   a2 one `--apply --phase convert` retires the box: live count equals the
#      planner's expected list and the status word is `consolidated`
#   a3 the delete call carries agentId (never id) -- the shape the real
#      gateway accepts, measured
#   a4 a second convert prints consolidated and changes nothing (the roll's
#      `consolidated` path, the default mode `full`)
set -u
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
SCRIPTS="$REPO/23-ai-workforce-blueprint/scripts"
T="$(mktemp -d "${TMPDIR:-/tmp}/row-a18.XXXXXX")" || { echo "FAIL no temp dir"; exit 1; }
cleanup() { [ -n "$T" ] && [ -d "$T" ] && rm -rf "$T"; }
trap cleanup EXIT
fail=0
ok() { echo "PASS $1"; }
bad() { echo "FAIL $1"; fail=1; }

# ── the probe, driven directly (a1) ─────────────────────────────────────────
mkdir -p "$T/bin-real" "$T/bin-old" "$T/home"
make_stub() {  # $1 dir ; $2 = "real" | "unknown"
  cat > "$1/openclaw" <<EOF
#!/usr/bin/env bash
if [ "\${1:-}" = "gateway" ] && [ "\${2:-}" = "call" ] && [ "\${3:-}" = "health" ]; then
  echo '{"ok": true}'
  exit 0
fi
if [ "\${1:-}" = "gateway" ] && [ "\${2:-}" = "call" ] && [ "\${3:-}" = "--help" ]; then
  # the MEASURED real help: no method list, the word agents.delete absent
  echo "Usage: openclaw gateway call [options] <method>"
  echo "Arguments:"
  echo "  method   Method name (health/status/system-presence/cron.*)"
  exit 0
fi
if [ "\${1:-}" = "gateway" ] && [ "\${2:-}" = "call" ] && [ "\${3:-}" = "agents.delete" ]; then
  if [ "$2" = "unknown" ]; then
    echo '{"ok": false, "error": {"code": "INVALID_REQUEST", "message": "unknown method: agents.delete"}}'
    exit 1
  fi
  echo '{"ok": false, "error": {"code": "INVALID_REQUEST", "message": "invalid agents.delete params: must have required property '"'"'agentId'"'"'"}}'
  exit 1
fi
exit 2
EOF
  chmod +x "$1/openclaw"
}
make_stub "$T/bin-real" real
make_stub "$T/bin-old" unknown

probe() {  # $1 = bin dir ; prints "True"/"False" and the detail
  PATH="$1:/usr/bin:/bin" HOME="$T/home" python3 -I - "$SCRIPTS" <<'PY'
import importlib.util, sys
spec = importlib.util.spec_from_file_location(
    "cc", sys.argv[1] + "/core-company-convert.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
ok, why = m._proof_agents_delete(None, None)
print("%s|%s" % (ok, why))
PY
}
REAL_OUT="$(probe "$T/bin-real" 2>&1 | tail -1)"
OLD_OUT="$(probe "$T/bin-old" 2>&1 | tail -1)"
case "$REAL_OUT" in
  True*) ok "a1 a build whose --help lists no methods still proves agents.delete ($REAL_OUT)" ;;
  *) bad "a1 the proof cannot see agents.delete on the measured real shape ($REAL_OUT)" ;;
esac
case "$OLD_OUT" in
  False*) ok "a1 a build that answers 'unknown method' is negative ($OLD_OUT)" ;;
  *) bad "a1 'unknown method' must be negative, got ($OLD_OUT)" ;;
esac

# ── end to end (a2, a3, a4) ────────────────────────────────────────────────
BOX="$T/box/.openclaw"
mkdir -p "$T/bin" "$BOX/workspace" "$BOX/agents/main" "$T/cc/src/lib/routing"
# the fake gateway the converter talks to, backed by the box's own files and
# modelling the MEASURED build: --help lists no methods; agents.delete needs
# agentId; every call is appended to a transcript so a3 can read the shape.
cat > "$T/bin/openclaw" <<'EOF'
#!/usr/bin/env python3
import json, os, sys
box = os.environ["BOX"]
log = os.environ["CALL_LOG"]
cfg_path = os.path.join(box, "openclaw.json")
args = sys.argv[1:]
with open(log, "a") as h:
    h.write(json.dumps(args) + "\n")
if args[:2] == ["gateway", "call"] and len(args) >= 3 and args[2] == "--help":
    print("Usage: openclaw gateway call [options] <method>")
    print("Arguments:")
    print("  method   Method name (health/status/system-presence/cron.*)")
    raise SystemExit(0)
if args[:2] == ["gateway", "call"] and len(args) >= 3:
    method = args[2]
    if method == "health":
        print('{"ok": true}')
        raise SystemExit(0)
    if method == "agents.delete":
        raw = "{}"
        if "--params" in args:
            raw = args[args.index("--params") + 1]
        params = json.loads(raw or "{}")
        if "agentId" not in params:
            extra = "; at root: unexpected property \"id\"" if "id" in params else ""
            print(json.dumps({"ok": False, "error": {
                "code": "INVALID_REQUEST",
                "message": ("invalid agents.delete params: must have required property "
                            "'agentId'" + extra)}}))
            raise SystemExit(1)
        cfg = json.load(open(cfg_path))
        entries = (cfg.get("agents") or {}).get("entries") or {}
        if params["agentId"] in entries:
            del entries[params["agentId"]]
            json.dump(cfg, open(cfg_path, "w"), indent=2)
            print("deleted")
            raise SystemExit(0)
        print("not found")
        raise SystemExit(1)
    print(json.dumps({"ok": False, "error": {
        "code": "INVALID_REQUEST", "message": "unknown method: " + str(method)}}))
    raise SystemExit(1)
if args[:2] == ["sessions", "list"]:
    print("[]")
    raise SystemExit(0)
if args[:2] == ["cron", "list"] and "--help" in args:
    print("usage: openclaw cron list --json --all")
    raise SystemExit(0)
if args[:2] == ["cron", "list"]:
    print('{"jobs": [], "hasMore": false}')
    raise SystemExit(0)
if args[:2] == ["agents", "list"]:
    cfg = json.load(open(cfg_path))
    rows = [dict(v, id=k) for k, v in ((cfg.get("agents") or {}).get("entries") or {}).items()]
    print(json.dumps({"agents": rows}))
    raise SystemExit(0)
if args[:2] == ["gateway", "call"] and len(args) >= 3 and args[2] == "--help":
    raise SystemExit(0)
print("unsupported: " + " ".join(args))
raise SystemExit(2)
EOF
chmod +x "$T/bin/openclaw"

# the box, built from the repo's own shipped table (never a hand copy)
BOX="$BOX" SCRIPTS="$SCRIPTS" T="$T" python3 -I - <<'PY'
import json, os, sys
sys.path.insert(0, os.environ["SCRIPTS"])
import core_roster
box = os.environ["BOX"]
T = os.environ["T"]
table = core_roster.department_table()
heads = {str(d.get("agent") or "dept-%s" % i) for i, d in table["departments"].items()}
special = set(core_roster.KEPT_THREE) | {core_roster.DESK_AGENT, core_roster.GENERAL_ID}
shipped = sorted(i for i in core_roster.shipped_agent_ids(table)
                 if i not in heads and i not in special)[:12]
entries = {"main": {"name": "CEO"}, "buzz": {"name": "Buzz"},
           "dept-rescue-rangers": {"name": "Rescue Rangers"},
           "dept-presentations": {"name": "dept-presentations"},
           "dept-podcast": {"name": "dept-podcast"},
           "dept-master-orchestrator": {"name": "dept-master-orchestrator"}}
for name in shipped:
    entries[name] = {"name": name}
json.dump({"agents": {"entries": entries, "ownership": "explicit"},
           "channels": {"telegram": {"enabled": True}},
           "bindings": [{"agentId": "main", "match": {"channel": "telegram"}}],
           "cron": {"jobs": []}},
          open(os.path.join(box, "openclaw.json"), "w"), indent=2)
state = {"interviewComplete": True, "status": "complete", "finalized": True,
         "completionVerification": {"verdict": "complete"},
         "companyRoot": os.path.join(T, "zhc", "acme"),
         "commandCenterRoot": os.path.join(T, "cc")}
json.dump(state, open(os.path.join(box, "workspace", ".workforce-build-state.json"), "w"),
          indent=2)
for name in ("AGENTS.md", "TOOLS.md", "USER.md"):
    open(os.path.join(box, "agents", "main", name), "w").write("shared %s\n" % name)
open(os.path.join(T, "cc", "src", "lib", "routing", "executor-runtime.ts"), "w").write(
    "export const DEPARTMENT_HEAD_FALLBACK = 'core-v1';\n")
os.makedirs(os.path.join(box, "skills"), exist_ok=True)
open(os.path.join(box, "skills", ".command-center-state"), "w").write(
    "state=current\ndir=%s\nhead=%s\n" % (os.path.join(T, "cc"), "0" * 40))
for dept in ("creative-media", "customer-success", "finance-legal", "leadership-planning",
             "marketing-growth", "operations-delivery", "personal-assistance",
             "quality-reliability", "sales-partnerships", "technology-automation",
             "general"):
    folder = os.path.join(box, "workspace", "departments", dept)
    os.makedirs(folder, exist_ok=True)
    open(os.path.join(folder, ".department-container"), "w").write("")
for dept, specs in (("creative-media", ("graphics", "video", "audio")),
                    ("marketing-growth", ("marketing", "social-media")),
                    ("technology-automation", ("web-development", "crm"))):
    for specialty in specs:
        folder = os.path.join(box, "workspace", "departments", dept, specialty)
        os.makedirs(os.path.join(folder, "memory"), exist_ok=True)
        open(os.path.join(folder, "MEMORY.md"), "w").write("# %s\n" % specialty)
        open(os.path.join(folder, "memory", "note.md"), "w").write("%s\n" % specialty)
os.makedirs(os.path.join(box, "workspace", "departments", "operations-delivery",
                         "general-task"), exist_ok=True)
# A real converted box carries shaped folders for every specialty agent
# and a Command Center board its conversion reconciles; without them
# prove fails conditions 3/5/9 and no run may say consolidated.
for _aid in entries:
    if _aid.startswith("dept-") and _aid not in (
            "dept-rescue-rangers", "dept-presentations", "dept-podcast",
            "dept-master-orchestrator"):
        _f = os.path.join(box, "agents", _aid, "agent")
        os.makedirs(_f, exist_ok=True)
        open(os.path.join(_f, "openclaw-agent.sqlite"), "w").write("db-%s\n" % _aid)
        _s = os.path.join(box, "agents", _aid, "sessions")
        os.makedirs(_s, exist_ok=True)
        open(os.path.join(_s, "sessions.jsonl"), "w").write("sess-%s\n" % _aid)
        open(os.path.join(box, "agents", _aid, "MEMORY.md"), "w").write("mem-%s\n" % _aid)
import sqlite3 as _sq
_dbp = os.path.join(box, "data", "mission-control.db")
os.makedirs(os.path.dirname(_dbp), exist_ok=True)
_con = _sq.connect(_dbp)
_con.executescript("""
    CREATE TABLE workspaces (id TEXT PRIMARY KEY, name TEXT, slug TEXT UNIQUE, company_id TEXT,
        head_agent_id TEXT, department_group TEXT, archived_at TEXT);
    CREATE TABLE agents (id TEXT PRIMARY KEY, workspace_id TEXT DEFAULT 'default', name TEXT,
        role TEXT, is_master INTEGER DEFAULT 0, openclaw_agent_id TEXT, is_active INTEGER DEFAULT 1);
    CREATE TABLE tasks (id TEXT PRIMARY KEY, workspace_id TEXT, title TEXT, status TEXT,
        assigned_agent_id TEXT, assignment_version INTEGER DEFAULT 0, archived_at TEXT, updated_at TEXT);
""")
_con.execute("INSERT INTO workspaces (id, name, slug, company_id) VALUES ('default','Default','default','c1')")
for _slug in shipped:
    _con.execute("INSERT INTO workspaces (id, name, slug, company_id) VALUES (?,?,?,'c1')",
                 ("ws-" + _slug[5:], _slug.title(), _slug[5:]))
_con.execute("INSERT INTO agents (id, workspace_id, name, role, is_master, openclaw_agent_id) "
             "VALUES ('a-ceo','ws-master-orchestrator','','CEO',1,'')")
_con.commit(); _con.close()
print("box shipped:", " ".join(shipped))
PY

# Delivered boxes carry scripts/oc-sqlite-store-cap.py; stub proves cover.
mkdir -p "$BOX/scripts"
printf 'import sys; sys.exit(0)\n' > "$BOX/scripts/oc-sqlite-store-cap.py"

run_conv() {  # $1.. = converter args
  BOX="$BOX" CALL_LOG="$T/calls.log" PATH="$T/bin:/usr/bin:/bin" HOME="$T/home" \
    TMPDIR="$T/tmp" python3 -I "$SCRIPTS/core-company-convert.py" --root "$BOX" "$@" 2>&1
}
count_live() { python3 -I -c 'import json,sys; e=(json.load(open(sys.argv[1]))["agents"] or {}).get("entries") or {}; print(len(e))' "$BOX/openclaw.json"; }

START="$(count_live)"
PLAN="$(run_conv)"
CONV="$(run_conv --apply --phase convert)"; RC=$?
END="$(count_live)"
WORD="$(grep -o 'STATUS=[a-z-]*' <<<"$CONV" | tail -1 | cut -d= -f2)"
EXPECTED="$(grep -o 'expected=[0-9]*' <<<"$CONV" | tail -1 | cut -d= -f2)"

[ "$RC" = "0" ] && [ "$WORD" = "consolidated" ] \
  && ok "a2 one convert retires the box: STATUS=$WORD rc=$RC ($START -> $END agents)" \
  || bad "a2 convert did not consolidate: rc=$RC word='${WORD:-none}' ($START -> $END); tail: $(tail -3 <<<"$CONV" | tr '\n' ' ')"
[ -n "$EXPECTED" ] && [ "$END" = "$EXPECTED" ] \
  && ok "a2 live count equals the planner's expected list ($END = $EXPECTED)" \
  || bad "a2 live=$END but expected='${EXPECTED:-none}'"

if [ -f "$T/calls.log" ] && python3 -I - "$T/calls.log" <<'PY'
import json, sys
bad = 0
seen = 0
for line in open(sys.argv[1]):
    args = json.loads(line)
    if args[:3] == ["gateway", "call", "agents.delete"]:
        seen += 1
        if "--params" in args:
            params = json.loads(args[args.index("--params") + 1])
            if "id" in params and "agentId" not in params:
                bad += 1
print("deletes=%d id_only=%d" % (seen, bad))
raise SystemExit(1 if bad or seen == 0 else 0)
PY
then
  ok "a3 every agents.delete call carries agentId, never id (the measured shape)"
else
  bad "a3 no agents.delete call carried agentId (none made, or one used id)"
fi

CONV2="$(run_conv --apply --phase convert)"; RC2=$?
WORD2="$(grep -o 'STATUS=[a-z-]*' <<<"$CONV2" | tail -1 | cut -d= -f2)"
END2="$(count_live)"
[ "$RC2" = "0" ] && [ "$WORD2" = "consolidated" ] && [ "$END2" = "$END" ] \
  && ok "a4 a second roll pass is a no-op consolidated (the default mode full)" \
  || bad "a4 second pass: rc=$RC2 word='${WORD2:-none}' live=$END2 (was $END)"

echo
if [ "$fail" -eq 0 ]; then echo "RESULT PASS row-a18"; else echo "RESULT FAIL row-a18"; fi
exit "$fail"
