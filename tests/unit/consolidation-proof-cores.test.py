#!/usr/bin/env python3
"""consolidation-proof.py: the second half -- A1..A7, S1..S4, E1..E4, F1, F2, C1, K1.

The first file (consolidation-proof.test.py) proves the department, procedure
and persona checks on a fixture where the agent half is a stub. This file
proves the agent and stability half: one fixture per check, each flipping ONE
check, plus the four last lines and their exit codes on this half's checks.

The sibling tools are STUBS here for the same reason as in the first file:
core-company-convert.py, core_roster.py, embedding_health.py and
owner_approval_selftest.py are other workstreams' instruments; a stub answers
only the flags this proof calls. The proof itself is the real tool.

Run: python3 -I tests/unit/consolidation-proof-cores.test.py
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TOOL = REPO / "scripts" / "consolidation-proof.py"

TEN = ["creative-media", "customer-success", "finance-legal", "leadership-planning",
       "marketing-growth", "operations-delivery", "personal-assistance",
       "quality-reliability", "sales-partnerships", "technology-automation"]
ELEVEN = TEN + ["general"]

MIGRATE_STUB = '''#!/usr/bin/env python3
"""Stub of migrate-departments-to-ten.py: only the flags the proof calls."""
import json, sys
args = sys.argv[1:]
if "--resolve" in args:
    print(json.dumps({"trees": [{"path": FIXTURE_TREE, "source": "test"}], "searched": []}))
    sys.exit(0)
if "--list-departments" in args:
    print(json.dumps(sorted(FIXTURE_DEPARTMENTS)))
    sys.exit(0)
if "--json" in args:
    print(json.dumps({"mode": "check", "moves": [], "repairs": [],
                      "preservedInPlace": [], "refusedDepartments": []}))
else:
    print("nothing to move: already in the ten-department layout")
sys.exit(0)
'''

SELECTOR_STUB = '''#!/usr/bin/env python3
"""Stub of persona-selector-v2.py: only --pool-for."""
import json, sys
args = sys.argv[1:]
if "--pool-for" not in args:
    sys.stderr.write("stub supports only --pool-for\\n")
    sys.exit(2)
ident = args[args.index("--pool-for") + 1]
pools = json.load(open(FIXTURE_POOLS))
print(json.dumps({"pool": pools.get(ident, ["leadership"])}))
'''

CONVERTER_STUB = '''#!/usr/bin/env python3
"""Stub of core-company-convert.py: only --status --json, and the plan form.

CONVERTED is the fixture's own switch: an unconverted fixture answers the way
the operator Mac answers today (no marker, nothing retired).
"""
import json, sys
CONVERTED = FIXTURE_CONVERTED
args = sys.argv[1:]
if "--status" in args:
    print(json.dumps({
        "marker": "core-v1" if CONVERTED else None,
        "phase": "retired" if CONVERTED else None,
        "live_agents": 16,
        "would_add": [] if CONVERTED else ["dept-marketing-growth"],
        "retire_partial": None if CONVERTED else "dept-healer: unsupported",
        "pending": {} if CONVERTED else {"dept-healer": "unsupported"},
    }))
    sys.exit(0)
print("core-convert: STATUS=%s live=16 expected=16 added=0 retired=0 kept=4 reason=-"
      % ("consolidated" if CONVERTED else "work"))
sys.exit(0 if CONVERTED else 1)
'''

ROSTER_STUB = '''#!/usr/bin/env python3
"""Stub of core_roster.py: only --json --expected."""
import json, sys
args = sys.argv[1:]
if "--expected" not in args:
    sys.stderr.write("stub supports only --json --expected\\n")
    sys.exit(2)
for agent_id in FIXTURE_EXPECTED:
    print(agent_id)
sys.exit(0)
'''

EMBED_HEALTH_STUB = '''#!/usr/bin/env python3
"""Stub of embedding_health.py: only --json, and only the two facts E1 reads."""
import json, sys
LIVE = FIXTURE_LIVE_DB
print(json.dumps({
    "overall": "pass",
    "cc_db_path": LIVE,
    "memory_fallback_ok": True,
    "memory_fallback_val": "openai",
    "indexes": {
        "memory_search": {"pass": True, "leg_b_stamp_match": True},
        "persona_gemini": {"pass": True, "leg_b_stamp_match": True},
        "cc_sop": {"pass": True, "leg_b_stamp_match": True},
    },
}))
'''

APPROVAL_STUB = '''#!/usr/bin/env python3
"""Stub of owner_approval_selftest.py: --dry --json answers the nine kinds."""
import json, sys
kinds = ["skill75", "social-planner", "our-side", "client-question",
         "money", "send", "budget", "publish", "deploy"]
print(json.dumps({"kinds": [{"kind": k, "accepted": True} for k in kinds]}))
'''

CHANNELS_STUB = '''#!/usr/bin/env python3
"""Stub of the `openclaw` binary: only `channels status --json`,
`cron list --json` and `gateway call agents.list`. CONNECTED is the
fixture's switch; JOBS names the scheduled jobs the gateway holds."""
import json, sys
CONNECTED = FIXTURE_CONNECTED
JOBS = FIXTURE_JOBS
args = sys.argv[1:]
if args[:2] == ["channels", "status"]:
    print(json.dumps({"channels": {
        "buzz": {"configured": True, "running": True,
                 "connected": CONNECTED == "1"},
        "telegram": {"configured": True, "running": True,
                     "connected": True},
    }}))
    sys.exit(0)
if args[:2] == ["cron", "list"]:
    print(json.dumps({"jobs": JOBS, "hasMore": False, "nextOffset": None}))
    sys.exit(0)
if args[:2] == ["gateway", "call"]:
    # the gateway's own roster is the fixture's own settings file
    import os
    cfg = json.load(open(os.environ["OC_CONFIG"] + "/openclaw.json"))
    ids = sorted((cfg.get("agents") or {}).get("entries") or {})
    print(json.dumps({"agents": [{"id": i} for i in ids]}))
    sys.exit(0)
sys.stderr.write("stub openclaw supports only channels status, cron list and gateway call\\n")
sys.exit(2)
'''

INGEST_ROUTE = '''
export async function POST(req: Request) {
  const dry = new URL(req.url).searchParams.get('dry');
  return Response.json({ agent_id: 'dept-head', specialty: 'sales', dry });
}
'''


def stub_text(jobs, connected="1"):
    """The openclaw stub with this box's own channel and job answers."""
    return (CHANNELS_STUB
            .replace("FIXTURE_CONNECTED", repr(connected))
            .replace("FIXTURE_JOBS", repr(jobs)))


def build_box(root: Path, *, converted=True, moves=0, custom=("daily-briefings",),
              extra_agent=None, missing_head=None, binding_to=None,
              stuck_cards=0, identity_size=None, fallback="openai",
              channels_connected=True, embedding_missing=0, record_warning=None,
              agent_name=None, head_name_override=None, memory_uncovered=False,
              drop_binding=False, entry_changed=None, missing_vector_live=False,
              receipt_missing=False, receipt_entry_changed=None,
              before_unconverted=False):
    """A complete fixture box.

    `before_unconverted=True` writes the box AS IT WAS BEFORE the update: the
    shipped specialty agents live and no heads. The test then runs the real
    access-controlled pair the spec names -- snapshot on the before box, then
    the box is replaced by the converted one -- so folded ids are non-empty and
    A4's receipt proof is a real assertion, not a vacuous pass. Every other
    keyword is ONE mutation applied to the converted box.
    """
    root.mkdir(parents=True, exist_ok=True)
    work = root / "work"
    work.mkdir(exist_ok=True)

    tree = work / "departments"
    tree.mkdir(exist_ok=True)
    names = list(ELEVEN)
    for name in names:
        folder = tree / name
        (folder / name).mkdir(parents=True, exist_ok=True)
        (folder / name / "how-to.md").write_text("### SOP one\n%s\n" % name, encoding="utf-8")
        (folder / name / "MEMORY.md").write_text("memory %s\n" % name, encoding="utf-8")
        (folder / name / "memory").mkdir(exist_ok=True)
        (folder / name / "memory" / "note.md").write_text("n\n", encoding="utf-8")
    for extra in custom:
        folder = tree / extra
        folder.mkdir(exist_ok=True)
        (folder / "how-to.md").write_text("### SOP custom\n", encoding="utf-8")
    link = tree / "old-specialty-link"
    if not link.exists() and not link.is_symlink():
        link.symlink_to(tree / names[0] / names[0])

    table = {"aliases": {"billing": "billing-finance"}, "departments": {}}
    specialties = {}
    for name in names:
        spec = "%s-specialty" % name
        table["departments"][name] = {
            "id": name, "label": name.replace("-", " ").title(),
            "agent": "dept-general-task" if name == "general" else "dept-%s" % name,
            "specialties": [spec],
        }
        specialties[name] = spec
    tools_dir = work / "23-ai-workforce-blueprint" / "scripts"
    tools_dir.mkdir(parents=True, exist_ok=True)
    (work / "23-ai-workforce-blueprint" / "department-groups.json").write_text(
        json.dumps(table), encoding="utf-8")

    state = {"interviewComplete": True,
             "departments": [{"slug": c, "status": "done"} for c in custom]}
    if converted:
        state["rosterModel"] = "core-v1"
        state["coreCompanyPhase"] = "retired"
    (work / ".workforce-build-state.json").write_text(json.dumps(state), encoding="utf-8")

    root_oc = root / ".openclaw"
    root_oc.mkdir(exist_ok=True)
    (root_oc / "workspace").mkdir(exist_ok=True)
    (root_oc / "workspace" / ".workforce-build-state.json").write_text(
        json.dumps(state), encoding="utf-8")
    (root_oc / "agents").mkdir(exist_ok=True)

    def head_name(dept_id, label):
        if head_name_override and dept_id == "dept-creative-media":
            return head_name_override
        return "Head Of %s" % label

    entries = {"main": {"name": agent_name or "CEO",
                        "workspace": str(root_oc / "agents" / "main")}}
    (root_oc / "agents" / "main").mkdir(parents=True, exist_ok=True)
    for dept_id, dept in sorted(table["departments"].items()):
        head_id = dept["agent"]
        if missing_head == head_id:
            continue
        label = dept["label"]
        workspace = root_oc / "agents" / head_id
        extra_paths = [str(tree / dept_id)]
        if memory_uncovered and head_id == "dept-creative-media":
            extra_paths = []
        entries[head_id] = {
            "name": head_name(head_id, label),
            "workspace": str(workspace),
            "agentDir": str(workspace),
            "memory": {"search": {"extraPaths": extra_paths}},
        }
        workspace.mkdir(parents=True, exist_ok=True)
        for shared in ("AGENTS.md", "TOOLS.md", "USER.md"):
            (workspace / shared).write_text("shared\n", encoding="utf-8")
        size = identity_size if (identity_size and head_id == "dept-creative-media") else 120
        (workspace / "IDENTITY.md").write_text("x" * size, encoding="utf-8")
        (workspace / "SOUL.md").write_text("s", encoding="utf-8")
    for shared in ("AGENTS.md", "TOOLS.md", "USER.md"):
        (root_oc / "agents" / "main" / shared).write_text("shared\n", encoding="utf-8")
    (root_oc / "agents" / "main" / "IDENTITY.md").write_text("x" * 120, encoding="utf-8")
    (root_oc / "agents" / "main" / "SOUL.md").write_text("s", encoding="utf-8")
    for kept, name in (("dept-presentations", "Presentations"),
                       ("dept-podcast", "Podcast"),
                       ("dept-master-orchestrator", "Orchestrator"),
                       ("dept-rescue-rangers", "Rescue Rangers")):
        workspace = root_oc / "agents" / kept
        workspace.mkdir(parents=True, exist_ok=True)
        for shared in ("AGENTS.md", "TOOLS.md", "USER.md"):
            (workspace / shared).write_text("shared\n", encoding="utf-8")
        entries[kept] = {"name": name, "workspace": str(workspace)}
    for c in custom:
        workspace = root_oc / "agents" / ("dept-%s" % c)
        workspace.mkdir(parents=True, exist_ok=True)
        for shared in ("AGENTS.md", "TOOLS.md", "USER.md"):
            (workspace / shared).write_text("shared\n", encoding="utf-8")
        entries["dept-%s" % c] = {"name": "Head Of %s" % c.replace("-", " ").title(),
                                  "workspace": str(workspace)}
    client_ws = root_oc / "agents" / "client-helper"
    client_ws.mkdir(parents=True, exist_ok=True)
    for shared in ("AGENTS.md", "TOOLS.md", "USER.md"):
        (client_ws / shared).write_text("shared\n", encoding="utf-8")
    entries["client-helper"] = {"name": "Client Helper", "model": "client/own",
                                "workspace": str(client_ws)}
    if entry_changed:
        entries[entry_changed]["clientKey"] = "changed after the snapshot"
    if extra_agent:
        entries[extra_agent[0]] = extra_agent[1]

    bindings = [{"agentId": "main", "channel": "telegram", "chatId": "2"}]
    if not drop_binding:
        bindings.append({"agentId": "dept-marketing", "channel": "buzz", "chatId": "1"})
    if binding_to:
        bindings.append({"agentId": binding_to, "channel": "slack", "chatId": "3"})
    (root_oc / "openclaw.json").write_text(json.dumps({
        "agents": {"entries": entries},
        "bindings": bindings,
        "channels": {"marker": "channels-value"},
        "plugins": {"marker": "plugins-value"},
        "cron": {"jobs": []},
        "memory": {"search": {"fallback": fallback}},
        "gateway": {"port": 1},
    }), encoding="utf-8")

    # the receipt: each folded shipped specialty with its WHOLE entry
    folded = {}
    for dept_id, dept in table["departments"].items():
        if dept_id == "general":
            continue
        spec = "%s-specialty" % dept_id
        workspace = root_oc / "agents" / ("dept-%s" % spec)
        workspace.mkdir(parents=True, exist_ok=True)
        folded["dept-%s" % spec] = {
            "model": "box/default", "thinkingDefault": "high",
            "name": "%s Specialty" % dept_id,
            "workspace": str(workspace), "agentDir": str(workspace),
        }
    if receipt_entry_changed:
        folded[receipt_entry_changed["id"]]["model"] = "not-the-old-one"
    receipt = {
        "version": 1, "phase": "retire", "completed": True,
        "added": [{"id": dept["agent"], "entry": entries.get(dept["agent"], {})}
                  for dept in table["departments"].values()],
        "retired": [{"id": agent_id, "entry": entry, "done": True,
                     "bindings_moved": [], "jobs_moved": []}
                    for agent_id, entry in folded.items()],
        "kept": [{"id": k, "reason": "kept by name"}
                 for k in ("dept-presentations", "dept-podcast", "dept-master-orchestrator")]
                + [{"id": "dept-rescue-rangers", "reason": "operator rescue desk"}],
    }
    receipt_path = root_oc / "workspace" / ".core-company-convert.receipt.json"
    if receipt_missing:
        # a removal mutation: an earlier build of this box left one behind
        try:
            receipt_path.unlink()
        except FileNotFoundError:
            pass
    else:
        receipt_path.write_text(json.dumps(receipt), encoding="utf-8")

    if before_unconverted:
        # the box AS IT WAS BEFORE the update: the shipped specialty agents are
        # live, no head is; the receipt records what the conversion will fold.
        live = {}
        for agent_id, entry in entries.items():
            dept_id = None
            for name, dept in table["departments"].items():
                if dept["agent"] == agent_id:
                    dept_id = name
            if dept_id is not None and dept_id != "general":
                continue  # a head does not exist before the conversion
            live[agent_id] = entry
        for agent_id, entry in folded.items():
            live[agent_id] = entry
        (root_oc / "openclaw.json").write_text(json.dumps({
            "agents": {"entries": live},
            "bindings": [{"agentId": "main", "channel": "telegram", "chatId": "2"},
                         {"agentId": "dept-marketing-growth-specialty",
                          "channel": "buzz", "chatId": "1"}],
            "channels": {"marker": "channels-value"},
            "plugins": {"marker": "plugins-value"},
            "cron": {"jobs": []},
            "memory": {"search": {"fallback": fallback}},
            "gateway": {"port": 1},
        }), encoding="utf-8")

    # Command Center (one small database)
    cc = root / "command-center"
    cc.mkdir(exist_ok=True)
    (cc / "src" / "app" / "api" / "tasks" / "ingest").mkdir(parents=True, exist_ok=True)
    (cc / "src" / "app" / "api" / "tasks" / "ingest" / "route.ts").write_text(
        INGEST_ROUTE, encoding="utf-8")
    db_path = cc / "mission-control.db"
    if db_path.exists():
        db_path.unlink()  # a re-build of the same root starts from a clean DB
    conn = sqlite3.connect(str(db_path))
    conn.execute("create table sops (id TEXT PRIMARY KEY, name TEXT, slug TEXT, "
                 "description TEXT, steps TEXT, success_criteria TEXT, task_keywords TEXT, "
                 "persona_hints TEXT, deleted_at TEXT, home_department TEXT, "
                 "specialty TEXT, department_original TEXT, department TEXT)")
    conn.executemany("insert into sops values (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     [("sop-%d" % i, "SOP %d" % i, "sop-%d" % i, "d", "[]", "[]",
                       "k", None, None, "marketing-growth", "sales", "Sales",
                       "marketing-growth") for i in range(6)])
    conn.execute("create table workspaces (id TEXT, department_group TEXT, archived_at TEXT)")
    conn.executemany("insert into workspaces values (?,?,?)",
                     [("w%d" % i, "marketing-growth", None) for i in range(5)])
    conn.execute("create table sop_embeddings (sop_id TEXT, embedding_model TEXT, "
                 "embedding_dims INTEGER)")
    rows = [("sop-%d" % i, "m", 768) for i in range(6 if not missing_vector_live else 5)]
    conn.executemany("insert into sop_embeddings values (?,?,?)", rows)
    conn.execute("create table persona_assignment (id TEXT, department_id TEXT, "
                 "task_category TEXT, persona_id TEXT)")
    conn.executemany("insert into persona_assignment values (?,?,?,?)",
                     [("pa%d" % i, "sales", "c%d" % i, "p%d" % i) for i in range(3)])
    conn.execute("create table tasks (id TEXT, status TEXT, block_reason TEXT, "
                 "updated_at TEXT, audience TEXT)")
    conn.executemany("insert into tasks values (?,?,?,?,?)",
                     [("t%d" % i, "blocked", "gateway_down",
                       "2020-01-01 00:00:00", "SYSTEM") for i in range(stuck_cards)]
                     + [("ok1", "done", None, "2020-01-01 00:00:00", "OWNER")])
    conn.commit()
    conn.close()
    (cc / ".env.local").write_text("DATABASE_PATH=mission-control.db\nPORT=1\n",
                                   encoding="utf-8")
    skills = root_oc / "skills"
    skills.mkdir(exist_ok=True)
    state_text = "state=ok\ndir=%s\nhead=abc\nbranch=main\n" % cc
    (skills / ".command-center-state").write_text(state_text, encoding="utf-8")
    (work / ".command-center-state").write_text(state_text, encoding="utf-8")

    warnings = []
    if record_warning:
        warnings.append({"step": record_warning, "word": "refused", "detail": "x"})
    (skills / ".onboarding-last-run.json").write_text(json.dumps({"warnings": warnings}),
                                                      encoding="utf-8")

    # personas (the first file's half still reads these; kept whole)
    base = work / "22-book-to-persona-coaching-leadership-system"
    for i in range(4):
        (base / "personas" / ("persona-%d" % i)).mkdir(parents=True, exist_ok=True)
    (base / "persona-categories.json").write_text(json.dumps(
        {"personas": {("persona-%d" % i): {} for i in range(4)}}), encoding="utf-8")
    (work / "shared-utils" / "prebuilt-index").mkdir(parents=True, exist_ok=True)
    (work / "shared-utils" / "prebuilt-index" / "INDEX-MANIFEST.json").write_text(
        json.dumps({"persona_count": 4}), encoding="utf-8")

    # the tool, copied where repo_root() and skill_dir() resolve to fixture data
    (work / "scripts").mkdir(exist_ok=True)
    shutil.copy2(str(TOOL), str(work / "scripts" / "consolidation-proof.py"))

    # sibling stubs
    pools = {}
    for name in names:
        pools[specialties[name]] = ["specialty-persona-a", "specialty-persona-b"]
        pools[name] = ["specialty-persona-a", "specialty-persona-b"]
    pools_path = work / "pools.json"
    pools_path.write_text(json.dumps(pools), encoding="utf-8")
    migrate = tools_dir / "migrate-departments-to-ten.py"
    migrate.write_text(MIGRATE_STUB.replace("FIXTURE_TREE", repr(str(tree)))
                       .replace("FIXTURE_DEPARTMENTS", repr(sorted(set(names) | set(custom)))),
                       encoding="utf-8")
    (tools_dir / "persona-selector-v2.py").write_text(
        SELECTOR_STUB.replace("FIXTURE_POOLS", repr(str(pools_path))), encoding="utf-8")
    (tools_dir / "core-company-convert.py").write_text(
        CONVERTER_STUB.replace("FIXTURE_CONVERTED", repr(bool(converted))), encoding="utf-8")
    (tools_dir / "core_roster.py").write_text(
        ROSTER_STUB.replace("FIXTURE_EXPECTED", repr(sorted(entries))), encoding="utf-8")
    shared = work / "shared-utils"
    shared.mkdir(exist_ok=True)
    (shared / "embedding_health.py").write_text(
        EMBED_HEALTH_STUB.replace("FIXTURE_LIVE_DB", repr(str(db_path))), encoding="utf-8")
    (shared / "owner_approval_selftest.py").write_text(APPROVAL_STUB, encoding="utf-8")

    # the openclaw stub on PATH (channels status, cron list, gateway call)
    bin_dir = root / "bin"
    bin_dir.mkdir(exist_ok=True)
    jobs = [{"id": "job-1", "name": "morning-report", "agentId": "main"},
            {"id": "job-2", "name": "rr-repair-desk-poll",
             "agentId": "dept-rescue-rangers"}]
    openclaw = bin_dir / "openclaw"
    openclaw.write_text(stub_text(jobs), encoding="utf-8")
    openclaw.chmod(0o755)
    return {"root": work, "tree": tree, "bin": bin_dir}


def run_tool(cwd, args, bin_dir=None, health_url=None):
    env = dict(os.environ)
    env.pop("CC_DIR", None)
    env["OC_CONFIG"] = str(cwd / ".openclaw")
    env["WORKFORCE_BUILD_STATE_FILE"] = str(cwd / "work" / ".workforce-build-state.json")
    if health_url:
        env["CONSOLIDATION_HEALTH_URL"] = health_url
    else:
        env.pop("CONSOLIDATION_HEALTH_URL", None)
    if bin_dir is not None:
        env["PATH"] = str(bin_dir) + os.pathsep + env.get("PATH", "")
    fixture_tool = cwd / "work" / "scripts" / "consolidation-proof.py"
    tool = fixture_tool if fixture_tool.is_file() else TOOL
    proc = subprocess.run([sys.executable, "-I", str(tool)] + args,
                          capture_output=True, text=True, cwd=str(cwd), env=env,
                          timeout=600)
    return proc.returncode, proc.stdout, proc.stderr


def last_line(out):
    lines = [l for l in out.strip().splitlines() if l.strip()]
    return lines[-1] if lines else ""


def failing_reasons(out):
    return {line.split(":", 1)[0][len("REASON "):].strip() for line in out.splitlines()
            if line.startswith("REASON ") and "UNREAD (" not in line}


def unread_reasons(out):
    return {line.split(":", 1)[0][len("REASON "):].strip() for line in out.splitlines()
            if line.startswith("REASON ") and "UNREAD (" in line}


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # One /healthz server for the whole file: S2 and C1 must be able to be
        # clean on a clean box, and a fixture never binds a gateway port.
        import socket
        import threading
        import time
        from http.server import BaseHTTPRequestHandler, HTTPServer

        class Handler(BaseHTTPRequestHandler):
            healthy = True

            def log_message(self, *a):
                pass

            def do_GET(self):
                code = 200 if (self.path.startswith("/healthz") and self.healthy) else 503
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")

        cls.handler = Handler
        cls.health_server = HTTPServer(("127.0.0.1", 0), Handler)
        cls.health_url = "http://127.0.0.1:%d" % cls.health_server.server_address[1]
        cls.health_thread = threading.Thread(target=cls.health_server.serve_forever,
                                             daemon=True)
        cls.health_thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.health_server.shutdown()
        cls.health_server.server_close()

    def setUp(self):
        self.handler.healthy = True
        self.tmp = Path(tempfile.mkdtemp(prefix="consolidation-cores-"))
        self.addCleanup(shutil.rmtree, str(self.tmp), True)

    def box(self, **kwargs):
        return build_box(self.tmp, **kwargs)

    def snapshot(self):
        snap = self.tmp / "snap.json"
        # the fixture's own stub MUST answer channels/cron/gateway reads, or a
        # test run here would read the real box's gateway
        bin_dir = self.tmp / "bin"
        rc, out, err = run_tool(self.tmp, ["snapshot", "--out", str(snap)],
                                bin_dir=bin_dir if bin_dir.is_dir() else None,
                                health_url=self.health_url)
        self.assertEqual(rc, 0, "snapshot failed: %s %s" % (out, err))
        return snap

    def verify(self, groups, **kwargs):
        # Snapshot the CLEAN box, then apply the ONE mutation and verify it.
        # Building the mutation first would record the broken state as the
        # baseline and no check could ever see it -- the whole suite's own
        # false green. `before_unconverted` is the spec's real before/after
        # pair and is used directly by the A4 tests, not through here.
        built = self.box()
        snap = self.snapshot()
        if kwargs:
            # The expected roster is the CLEAN box's. build_box rewrites the
            # roster stub from whatever entries it just wrote, so a mutated
            # rebuild would make "expected" equal "live" and A2 could never
            # fire. Keep the clean stub: it is the box's true expected list.
            roster = (self.tmp / "work" / "23-ai-workforce-blueprint" / "scripts"
                      / "core_roster.py")
            clean_stub = roster.read_text(encoding="utf-8") if roster.is_file() else None
            built = self.box(**kwargs)
            if clean_stub is not None:
                roster.write_text(clean_stub, encoding="utf-8")
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap),
                                           "--only", groups], built["bin"],
                                health_url=self.health_url)
        return rc, out, err, built

    def assert_only(self, group, check, rc, out, err, built=None, also=()):
        # `also` names checks that a removal mutation legitimately drags with
        # it (a deleted head also empties its receipt row and its name). Every
        # check outside `{check} | set(also)` must stay green.
        failed = failing_reasons(out)
        self.assertEqual(failed, {check} | set(also),
                         "expected only %s to fail, got %s\n%s" % (check, failed, out))
        self.assertEqual(rc, 1, "a failing check must exit 1\n%s" % out)
        self.assertIn("NOT CONSOLIDATED", last_line(out))


class TestCleanConvertedBox(Base):
    def test_the_agent_half_is_clean(self):
        rc, out, err, _ = self.verify("agents")
        self.assertEqual(rc, 0, out + err)
        self.assertIn("CONSOLIDATED", last_line(out))

    def test_the_stability_and_embedding_half_is_clean(self):
        rc, out, err, _ = self.verify("stability,embeddings")
        self.assertEqual(rc, 0, out + err)
        self.assertIn("CONSOLIDATED", last_line(out))

    def test_the_groups_this_fixture_can_answer_are_all_clean(self):
        # D5 posts to a live Command Center; the fixture has none, so D5 is
        # UNREAD here by design (proven separately in the first test file).
        built = self.box()
        snap = self.snapshot()
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap),
                                           "--only",
                                           "agents,procedures,personas,stability,embeddings"],
                                built["bin"], health_url=self.health_url)
        self.assertEqual(rc, 0, out + err)
        self.assertIn("CONSOLIDATED", last_line(out))

    def test_snapshot_holds_no_name_no_chat_id(self):
        built = self.box()
        snap = self.snapshot()
        text = snap.read_text(encoding="utf-8")
        # a person's name, a chat id, a model value, a setting value: none may
        # appear. A channel TYPE ("telegram") is not a name and not a chat id.
        for forbidden in ("CEO", "Head Of", "chatId", "client/own",
                          "channels-value", "plugins-value"):
            self.assertNotIn(forbidden, text)
        data = json.loads(text)
        # bindings are (agentId, sha of the rest) only
        for row in data.get("bindings") or []:
            self.assertEqual(set(row), {"agentId", "rest"})
        # a name is never stored, only its hash and whether it was a default
        for row in (data.get("agent_names") or {}).values():
            self.assertEqual(set(row), {"sha", "default"})
        data = json.loads(text)
        self.assertTrue(all(isinstance(v, dict) and set(v) == {"sha", "default"}
                            for v in (data.get("agent_names") or {}).values()))


class TestOneFixturePerAgentCheck(Base):
    def test_a1_unconverted(self):
        self.assert_only("agents", "A1", *self.verify("agents", converted=False)[:3])

    def test_a2_an_extra_agent(self):
        self.assert_only("agents", "A2",
                         *self.verify("agents",
                                      extra_agent=("dept-healer", {"name": "Healer"}))[:3])

    def test_a2_a_missing_head(self):
        rc, out, err, _ = self.verify("agents", missing_head="dept-marketing-growth")
        self.assert_only("agents", "A2", rc, out, err, also=("A4", "A7"))

    def test_a3_a_shipped_specialty_live_without_a_reason(self):
        # A2 must stay green for A3's case to be A3's: the expected list names
        # the specialty too, so the id set is equal and only the fixed-reason
        # rule is broken. `extra_agent` alone would fail A2 first.
        built = self.box(extra_agent=("dept-creative-media-specialty",
                                      {"name": "Specialty", "model": "box/own"}))
        snap = self.snapshot()
        roster = (self.tmp / "work" / "23-ai-workforce-blueprint" / "scripts"
                  / "core_roster.py")
        config = json.loads((self.tmp / ".openclaw" / "openclaw.json").read_text())
        roster.write_text(ROSTER_STUB.replace(
            "FIXTURE_EXPECTED", repr(sorted(config["agents"]["entries"]))))
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap),
                                           "--only", "agents"], built["bin"],
                                health_url=self.health_url)
        self.assert_only("agents", "A3", rc, out, err)

    def test_a4_a_receipt_that_changed_the_old_model(self):
        # the spec's own sequence: snapshot the BEFORE box, then verify the
        # converted one. Only then is a folded id in the snapshot's agent set.
        built = self.box(before_unconverted=True)
        snap = self.snapshot()
        build_box(self.tmp, receipt_entry_changed={
            "id": "dept-marketing-growth-specialty"})
        built = {"bin": self.tmp / "bin"}
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap),
                                           "--only", "agents"], built["bin"],
                                health_url=self.health_url)
        self.assert_only("agents", "A4", rc, out, err)

    def test_a4_a_clean_conversion_passes_and_reports_the_fold(self):
        built = self.box(before_unconverted=True)
        snap = self.snapshot()
        build_box(self.tmp)
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap),
                                           "--only", "agents"],
                                self.tmp / "bin", health_url=self.health_url)
        self.assertEqual(rc, 0, out + err)
        self.assertIn("CONSOLIDATED", last_line(out))

    def test_a4_a_missing_receipt_is_unread_never_a_pass(self):
        rc, out, err, _ = self.verify("agents", receipt_missing=True)
        self.assertEqual(rc, 2, out)
        self.assertIn("A4", unread_reasons(out), out)

    def test_a5_a_client_agent_changed_after_the_snapshot(self):
        built = self.box()
        snap = self.snapshot()
        config_path = self.tmp / ".openclaw" / "openclaw.json"
        config = json.loads(config_path.read_text(encoding="utf-8"))
        config["agents"]["entries"]["client-helper"]["model"] = "rewritten/by/the/update"
        config_path.write_text(json.dumps(config), encoding="utf-8")
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap),
                                           "--only", "agents"], built["bin"],
                                health_url=self.health_url)
        self.assert_only("agents", "A5", rc, out, err)

    def test_a6_a_lost_binding(self):
        self.assert_only("agents", "A6", *self.verify("agents", drop_binding=True)[:3])

    def test_a6_a_job_that_vanished(self):
        # the job must vanish BETWEEN the snapshot and the verify
        built = self.box()
        snap = self.snapshot()
        stub = built["bin"] / "openclaw"
        stub.write_text(stub_text([{"id": "job-1", "name": "morning-report",
                                    "agentId": "main"}]), encoding="utf-8")
        stub.chmod(0o755)
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap),
                                           "--only", "agents"], built["bin"],
                                health_url=self.health_url)
        self.assert_only("agents", "A6", rc, out, err)

    def test_a6_a_job_still_naming_a_folded_agent(self):
        # the folded ids only exist in the spec's real pair: snapshot the box
        # as it was before the update, then verify the converted one.
        built = self.box(before_unconverted=True)
        snap = self.snapshot()
        self.box()
        stub = built["bin"] / "openclaw"
        stub.write_text(stub_text([
            {"id": "job-1", "name": "morning-report", "agentId": "main"},
            {"id": "job-2", "name": "rr-repair-desk-poll",
             "agentId": "dept-rescue-rangers"},
            {"id": "job-3", "name": "orphan", "agentId": "dept-marketing-growth-specialty"},
        ]), encoding="utf-8")
        stub.chmod(0o755)
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap),
                                           "--only", "agents"], built["bin"],
                                health_url=self.health_url)
        self.assert_only("agents", "A6", rc, out, err)

    def test_a7_a_head_named_something_else(self):
        self.assert_only("agents", "A7",
                         *self.verify("agents", head_name_override="Marketing Boss")[:3])

    def test_a7_the_ceo_renamed(self):
        # "Main" IS a shipped default, so A7 must NOT demand CEO for it. A name
        # the client really set is what A7 requires CEO for.
        self.assert_only("agents", "A7", *self.verify("agents", agent_name="Boss Man")[:3])

    def test_each_check_flips_only_itself(self):
        # one mutation, the whole agent group: only that check fails
        rc, out, err, _ = self.verify("agents", head_name_override="Marketing Boss")
        failed = failing_reasons(out)
        self.assertEqual(failed, {"A7"}, out)


class TestOneFixturePerStabilityCheck(Base):
    def test_s1_a_section_changed_after_the_snapshot(self):
        built = self.box()
        snap = self.snapshot()
        config_path = self.tmp / ".openclaw" / "openclaw.json"
        config = json.loads(config_path.read_text(encoding="utf-8"))
        config["channels"]["marker"] = "different"
        config_path.write_text(json.dumps(config), encoding="utf-8")
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap),
                                           "--only", "stability"], built["bin"],
                                health_url=self.health_url)
        failed = failing_reasons(out)
        self.assertIn("S1", failed, out)
        self.assertEqual(rc, 1)

    def test_s2_a_channel_that_was_connected_is_not(self):
        built = self.box()
        snap = self.snapshot()
        # the box's own answer changes: buzz drops
        stub = built["bin"] / "openclaw"
        stub.write_text(stub_text([{"id": "job-1", "name": "morning-report",
                                    "agentId": "main"},
                                   {"id": "job-2", "name": "rr-repair-desk-poll",
                                    "agentId": "dept-rescue-rangers"}],
                                  connected="0"), encoding="utf-8")
        stub.chmod(0o755)
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap),
                                           "--only", "stability"], built["bin"],
                                health_url=self.health_url)
        failed = failing_reasons(out)
        self.assertIn("S2", failed, out)
        self.assertEqual(rc, 1)

    def test_s2_an_unreadable_gateway_is_red_never_skipped(self):
        # no openclaw on PATH at all: S2 must fail, not pass
        # the fixture's own stub answers, so the clean box is green here
        rc, out, err, _ = self.verify("stability")
        self.assertEqual(rc, 0, out)
        built = self.box()
        snap = self.snapshot()
        env = dict(os.environ)
        # no stub, and no real openclaw either: only the base directories
        env["PATH"] = "/usr/bin:/bin"
        env["OC_CONFIG"] = str(self.tmp / ".openclaw")
        env["WORKFORCE_BUILD_STATE_FILE"] = str(
            self.tmp / "work" / ".workforce-build-state.json")
        proc = subprocess.run([sys.executable, "-I",
                               str(self.tmp / "work" / "scripts" / "consolidation-proof.py"),
                               "verify", "--before", str(snap), "--only", "stability"],
                              capture_output=True, text=True, cwd=str(self.tmp), env=env)
        failed = failing_reasons(proc.stdout)
        self.assertIn("S2", failed, proc.stdout)
        self.assertEqual(proc.returncode, 1, proc.stdout)

    def test_s3_a_memory_file_changed(self):
        built = self.box()
        snap = self.snapshot()
        target = built["tree"] / "creative-media" / "creative-media" / "MEMORY.md"
        target.write_text("rewritten\n", encoding="utf-8")
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap),
                                           "--only", "stability"], built["bin"],
                                health_url=self.health_url)
        failed = failing_reasons(out)
        self.assertIn("S3", failed, out)

    def test_s4_a_hidden_warning(self):
        self.assert_only("stability", "S4",
                         *self.verify("stability", record_warning="core-company")[:3])

    def test_c1_a_card_stuck_on_gateway_down(self):
        self.assert_only("stability", "C1", *self.verify("stability", stuck_cards=2)[:3])

    def test_f1_an_identity_file_over_the_limit(self):
        # Fable item 8: 5,000 > soft 1,200 but <= gateway 20,000 warns only
        # (NOTE/listed, verdict still CONSOLIDATED); only over the gateway
        # truncation limit fails F1.
        rc, out, _err, _built = self.verify("stability", identity_size=5000)
        self.assertEqual(failing_reasons(out), set(), out)
        self.assertIn("NOTE F1:", out)
        self.assertIn("warning:", out)
        self.assert_only("stability", "F1",
                         *self.verify("stability", identity_size=25000)[:3])

    def test_f2_a_shared_file_that_differs(self):
        built = self.box()
        snap = self.snapshot()
        (self.tmp / ".openclaw" / "agents" / "dept-podcast" / "AGENTS.md").write_text(
            "different\n", encoding="utf-8")
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap),
                                           "--only", "stability"], built["bin"],
                                health_url=self.health_url)
        failed = failing_reasons(out)
        self.assertIn("F2", failed, out)


class TestOneFixturePerEmbeddingCheck(Base):
    def test_e1_health_reads_another_database(self):
        built = self.box()
        snap = self.snapshot()
        stub = self.tmp / "work" / "shared-utils" / "embedding_health.py"
        stub.write_text(EMBED_HEALTH_STUB.replace(
            "FIXTURE_LIVE_DB", repr("/somewhere/else/mission-control.db")), encoding="utf-8")
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap),
                                           "--only", "embeddings"], built["bin"],
                                health_url=self.health_url)
        failed = failing_reasons(out)
        self.assertIn("E1", failed, out)

    def test_e1_a_gemini_key_only_failure_is_not_e1(self):
        # DEC 19 (Trevor's order): a Gemini key failure (here a keyless box whose
        # persona_gemini index FAILs for a missing key) never fails E1; the proof
        # keeps reading the CC SOP truth (cc_db_path + cc_sop leg), not a key.
        built = self.box()
        snap = self.snapshot()
        stub = self.tmp / "work" / "shared-utils" / "embedding_health.py"
        stub.write_text(EMBED_HEALTH_STUB
                        .replace("FIXTURE_LIVE_DB", repr(str(self.tmp / "command-center" / "mission-control.db")))
                        .replace('"overall": "pass"', '"overall": "fail"')
                        .replace('"persona_gemini": {"pass": True, "leg_b_stamp_match": True}',
                                 '"persona_gemini": {"pass": False, "leg_b_stamp_match": True, '
                                 '"errors": ["Index 2 (persona_gemini) leg-a FAIL: GOOGLE_API_KEY / GEMINI_API_KEY not set"]}'),
                        encoding="utf-8")
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap),
                                           "--only", "embeddings"], built["bin"],
                                health_url=self.health_url)
        self.assertNotIn("E1", failing_reasons(out), out)

    def test_e2_a_live_procedure_without_a_vector(self):
        # A vector set can only shrink by losing an id, which is E3's own
        # finding: E2 and E3 both firing here is correct, not a leak.
        rc, out, err, _ = self.verify("embeddings", missing_vector_live=True)
        self.assert_only("embeddings", "E2", rc, out, err, also=("E3",))

    def test_e2_a_second_model_in_the_vectors(self):
        built = self.box()
        snap = self.snapshot()
        conn = sqlite3.connect(str(self.tmp / "command-center" / "mission-control.db"))
        conn.execute("update sop_embeddings set embedding_model='other' where sop_id='sop-1'")
        conn.commit()
        conn.close()
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap),
                                           "--only", "embeddings"], built["bin"],
                                health_url=self.health_url)
        self.assertIn("E2", failing_reasons(out), out)

    def test_e3_a_before_id_missing(self):
        # C6R E3: a before-id whose row is now soft-deleted is excluded (P1
        # owns row loss) -- proven in roundc-c6 suite. To fail E3 alone the
        # row must stay LIVE but vectorless; that also trips E2 (live without
        # vector), so assert E3 present and drop the old not-E2 claim.
        # E2-only isolation lives in test_e2_a_live_procedure_without_a_vector.
        built = self.box()
        snap = self.snapshot()
        conn = sqlite3.connect(str(self.tmp / "command-center" / "mission-control.db"))
        conn.execute("delete from sop_embeddings where sop_id='sop-3'")
        conn.commit()
        conn.close()
        # P1 would see a lost row, but this run asks only about embeddings.
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap),
                                           "--only", "embeddings"], built["bin"],
                                health_url=self.health_url)
        failed = failing_reasons(out)
        self.assertIn("E3", failed, out)

    def test_e4_a_head_with_an_uncovered_memory_path(self):
        self.assert_only("embeddings", "E4",
                         *self.verify("embeddings", memory_uncovered=True)[:3])


class TestContract(Base):
    def test_run_as_root_is_unread_and_exit_2(self):
        # The refusal is the first thing main() does, before any file is read.
        # Patch os.geteuid inside an imported copy so this can be tested on a
        # machine where the tests run as the box user.
        import importlib.util
        spec = importlib.util.spec_from_file_location("cp_root", str(TOOL))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        real = getattr(os, "geteuid", None)
        if real is None:
            self.skipTest("no geteuid on this platform")
        os.geteuid = lambda: 0
        try:
            import contextlib
            import io
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = module.main(["verify", "--before", "/nonexistent"])
        finally:
            os.geteuid = real
        self.assertEqual(rc, 2)
        self.assertEqual(buf.getvalue().strip(),
                         "CONSOLIDATION-PROOF: UNREAD (run as the box user, not root)")

    def test_not_applicable_when_the_interview_is_not_complete(self):
        built = self.box()
        state_path = self.tmp / "work" / ".workforce-build-state.json"
        state = json.loads(state_path.read_text(encoding="utf-8"))
        state["interviewComplete"] = False
        state_path.write_text(json.dumps(state), encoding="utf-8")
        (self.tmp / ".openclaw" / "workspace" / ".workforce-build-state.json").write_text(
            json.dumps(state), encoding="utf-8")
        snap = self.snapshot()
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap),
                                           "--only", "agents"], built["bin"],
                                health_url=self.health_url)
        self.assertEqual(rc, 3, out)
        self.assertIn("NOT APPLICABLE (interview not complete)", last_line(out))

    def test_not_applicable_with_no_departments_tree(self):
        built = self.box()
        snap = self.snapshot()
        data = json.loads(snap.read_text(encoding="utf-8"))
        data["departments_trees"] = []
        snap.write_text(json.dumps(data), encoding="utf-8")
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap),
                                           "--only", "agents"], built["bin"],
                                health_url=self.health_url)
        self.assertEqual(rc, 3, out)
        self.assertIn("NOT APPLICABLE (no departments tree)", last_line(out))

    def test_a_broken_settings_file_makes_the_agent_checks_unread(self):
        built = self.box()
        snap = self.snapshot()
        (self.tmp / ".openclaw" / "openclaw.json").write_text("{broken", encoding="utf-8")
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap),
                                           "--only", "agents"], built["bin"],
                                health_url=self.health_url)
        self.assertEqual(rc, 2, out)
        self.assertIn("A1", unread_reasons(out), out)
        self.assertIn("A7", unread_reasons(out), out)

    def test_a_check_whose_owner_is_not_this_build_is_unread(self):
        built = self.box()
        snap = self.snapshot()
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap),
                                           "--only", "nonsense"], built["bin"],
                                health_url=self.health_url)
        self.assertEqual(rc, 2, out)

    def test_the_four_last_lines_are_exact(self):
        # CONSOLIDATED
        rc, out, err, _ = self.verify("agents")
        self.assertRegex(last_line(out),
                         r"^CONSOLIDATION-PROOF: CONSOLIDATED agents=\d+ expected=\d+ "
                         r"folded=\d+ sops=\S+ files=\d+$")
        # NOT CONSOLIDATED (k reasons), exit 1
        rc, out, err, _ = self.verify("agents", head_name_override="Nope")
        self.assertRegex(last_line(out),
                         r"^CONSOLIDATION-PROOF: NOT CONSOLIDATED \(\d+ reasons\)$")
        self.assertEqual(rc, 1)
        # UNREAD, exit 2
        built = self.box()
        snap = self.snapshot()
        (self.tmp / ".openclaw" / "openclaw.json").write_text("{broken", encoding="utf-8")
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap),
                                           "--only", "agents"], built["bin"],
                                health_url=self.health_url)
        self.assertRegex(last_line(out), r"^CONSOLIDATION-PROOF: UNREAD \(")
        self.assertEqual(rc, 2)

    def test_any_unread_makes_the_whole_verdict_unread(self):
        # one unreadable source, everything else green: UNREAD, never CONSOLIDATED
        rc, out, err, _ = self.verify("agents", receipt_missing=True)
        self.assertEqual(rc, 2, out)

    def test_descriptions_are_ids_and_reason_words_only(self):
        rc, out, err, _ = self.verify("agents", head_name_override="Marketing Boss")
        self.assertNotIn("Marketing Boss", out)  # a name is never printed
        self.assertIn("A7", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
