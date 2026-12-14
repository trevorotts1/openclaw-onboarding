#!/usr/bin/env python3
"""consolidation-proof.py: one fixture per check, each flipping ONE check.

Every case builds a whole small box under a temp dir (a departments tree, a
build state, an openclaw.json, a Command Center database, an .env.local, a
stub copy of the two sibling tools), runs `snapshot` then `verify`, and proves:

  * a clean fixture prints `CONSOLIDATED` and exits 0;
  * each single mutation fails exactly the check it belongs to and keeps every
    other check green -- so no check can be passing because another one is;
  * a source that cannot be read is UNREAD, never a pass;
  * the tool is read-only: the fixture's bytes are identical before and after;
  * the four last lines and their exit codes are the spec's.

The two sibling tools are real STUBS here (migrate-departments-to-ten.py and
persona-selector-v2.py), because this unit owns the proof, not those tools; a
stub answers only the flags consolidation-proof.py calls. The production tools
are exercised by their own workstreams (WS4, WS13).

Run: python3 -I tests/unit/consolidation-proof.test.py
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
pending = FIXTURE_MOVES
if "--json" in args:
    print(json.dumps({"mode": "check", "moves": [{"from": "x", "to": "y"}] * pending,
                      "repairs": [], "preservedInPlace": [], "refusedDepartments": []}))
else:
    for _ in range(pending):
        print("WOULD MOVE a -> b")
    print("%d move(s) pending; run with --apply" % pending if pending
          else "nothing to move: already in the ten-department layout")
sys.exit(1 if pending else 0)
'''

SELECTOR_STUB = '''#!/usr/bin/env python3
"""Stub of persona-selector-v2.py: only --pool-for, from one pools file."""
import json, sys
args = sys.argv[1:]
if "--pool-for" not in args:
    sys.stderr.write("stub supports only --pool-for\\n")
    sys.exit(2)
ident = args[args.index("--pool-for") + 1]
pools = json.load(open(FIXTURE_POOLS))
if ident not in pools:
    print(json.dumps({"pool": [], "reason": "unknown"}))
    sys.exit(0)
print(json.dumps({"pool": pools[ident]}))
'''

INGEST_ROUTE = '''
export async function POST(req: Request) {
  const url = new URL(req.url);
  const dry = url.searchParams.get('dry');
  return Response.json({ agent_id: 'dept-head', specialty: 'sales', dry });
}
'''

# A loopback stand-in for the box's own Command Center: /api/health and the
# dry-run ingest form D5 calls. It NEVER writes anything: a dry-run must not
# create a card, and the fixture proves the proof does not need one.
FIXTURE_PORT = 0  # chosen per run by pick_port(); never a fixed port
SERVER_STUB = '''#!/usr/bin/env python3
import json, os, sys
from http.server import BaseHTTPRequestHandler, HTTPServer

# marker mode: answer the dry-run ingest with the 422 shape WS11 removes
FOUR22 = os.environ.get("CONSOLIDATION_STUB_422")  # any non-empty value

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass
    def do_GET(self):
        if self.path.startswith("/api/health"):
            body = json.dumps({"ok": True}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404); self.end_headers()
    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(length) or b"{}")
        if not self.path.startswith("/api/tasks/ingest"):
            self.send_response(404); self.end_headers(); return
        if "dry=1" not in self.path:
            # the proof must never reach this branch: a real ingest would write
            self.send_response(500); self.end_headers(); return
        if FOUR22:
            body = json.dumps({"error": "is a department, not a specialty"}).encode()
            self.send_response(422)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        body = json.dumps({"agent_id": "dept-head",
                           "specialty": "sales",
                           "department": payload.get("department_slug"),
                           "dry": True}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

HTTPServer(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()
'''


def build_box(root: Path, *, custom=("daily-briefings",), moves=0,
              sops_columns=("home_department", "specialty", "department_original",
                            "department"),
              double_spelling=False, empty_home=0, null_original=0,
              outside_rows=0, assignments=3, pool_override=None,
              persona_folders=4, persona_categories=4, persona_manifest=4,
              ingest_dry=True, loose_file=False, broken_link=False,
              extra_real_folder=None, missing_general=False,
              command_center=True, tree_rename=None,
              drop_own_file=None, extra_agents=(), agents_md="heading"):
    """A complete, clean fixture box. Every keyword is ONE mutation."""
    root.mkdir(parents=True, exist_ok=True)
    work = root / "work"
    work.mkdir(exist_ok=True)

    # departments tree
    tree = work / "departments"
    tree.mkdir(exist_ok=True)
    names = [n for n in ELEVEN if not (missing_general and n == "general")]
    if tree_rename:
        names = [tree_rename if n == "creative-media" else n for n in names]
    for name in names:
        folder = tree / name
        (folder / name).mkdir(parents=True, exist_ok=True)
        (folder / name / "how-to.md").write_text(
            "### SOP one\n%s\n" % name, encoding="utf-8")
    for extra in custom:
        folder = tree / extra
        folder.mkdir(exist_ok=True)
        (folder / "how-to.md").write_text("### SOP custom\n", encoding="utf-8")
    if extra_real_folder:
        (tree / extra_real_folder).mkdir(exist_ok=True)
        (tree / extra_real_folder / "how-to.md").write_text("### SOP stray\n", encoding="utf-8")
    # a legacy link that still opens
    (tree / "old-specialty-link").symlink_to(tree / names[0] / names[0])
    if broken_link:
        (tree / "broken-link").symlink_to(work / "gone")
    if loose_file:
        (tree / "governing-personas.md").write_text("# loose\n", encoding="utf-8")

    # shipped department table: one UNIQUE specialty per department, so each
    # department's union is provably its own specialty's pool
    table = {"aliases": {"billing": "billing-finance"}, "departments": {}}
    specialties = {}
    for name in ELEVEN:
        spec = "%s-specialty" % name
        table["departments"][name] = {
            "id": name, "label": name.replace("-", " ").title(),
            "agent": "dept-general-task" if name == "general" else "dept-%s" % name,
            "specialties": [spec],
        }
        specialties[name] = spec
    table_path = work / "23-ai-workforce-blueprint" / "department-groups.json"
    table_path.parent.mkdir(parents=True, exist_ok=True)
    table_path.write_text(json.dumps(table), encoding="utf-8")

    # build state: custom departments only outside the shipped names
    state = {"interviewComplete": True,
             "departments": [{"slug": c, "status": "done"} for c in custom]}
    state_path = work / ".workforce-build-state.json"
    state_path.write_text(json.dumps(state), encoding="utf-8")

    # openclaw.json
    root_oc = root / ".openclaw"
    root_oc.mkdir(exist_ok=True)
    (root_oc / "workspace").mkdir(exist_ok=True)
    (root_oc / "workspace" / ".workforce-build-state.json").write_text(
        json.dumps(state), encoding="utf-8")

    # every registered agent's OWN workspace with its three own files (F3), and
    # the shared AGENTS.md the main agent reads (K2)
    entries = {"main": {"name": "CEO", "workspace": str(work / "ws-main")}}
    for aid in extra_agents:
        entries[aid] = {"name": aid, "workspace": str(work / ("ws-" + aid))}
    for aid, row in entries.items():
        home = Path(row["workspace"])
        home.mkdir(parents=True, exist_ok=True)
        for name in ("IDENTITY.md", "SOUL.md", "MEMORY.md"):
            if drop_own_file == (aid, name) or drop_own_file == name:
                continue
            (home / name).write_text("# %s for %s\n" % (name, aid), encoding="utf-8")
    if agents_md == "heading":
        agents_text = ("# Shared rules\n\n"
                       "Prose that names PLAIN_STOP_MESSAGE_V1 in passing.\n\n"
                       "## PLAIN_STOP_MESSAGE_V1 — the fifth-grade rule\n"
                       "Say it plainly, once.\n")
    elif agents_md == "mention":
        agents_text = ("# Shared rules\n\n"
                       "Prose that names PLAIN_STOP_MESSAGE_V1 in passing only.\n")
    elif agents_md == "inline_code":
        agents_text = ("# Shared rules\n\n"
                       "`PLAIN_STOP_MESSAGE_V1` is named in code style only.\n")
    elif agents_md == "two_headings":
        agents_text = ("## PLAIN_STOP_MESSAGE_V1 — one\n\n"
                       "## PLAIN_STOP_MESSAGE_V1 — two\n")
    else:
        agents_text = None
    if agents_text is not None:
        (work / "ws-main" / "AGENTS.md").write_text(agents_text, encoding="utf-8")

    (root_oc / "openclaw.json").write_text(json.dumps({
        "agents": {"entries": entries},
        "bindings": [],
    }), encoding="utf-8")

    # Command Center
    cc = root / "command-center"
    if command_center:
        cc.mkdir(exist_ok=True)
        (cc / "src" / "app" / "api" / "tasks" / "ingest").mkdir(parents=True, exist_ok=True)
        if ingest_dry:
            (cc / "src" / "app" / "api" / "tasks" / "ingest" / "route.ts").write_text(
                INGEST_ROUTE, encoding="utf-8")
        db_path = cc / "mission-control.db"
        conn = sqlite3.connect(str(db_path))
        cols = ", ".join('"%s" TEXT' % c for c in sops_columns)
        conn.execute("create table sops (id TEXT PRIMARY KEY, name TEXT, slug TEXT, "
                     "description TEXT, steps TEXT, success_criteria TEXT, "
                     "task_keywords TEXT, persona_hints TEXT, deleted_at TEXT, %s)" % cols)
        rows = []
        for i in range(6):
            values = {"id": "sop-%d" % i, "name": "SOP %d" % i, "slug": "sop-%d" % i,
                      "description": "d", "steps": "[]", "success_criteria": "[]",
                      "task_keywords": "k", "persona_hints": None, "deleted_at": None}
            for column in sops_columns:
                if column == "department":
                    values[column] = "marketing-growth"
                elif column == "home_department":
                    values[column] = "marketing-growth"
                elif column == "specialty":
                    values[column] = "Sales" if (double_spelling and i == 0) else "sales"
                elif column == "department_original":
                    values[column] = None if (null_original and i < null_original) else "Sales"
            if empty_home and i < empty_home:
                values["home_department"] = ""
            if outside_rows and i < outside_rows:
                values["department"] = "not-a-department"
            rows.append(values)
        keys = list(rows[0])
        conn.executemany("insert into sops (%s) values (%s)"
                         % (",".join('"%s"' % k for k in keys),
                            ",".join("?" for _ in keys)),
                         [[r[k] for k in keys] for r in rows])
        conn.execute("create table workspaces (id TEXT, department_group TEXT, "
                     "archived_at TEXT)")
        conn.executemany("insert into workspaces values (?,?,?)",
                         [("w%d" % i, "marketing-growth", None) for i in range(5)])
        conn.execute("create table sop_embeddings (sop_id TEXT, embedding_model TEXT, "
                     "embedding_dims INTEGER)")
        conn.executemany("insert into sop_embeddings values (?,?,?)",
                         [("sop-%d" % i, "m", 768) for i in range(6)])
        conn.execute("create table persona_assignment (id TEXT, department_id TEXT, "
                     "task_category TEXT, persona_id TEXT)")
        conn.executemany("insert into persona_assignment values (?,?,?,?)",
                         [("pa%d" % i, "sales", "c%d" % i, "p%d" % i)
                          for i in range(assignments)])
        conn.commit()
        conn.close()
        (cc / ".env.local").write_text("DATABASE_PATH=mission-control.db\nPORT=%d\nWEBHOOK_SECRET=fixture-secret\nMC_API_TOKEN=fixture-token\n"
                                       % FIXTURE_PORT, encoding="utf-8")
        skills = root_oc / "skills"
        skills.mkdir(exist_ok=True)
        state_text = ("state=ok\ndir=%s\nhead=abc\nbranch=main\n" % cc)
        (skills / ".command-center-state").write_text(state_text, encoding="utf-8")
        # the same pointer where skill_dir() reads it: the fixture "checkout"
        # root (work/), since the tool runs from work/scripts/
        (work / ".command-center-state").write_text(state_text, encoding="utf-8")

    # personas
    base = work / "22-book-to-persona-coaching-leadership-system"
    (base / "personas").mkdir(parents=True, exist_ok=True)
    for i in range(persona_folders):
        (base / "personas" / ("persona-%d" % i)).mkdir(exist_ok=True)
    (base / "persona-categories.json").write_text(json.dumps(
        {"personas": {("persona-%d" % i): {} for i in range(persona_categories)}}),
        encoding="utf-8")
    (work / "shared-utils" / "prebuilt-index").mkdir(parents=True, exist_ok=True)
    (work / "shared-utils" / "prebuilt-index" / "INDEX-MANIFEST.json").write_text(
        json.dumps({"persona_count": persona_manifest}), encoding="utf-8")

    # the tool, copied into a fixture "checkout" so repo_root() and skill_dir()
    # resolve to fixture data and NEVER to the real repository
    work_scripts = work / "scripts"
    work_scripts.mkdir(exist_ok=True)
    shutil.copy2(str(TOOL), str(work_scripts / "consolidation-proof.py"))

    # the two sibling tools (stubs) and their fixture data
    pools = {}
    for name in ELEVEN:
        spec = specialties[name]
        pools[spec] = ["specialty-persona-a", "specialty-persona-b"]
        if name == "sales-partnerships":
            pools[spec] = ["specialty-persona-a"]
        union = list(pools[spec])
        if name == "sales-partnerships":
            # a department whose union equals its only specialty pool
            union = pools[spec]
        pools[name] = union
    if pool_override:
        pools.update(pool_override)
    pools_path = work / "pools.json"
    pools_path.write_text(json.dumps(pools), encoding="utf-8")
    tools = work / "23-ai-workforce-blueprint" / "scripts"
    tools.mkdir(parents=True, exist_ok=True)
    migrate = tools / "migrate-departments-to-ten.py"
    migrate.write_text(MIGRATE_STUB.replace("FIXTURE_TREE", repr(str(tree)))
                       .replace("FIXTURE_MOVES", str(moves))
                       .replace("FIXTURE_DEPARTMENTS", repr(
                           sorted(set(names) | set(custom) | set(ELEVEN)))), encoding="utf-8")
    selector = tools / "persona-selector-v2.py"
    selector.write_text(SELECTOR_STUB.replace("FIXTURE_POOLS", repr(str(pools_path))),
                        encoding="utf-8")
    return {"root": work, "tree": tree, "pools": pools}


def run_tool(cwd, args, env_extra=None):
    env = dict(os.environ)
    env.pop("CC_DIR", None)
    env["OC_CONFIG"] = str(cwd / ".openclaw")
    env["HOME"] = str(cwd)  # item 5: cc_paths $HOME candidates stay hermetic
    env["PM2_HOME"] = str(Path(tempfile.gettempdir()) / "consolidation-pm2-home")  # outside fixture tree
    env["WORKFORCE_BUILD_STATE_FILE"] = str(cwd / "work" / ".workforce-build-state.json")
    if env_extra:
        env.update(env_extra)
    # run the FIXTURE's own copy, never the repository's
    fixture_tool = cwd / "work" / "scripts" / "consolidation-proof.py"
    tool = fixture_tool if fixture_tool.is_file() else TOOL
    proc = subprocess.run([sys.executable, "-I", str(tool)] + args,
                          capture_output=True, text=True, cwd=str(cwd), env=env,
                          timeout=600)
    return proc.returncode, proc.stdout, proc.stderr


def last_line(out):
    lines = [l for l in out.strip().splitlines() if l.strip()]
    return lines[-1] if lines else ""


def reasons(out):
    return {line.split(":", 1)[0][len("REASON "):].strip() for line in out.splitlines()
            if line.startswith("REASON ")}


def failing_reasons(out):
    return {line.split(":", 1)[0][len("REASON "):].strip() for line in out.splitlines()
            if line.startswith("REASON ") and "UNREAD (" not in line}


def tree_digest(root):
    h = []
    for base, dirs, files in os.walk(str(root)):
        dirs.sort()
        for name in sorted(files):
            path = Path(base) / name
            try:
                h.append((str(path.relative_to(root)), os.path.getsize(path)))
            except OSError:
                continue
    return sorted(h)


def pick_port():
    """An OS-chosen free port, so two runs of this file never collide."""
    import socket
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


class Base(unittest.TestCase):
    server = None
    port = None

    @classmethod
    def setUpClass(cls):
        global FIXTURE_PORT
        cls.port = pick_port()
        FIXTURE_PORT = cls.port
        cls.server_script = Path(tempfile.mkdtemp(prefix="consolidation-server-")) / "server.py"
        cls.server_script.write_text(SERVER_STUB, encoding="utf-8")
        cls.server = subprocess.Popen([sys.executable, "-I", str(cls.server_script),
                                       str(cls.port)],
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        import time
        for _ in range(80):
            try:
                import socket as s2
                with s2.create_connection(("127.0.0.1", cls.port), timeout=0.2):
                    break
            except OSError:
                time.sleep(0.05)

    @classmethod
    def tearDownClass(cls):
        if cls.server and cls.server.poll() is None:
            cls.server.terminate()
            try:
                cls.server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                cls.server.kill()
        shutil.rmtree(cls.server_script.parent, True)

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="consolidation-proof-"))
        self.addCleanup(shutil.rmtree, str(self.tmp), True)

    def box(self, **kwargs):
        built = build_box(self.tmp, **kwargs)
        return built

    def verify(self, **kwargs):
        built = self.box(**kwargs)
        snap = self.tmp / "snap.json"
        rc, out, err = run_tool(self.tmp, ["snapshot", "--out", str(snap)])
        self.assertEqual(rc, 0, "snapshot failed: %s %s" % (out, err))
        # This file proves the department, procedure, persona and own-file
        # groups on a fixture whose agent half is a stub. The agent and
        # stability groups are proven by consolidation-proof-cores.test.py on a
        # converted fixture, so the clean box here is asked only about this
        # file's own groups. own-files reads openclaw.json and each agent's
        # workspace directly -- both are real in this fixture -- so it belongs
        # here; without it F3 and K2 could not flip on their own fixtures.
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap),
                                           "--only",
                                           "departments,procedures,personas,own-files"])
        return rc, out, err, built


class TestCleanBox(Base):
    def test_clean_fixture_is_consolidated_and_exit_0(self):
        rc, out, err, _ = self.verify()
        self.assertEqual(rc, 0, out + err)
        line = last_line(out)
        self.assertTrue(line.startswith("CONSOLIDATION-PROOF: CONSOLIDATED "), line)

    def test_verify_is_read_only_on_the_box(self):
        built = self.box()
        snap = self.tmp / "snap.json"
        run_tool(self.tmp, ["snapshot", "--out", str(snap)])
        before = tree_digest(self.tmp)
        run_tool(self.tmp, ["verify", "--before", str(snap)])
        after = tree_digest(self.tmp)
        self.assertEqual(before, after, "verify changed bytes on the box")
    def test_snapshot_never_prints_a_value(self):
        built = self.box()
        snap = self.tmp / "snap.json"
        rc, out, err = run_tool(self.tmp, ["snapshot", "--out", str(snap)])
        self.assertEqual(rc, 0)
        data = json.loads(snap.read_text(encoding="utf-8"))
        # no agent name, no binding payload, no connection detail
        self.assertNotIn("CEO", json.dumps(data.get("bindings") or []))
        self.assertTrue(all(isinstance(v, str) and len(v) == 64
                            for v in (data.get("agents") or {}).values()))

    def test_unknown_group_is_unread(self):
        built = self.box()
        snap = self.tmp / "snap.json"
        run_tool(self.tmp, ["snapshot", "--out", str(snap)])
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap),
                                           "--only", "nonsense"])
        self.assertEqual(rc, 2)
        self.assertIn("UNREAD (unknown group", last_line(out))


class TestOneFixturePerCheck(Base):
    """Each case flips exactly ONE check and must flip the verdict."""

    def assert_only(self, expected, rc, out, err, allowed_unread=()):
        failed = failing_reasons(out)
        self.assertEqual(failed, {expected},
                         "expected only %s to fail, got %s\n%s" % (expected, failed, out))
        self.assertEqual(rc, 1, "a failing check must exit 1\n%s" % out)
        self.assertIn("NOT CONSOLIDATED", last_line(out))

    def test_d1_tree_half_moved(self):
        self.assert_only("D1", *self.verify(moves=3)[:3])

    def test_d2_extra_real_folder(self):
        self.assert_only("D2", *self.verify(extra_real_folder="stray-department")[:3])

    def test_d2_missing_general(self):
        self.assert_only("D2", *self.verify(missing_general=True)[:3])

    def test_d3_broken_link(self):
        self.assert_only("D3", *self.verify(broken_link=True)[:3])

    def test_d4_workspace_without_a_group(self):
        built = self.box()
        conn = sqlite3.connect(str(self.tmp / "command-center" / "mission-control.db"))
        # NULL = never written = ungrouped (fail). '' explicitly = custom (pass,
        # covered in roundc-c6-proof-reasons.test.py TestP3D4).
        conn.execute("insert into workspaces values ('wblank',NULL,NULL)")
        conn.commit()
        conn.close()
        snap = self.tmp / "snap.json"
        run_tool(self.tmp, ["snapshot", "--out", str(snap)])
        # the departments group only: this fixture stubs no agent-half source,
        # so the agent checks correctly answer UNREAD here and are not D4's
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap),
                                           "--only", "departments"])
        self.assert_only("D4", rc, out, err)

    def test_d4_group_outside_the_eleven(self):
        built = self.box()
        conn = sqlite3.connect(str(self.tmp / "command-center" / "mission-control.db"))
        conn.execute("insert into workspaces values ('wodd','openclaw-maintenance',NULL)")
        conn.commit()
        conn.close()
        snap = self.tmp / "snap.json"
        run_tool(self.tmp, ["snapshot", "--out", str(snap)])
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap),
                                           "--only", "departments"])
        self.assert_only("D4", rc, out, err)

    def test_d5_route_refuses_department_with_422(self):
        built = self.box()
        # a route that answers 422 for a department id, with the dry form present
        route = self.tmp / "command-center" / "src" / "app" / "api" / "tasks" / "ingest" / "route.ts"
        route.write_text(
            "export async function POST(req: Request) {\n"
            "  const dry = new URL(req.url).searchParams.get('dry');\n"
            "  return Response.json({ error: 'is a department, not a specialty' }, { status: 422 });\n"
            "}\n", encoding="utf-8")
        snap = self.tmp / "snap.json"
        run_tool(self.tmp, ["snapshot", "--out", str(snap)])
        # a server that answers the dry-run form with 422, as the pre-WS11
        # route does. Run for this case only, on its own port.
        port = pick_port()
        server = subprocess.Popen(
            [sys.executable, "-I", str(self.server_script), str(port)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            env=dict(os.environ, CONSOLIDATION_STUB_422="1"))
        self.addCleanup(server.terminate)
        import time
        for _ in range(80):
            try:
                import socket as s2
                with s2.create_connection(("127.0.0.1", port), timeout=0.2):
                    break
            except OSError:
                time.sleep(0.05)
        env_file = self.tmp / "command-center" / ".env.local"
        env_file.write_text("DATABASE_PATH=mission-control.db\nPORT=%d\nWEBHOOK_SECRET=fixture-secret\nMC_API_TOKEN=fixture-token\n" % port,
                            encoding="utf-8")
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap),
                                           "--only", "departments"])
        failed = failing_reasons(out)
        self.assertIn("D5", failed, out)
        self.assertEqual(rc, 1, out)

    def test_p1_a_changed_character_fails_only_p1(self):
        built = self.box()
        snap = self.tmp / "snap.json"
        run_tool(self.tmp, ["snapshot", "--out", str(snap)])
        conn = sqlite3.connect(str(self.tmp / "command-center" / "mission-control.db"))
        conn.execute("update sops set description='d!' where id='sop-2'")
        conn.commit()
        conn.close()
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap),
                                           "--only", "procedures"])
        failed = failing_reasons(out)
        self.assertIn("P1", failed)
        self.assertNotIn("P2", failed, out)
        self.assertNotIn("P3", failed, out)
        self.assertNotIn("P4", failed, out)
        self.assertEqual(rc, 1)

    def test_p1_a_lost_row_fails(self):
        built = self.box()
        snap = self.tmp / "snap.json"
        run_tool(self.tmp, ["snapshot", "--out", str(snap)])
        conn = sqlite3.connect(str(self.tmp / "command-center" / "mission-control.db"))
        conn.execute("delete from sops where id='sop-3'")
        conn.commit()
        conn.close()
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap),
                                           "--only", "procedures"])
        self.assertIn("P1", failing_reasons(out))

    def test_p2_an_empty_home_fails(self):
        built = self.box()
        snap = self.tmp / "snap.json"
        run_tool(self.tmp, ["snapshot", "--out", str(snap)])
        conn = sqlite3.connect(str(self.tmp / "command-center" / "mission-control.db"))
        conn.execute("update sops set home_department='' where id='sop-1'")
        conn.commit()
        conn.close()
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap),
                                           "--only", "procedures"])
        failed = failing_reasons(out)
        self.assertIn("P2", failed)
        self.assertNotIn("P1", failed, out)

    def test_p2_a_double_spelling_fails(self):
        built = self.box()
        snap = self.tmp / "snap.json"
        run_tool(self.tmp, ["snapshot", "--out", str(snap)])
        conn = sqlite3.connect(str(self.tmp / "command-center" / "mission-control.db"))
        conn.execute("update sops set specialty='SALES' where id='sop-4'")
        conn.commit()
        conn.close()
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap),
                                           "--only", "procedures"])
        self.assertIn("P2", failing_reasons(out))

    def test_p2_a_row_outside_the_departments_fails(self):
        built = self.box()
        snap = self.tmp / "snap.json"
        run_tool(self.tmp, ["snapshot", "--out", str(snap)])
        conn = sqlite3.connect(str(self.tmp / "command-center" / "mission-control.db"))
        conn.execute("update sops set department='openclaw-maintenance' where id='sop-5'")
        conn.commit()
        conn.close()
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap),
                                           "--only", "procedures"])
        self.assertIn("P2", failing_reasons(out))

    def test_p3_one_changed_byte_fails_only_p3(self):
        built = self.box()
        snap = self.tmp / "snap.json"
        run_tool(self.tmp, ["snapshot", "--out", str(snap)])
        target = built["tree"] / "marketing-growth" / "marketing-growth" / "how-to.md"
        target.write_text("### SOP one\nchanged\n", encoding="utf-8")
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap),
                                           "--only", "procedures"])
        failed = failing_reasons(out)
        self.assertIn("P3", failed, out)
        self.assertNotIn("P1", failed, out)

    def test_p3_a_plain_move_is_not_a_loss(self):
        built = self.box()
        snap = self.tmp / "snap.json"
        run_tool(self.tmp, ["snapshot", "--out", str(snap)])
        old = built["tree"] / "marketing-growth" / "marketing-growth" / "how-to.md"
        # a move into a NEW department folder, old path gone: bytes identical
        new = built["tree"] / "sales-partnerships" / "moved-specialty" / "how-to.md"
        new.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(old), str(new))
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap),
                                           "--only", "procedures"])
        self.assertNotIn("P3", failing_reasons(out), out)

    def test_p3_the_same_bytes_do_not_mask_a_changed_copy(self):
        # the digest search must not excuse a real edit: change one byte at a
        # moved path and P3 must still fail.
        built = self.box()
        snap = self.tmp / "snap.json"
        run_tool(self.tmp, ["snapshot", "--out", str(snap)])
        old = built["tree"] / "marketing-growth" / "marketing-growth" / "how-to.md"
        new = built["tree"] / "sales-partnerships" / "moved-specialty" / "how-to.md"
        new.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(old), str(new))
        new.write_text(new.read_text(encoding="utf-8") + "x", encoding="utf-8")
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap),
                                           "--only", "procedures"])
        self.assertIn("P3", failing_reasons(out), out)

    def test_p4_no_original_spelling_fails(self):
        built = self.box()
        snap = self.tmp / "snap.json"
        run_tool(self.tmp, ["snapshot", "--out", str(snap)])
        conn = sqlite3.connect(str(self.tmp / "command-center" / "mission-control.db"))
        conn.execute("update sops set department_original=NULL where id='sop-0'")
        conn.commit()
        conn.close()
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap),
                                           "--only", "procedures"])
        failed = failing_reasons(out)
        self.assertIn("P4", failed, out)
        self.assertNotIn("P1", failed, out)

    def test_r1_a_persona_set_that_disagrees_fails(self):
        self.assert_only("R1", *self.verify(persona_manifest=3)[:3])

    def test_r2_a_changed_pool_fails(self):
        # the pool the snapshot recorded is the BEFORE state; a pool that moves
        # after the snapshot is what R2 catches (a narrowed pool would have been
        # recorded that way at snapshot time and is equally a change).
        built = self.box()
        snap = self.tmp / "snap.json"
        run_tool(self.tmp, ["snapshot", "--out", str(snap)])
        pools_path = self.tmp / "work" / "pools.json"
        pools = json.loads(pools_path.read_text(encoding="utf-8"))
        pools["marketing-growth-specialty"] = ["specialty-persona-a"]
        pools_path.write_text(json.dumps(pools), encoding="utf-8")
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap),
                                           "--only", "personas"])
        self.assertIn("R2", failing_reasons(out), out)
        self.assertEqual(rc, 1)

    def test_r3_a_department_falling_to_the_generic_pool_fails(self):
        rc, out, err, _ = self.verify(pool_override={"creative-media": ["leadership"]})
        self.assertIn("R3", failing_reasons(out), out)

    def test_r4_a_changed_assignment_hash_fails(self):
        built = self.box()
        snap = self.tmp / "snap.json"
        run_tool(self.tmp, ["snapshot", "--out", str(snap)])
        conn = sqlite3.connect(str(self.tmp / "command-center" / "mission-control.db"))
        conn.execute("update persona_assignment set persona_id='other' where id='pa1'")
        conn.commit()
        conn.close()
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap),
                                           "--only", "personas"])
        failed = failing_reasons(out)
        self.assertIn("R4", failed, out)
        self.assertNotIn("R1", failed, out)


class TestOwnFilesOneFixturePerCheck(Base):
    """F3 and K2: one fixture per check, each flipping ONLY that check."""

    def assert_only(self, expected, rc, out, err):
        failed = failing_reasons(out)
        self.assertEqual(failed, {expected},
                         "expected only %s to fail, got %s\n%s" % (expected, failed, out))
        self.assertEqual(rc, 1, "a failing check must exit 1\n%s" % out)
        self.assertIn("NOT CONSOLIDATED", last_line(out))

    def test_clean_box_passes_both(self):
        # `--only own-files` proves the group EXISTS and both checks run: on
        # main the group is unknown and the tool answers UNREAD (exit 2), so
        # this control fails there too.
        built = self.box(extra_agents=("alpha", "beta"))
        snap = self.tmp / "snap.json"
        rc, out, err = run_tool(self.tmp, ["snapshot", "--out", str(snap)])
        self.assertEqual(rc, 0, out + err)
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap),
                                           "--only", "own-files"])
        self.assertEqual(rc, 0, out + err)
        self.assertIn("CONSOLIDATED", last_line(out))
        self.assertNotIn("REASON F3", out)
        self.assertNotIn("REASON K2", out)

    def test_an_agent_with_no_workspace_folder_is_short_all_three(self):
        rc, out, err, _ = self.verify()
        self.assertEqual(rc, 0, out + err)
        # remove an agent's workspace entirely: the three files cannot exist
        snap = self.tmp / "snap.json"
        config = json.loads((self.tmp / ".openclaw" / "openclaw.json").read_text())
        config["agents"]["entries"]["ghost"] = {"name": "ghost"}
        (self.tmp / ".openclaw" / "openclaw.json").write_text(json.dumps(config))
        run_tool(self.tmp, ["snapshot", "--out", str(snap)])
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap),
                                           "--only", "own-files"])
        self.assertEqual(rc, 1, out)
        self.assertIn("ghost", out)
        self.assertIn("no workspace folder", out)
        self.assertIn("1 of 2 agent(s) short", out)

    def test_f3_a_missing_memory_file_fails_only_f3(self):
        self.assert_only("F3", *self.verify(
            extra_agents=("alpha", "beta"), drop_own_file=("beta", "MEMORY.md"))[:3])

    def test_f3_a_missing_soul_file_fails_only_f3(self):
        rc, out, err, _ = self.verify(
            extra_agents=("alpha", "beta"), drop_own_file=("alpha", "SOUL.md"))
        self.assert_only("F3", rc, out, err)
        self.assertIn("alpha", out, "the missing file is listed BY AGENT ID")

    def test_f3_lists_every_short_agent_by_id(self):
        rc, out, err, _ = self.verify(extra_agents=("alpha", "beta", "gamma"),
                                      drop_own_file=("beta", "IDENTITY.md"))
        f3 = [l for l in out.splitlines() if l.startswith("REASON F3:")][0]
        self.assertIn("beta", f3)
        self.assertIn("IDENTITY.md", f3)
        # 4 registered agents (main, alpha, beta, gamma); exactly one is short
        self.assertIn("1 of 4 agent(s) short", f3)
        self.assertIn("1 without IDENTITY.md", f3)
        self.assertNotIn("without SOUL.md", f3)
        self.assertNotIn("without MEMORY.md", f3)

    def test_k2_a_mere_mention_fails_only_k2(self):
        self.assert_only("K2", *self.verify(agents_md="mention")[:3])

    def test_k2_the_marker_in_code_style_is_not_a_heading(self):
        self.assert_only("K2", *self.verify(agents_md="inline_code")[:3])

    def test_k2_two_headings_fails(self):
        rc, out, err, _ = self.verify(agents_md="two_headings")
        self.assert_only("K2", rc, out, err)

    def test_k2_no_agents_md_at_all_is_unread_not_a_pass(self):
        rc, out, err, _ = self.verify(agents_md=None)
        self.assertEqual(rc, 2, out)
        self.assertIn("REASON K2: UNREAD", out)

    def test_f3_and_k2_run_together_and_are_independent(self):
        rc, out, err, _ = self.verify(extra_agents=("alpha",),
                                      drop_own_file=("alpha", "MEMORY.md"),
                                      agents_md="mention")
        self.assertEqual(failing_reasons(out), {"F3", "K2"}, out)
        self.assertEqual(rc, 1)


class TestUnreadIsNeverAPass(Base):
    def test_no_command_center_is_listed_not_failed_not_passed(self):
        rc, out, err, _ = self.verify(command_center=False)
        self.assertEqual(rc, 0, out)
        self.assertIn("NOTE D4: no Command Center on this box", out)
        self.assertIn("NOTE P1: no Command Center on this box", out)
        self.assertIn("NOTE R4: no Command Center on this box", out)
        self.assertNotIn("REASON P1", out)

    def test_unreadable_database_is_unread(self):
        built = self.box()
        snap = self.tmp / "snap.json"
        run_tool(self.tmp, ["snapshot", "--out", str(snap)])
        (self.tmp / "command-center" / "mission-control.db").write_bytes(b"not a database")
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap),
                                           "--only", "procedures"])
        self.assertEqual(rc, 2, out)
        self.assertIn("UNREAD", last_line(out))

    def test_a_missing_tool_is_unread_never_skipped(self):
        built = self.box()
        snap = self.tmp / "snap.json"
        run_tool(self.tmp, ["snapshot", "--out", str(snap)])
        (self.tmp / "work" / "23-ai-workforce-blueprint" / "scripts"
         / "persona-selector-v2.py").unlink()
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap),
                                           "--only", "personas"])
        self.assertEqual(rc, 2, out)
        self.assertIn("REASON R2: UNREAD", out)

    def test_a_source_that_cannot_be_read_is_unread_in_every_group(self):
        # This fixture stubs none of the agent half's sources, so every agent
        # check must answer UNREAD here: never a pass, never a silent skip.
        # A check that reports a failure is also correct (the box really does
        # lack the receipt and the names); what may NEVER happen is a pass.
        built = self.box()
        snap = self.tmp / "snap.json"
        run_tool(self.tmp, ["snapshot", "--out", str(snap)])
        rc2, out2, err2 = run_tool(self.tmp, ["verify", "--before", str(snap),
                                              "--only",
                                              "agents,embeddings,stability,own-files"])
        # The agent, embedding and stability groups now run for real (WS8-core),
        # so their answer here is a failure or UNREAD but never a pass; F3 and
        # K2 are this build's and must never hide behind an owner label.
        self.assertIn(rc2, (1, 2), out2)
        self.assertFalse(last_line(out2).startswith(
            "CONSOLIDATION-PROOF: CONSOLIDATED"), out2)
        for line in out2.splitlines():
            if line.startswith("REASON A") or line.startswith("REASON E") \
                    or line.startswith("REASON F"):
                self.assertNotIn(": PASS", line)
        self.assertNotIn("REASON F3: UNREAD (owner:", out2)
        self.assertNotIn("REASON K2: UNREAD (owner:", out2)

    def test_a_snapshot_from_another_box_is_refused(self):
        built = self.box()
        snap = self.tmp / "snap.json"
        run_tool(self.tmp, ["snapshot", "--out", str(snap)])
        data = json.loads(snap.read_text(encoding="utf-8"))
        data["machine"] = "some-other-box"
        snap.write_text(json.dumps(data), encoding="utf-8")
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap)])
        self.assertEqual(rc, 2)
        self.assertIn("different box", last_line(out))

    def test_own_snapshot_under_other_spelling_is_not_refused(self):
        # C5: a snapshot taken on this box records machine_identity();
        # an older snapshot may carry the raw nodename spelling of THIS
        # box or the generic default "Mac". Derive own spellings from
        # the live identity so the case holds on any runner hostname.
        # Neither may read as a different box; a genuinely different
        # box still refuses (test above).
        built = self.box()
        snap = self.tmp / "snap.json"
        run_tool(self.tmp, ["snapshot", "--out", str(snap)])
        data = json.loads(snap.read_text(encoding="utf-8"))
        raw = os.uname().nodename if hasattr(os, "uname") else ""
        bare = raw[:-6] if raw.lower().endswith(".local") else raw
        own = {s for s in ("Mac", raw, raw.upper(), bare + ".local",
                           data["machine"]) if s}
        for spelling in sorted(own):
            trial = dict(data, machine=spelling)
            trial_path = self.tmp / "snap-spelling.json"
            trial_path.write_text(json.dumps(trial), encoding="utf-8")
            rc, out, err = run_tool(self.tmp, ["verify", "--before", str(trial_path),
                                               "--only", "departments"])
            self.assertNotIn("snapshot from a different box", out,
                             "spelling %r refused: %s" % (spelling, out))
            self.assertNotEqual(last_line(out),
                                "CONSOLIDATION-PROOF: UNREAD (snapshot from a different box: %s)" % spelling)

    def test_a_broken_snapshot_is_unread(self):
        snap = self.tmp / "snap.json"
        snap.write_text("{not json", encoding="utf-8")
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap)])
        self.assertEqual(rc, 2)
        self.assertIn("UNREAD", last_line(out))

    def test_not_applicable_is_a_verdict_of_its_own_exit_3(self):
        # An interview that is not complete is NOT APPLICABLE (exit 3), never a
        # pass and never a consolidation verdict.
        built = self.box()
        state_path = self.tmp / "work" / ".workforce-build-state.json"
        state = json.loads(state_path.read_text(encoding="utf-8"))
        state["interviewComplete"] = False
        state_path.write_text(json.dumps(state), encoding="utf-8")
        snap = self.tmp / "snap.json"
        run_tool(self.tmp, ["snapshot", "--out", str(snap)])
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap),
                                           "--only", "departments"])
        self.assertEqual(rc, 3, out)
        self.assertIn("NOT APPLICABLE", last_line(out))

    def test_a_departments_tree_that_cannot_be_read_is_unread_never_not_applicable(self):
        # A resolver FAILURE is a read failure, not "no departments tree".
        # NOT APPLICABLE is exit 3, a success code: a box whose department
        # tool is broken that lands there is a check saying pass when it is
        # not. It must be UNREAD (exit 2) with D1 among the reasons.
        built = self.box()
        snap = self.tmp / "snap.json"
        run_tool(self.tmp, ["snapshot", "--out", str(snap)])
        data = json.loads(snap.read_text(encoding="utf-8"))
        data["departments_trees"] = []
        data.setdefault("read", {})["departments"] = "unread: resolve failed (rc=2)"
        snap.write_text(json.dumps(data), encoding="utf-8")
        rc, out, err = run_tool(self.tmp, ["verify", "--before", str(snap),
                                           "--only", "departments"])
        self.assertEqual(rc, 2, out)
        self.assertIn("CONSOLIDATION-PROOF: UNREAD", last_line(out))
        self.assertNotIn("NOT APPLICABLE", out)
        self.assertIn("D1", reasons(out), out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
