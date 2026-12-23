#!/usr/bin/env python3
"""CORE-09 + Dec 8 WS1: the core company converter on throwaway boxes.

Prove line (7D.3, CORE-09)::

    TMPDIR=<lane>/tmp HOME=<lane>/tmp python3 -I test_wfc_core09_convert.py

Nothing live is read and nothing outside the temporary tree is written.
Every ``openclaw`` call goes to a fake on ``PATH`` inside this test folder; no
real gateway and no box is ever contacted.

Cases (the WS1 converter-safety set; c4 and c5 belong to the converter core):

  c1  a settings file with a trailing comma: every mode exits 2 ``refused``
      with the file bytes unchanged.
  c2  after ``--apply --phase convert`` every section other than ``agents`` and
      ``bindings`` is unchanged and the top-level key order is unchanged.
  c3  the before copy survives a killed-and-resumed run unchanged.
  c6  a session list with 100 old rows does not block; an agent active 5
      minutes ago is deferred alone, and every other agent still folds.
  c7  the Command Center is found through ``.command-center-state``, and a
      state ``head=`` that is not an ancestor of the checkout refuses nothing
      (the marker is simply not credited from that checkout).
  c8  ``openclaw`` missing gives ``refused``, never a pass.
  c9  rollback after convert restores every entry (model included), every
      binding ``agentId`` and every job owner exactly, and proves it against the
      gateway's own list.
  c10 memory hashes are identical before and after.
  c11 the binding count before equals the binding count after.
  c12 a job that cannot be re-pointed leaves that one agent registered with its
      job intact and its connections put back, reason ``scheduled job not
      moved``; every other agent is still folded.
  c13 a second convert never rebuilds a live head (a heartbeat and a description
      set since the first conversion survive) and never records a head twice.
  c14 a kill between the delete and the ``done`` flush still leaves the agent
      restorable: the resume proves the row and undo brings the entry back.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
# make_cc_db / make_agent_folder are imported lazily in copy_tree:
# test_core_ceo_routing and test_r1_retired_folders import build_tree from
# this module, so top-level imports here would be circular.
CONVERTER = HERE / "core-company-convert.py"

SHIP_SPECIALTIES = ("graphics", "video", "audio", "email-marketing", "social-media",
                    "bookkeeping", "billing-finance", "compliance", "outreach",
                    "crm", "support-desk", "automation", "web-development",
                    "research", "scheduling", "quality-audit", "bugs", "sales",
                    "marketing", "funnels")

# A fake gateway: reads and edits the temp box's own files exactly as the
# December 6 plan says the real one does (delete removes the entry, its
# bindings and its jobs; files stay). Its job list lives in JOBS_FILE so the
# cron edit command and cron list --json stay consistent.
STUB = r'''#!%(python)s
import json, os, sys, time
ROOT = os.environ["STUB_BOX"]
CFG = os.path.join(ROOT, "openclaw.json")
JOBS = os.environ.get("STUB_JOBS") or ""
FAIL_EDIT = set(filter(None, (os.environ.get("STUB_FAIL_EDIT") or "").split(",")))
FAIL_DELETE = set(filter(None, (os.environ.get("STUB_FAIL_DELETE") or "").split(",")))

def load(path):
    with open(path) as h:
        return json.load(h)

def save(path, value):
    tmp = path + ".tmp"
    with open(tmp, "w") as h:
        json.dump(value, h, indent=2)
    os.replace(tmp, path)

args = sys.argv[1:]
NO_DELETE = os.environ.get("STUB_NO_DELETE") == "1"
if args[:2] == ["gateway", "call"] and len(args) >= 3 and args[2] == "--help":
    # The real build (OpenClaw 2026.12.5) prints usage only: no method names,
    # while still offering `openclaw agents delete` (handled below).
    print("Usage: openclaw gateway call [options] <method>")
    raise SystemExit(0)
if args[:2] == ["gateway", "call"] and len(args) >= 3:
    method = args[2]
    if method == "health":
        print("{'ok': true}")
        raise SystemExit(0)
    if method == "agents.delete" and NO_DELETE:
        print(json.dumps({"ok": False, "error": {
            "type": "gateway_request_error", "code": "INVALID_REQUEST",
            "message": "unknown method: agents.delete", "retryable": False}}))
        raise SystemExit(1)
    if method == "agents.delete":
        params = json.loads(args[args.index("--params") + 1])
        if not isinstance(params, dict) or "agentId" not in params:
            print("Gateway call failed: invalid agents.delete params: must have required property 'agentId'")
            raise SystemExit(1)
        cfg = load(CFG)
        entries = (cfg.get("agents") or {}).get("entries") or {}
        # The real schema is {agentId: NonEmptyString, deleteFiles?: bool}.
        # A caller sending {"id": ...} gets invalid params, exactly like the
        # live gateway. Never fall back to "id": that masked a real defect.
        agent = params.get("agentId")
        if not agent:
            print("invalid params: agentId required")
            raise SystemExit(1)
        if agent in FAIL_DELETE:
            print("delete refused")
            raise SystemExit(1)
        if agent not in entries:
            print("not found")
            raise SystemExit(1)
        del entries[agent]
        cfg["bindings"] = [b for b in (cfg.get("bindings") or [])
                           if str(b.get("agentId") or "") != agent]
        save(CFG, cfg)
        if JOBS and os.path.isfile(JOBS):
            jobs = load(JOBS)
            jobs = [j for j in jobs if str(j.get("agent") or j.get("agentId") or "") != agent]
            save(JOBS, jobs)
        print("deleted")
        raise SystemExit(0)
if args[:2] == ["agents", "delete"] and "--help" in args:
    print("usage: openclaw agents delete [options] <id>\\n  --force  --json")
    raise SystemExit(0)
if args[:2] == ["agents", "delete"] and len(args) >= 3:
    agent = args[2]
    cfg = load(CFG)
    entries = (cfg.get("agents") or {}).get("entries") or {}
    if agent not in entries:
        print("no such agent")
        raise SystemExit(1)
    del entries[agent]
    cfg["bindings"] = [b for b in (cfg.get("bindings") or [])
                       if str(b.get("agentId") or "") != agent]
    save(CFG, cfg)
    if JOBS and os.path.isfile(JOBS):
        jobs = load(JOBS)
        jobs = [j for j in jobs if str(j.get("agent") or j.get("agentId") or "") != agent]
        save(JOBS, jobs)
    print(json.dumps({"ok": True, "agentId": agent}))
    raise SystemExit(0)
if args[:2] == ["agents", "list"]:
    cfg = load(CFG)
    rows = [dict(v, id=k) for k, v in ((cfg.get("agents") or {}).get("entries") or {}).items()]
    print(json.dumps({"agents": rows}))
    raise SystemExit(0)
if args[:2] == ["sessions", "list"]:
    print(os.environ.get("STUB_SESSIONS") or "[]")
    raise SystemExit(0)
if args[:2] == ["cron", "edit"] and len(args) >= 3 and args[2] == "--help":
    print("usage: openclaw cron edit <id> --agent <agentId> [--cron ...]")
    raise SystemExit(0)
if args[:2] == ["cron", "list"] and "--help" in args:
    print("usage: openclaw cron list --json --all")
    raise SystemExit(0)
if args[:2] == ["cron", "list"]:
    if not JOBS or not os.path.isfile(JOBS):
        print("no jobs file")
        raise SystemExit(2)
    jobs = load(JOBS)
    print(json.dumps({"jobs": jobs, "hasMore": False, "nextOffset": None}))
    raise SystemExit(0)
if args[:2] == ["cron", "edit"] and len(args) >= 3:
    job_id = args[2]
    if job_id in FAIL_EDIT:
        print("edit rejected")
        raise SystemExit(1)
    if "--agent" not in args:
        print("no agent flag")
        raise SystemExit(2)
    head = args[args.index("--agent") + 1]
    jobs = load(JOBS)
    for job in jobs:
        if str(job.get("id") or job.get("name")) == job_id:
            job["agent"] = head
            save(JOBS, jobs)
            print("edited")
            raise SystemExit(0)
    print("job not found")
    raise SystemExit(1)
print("unsupported")
raise SystemExit(2)
'''


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2), encoding="utf-8")


def sha_tree(root):
    out = {}
    root = Path(root)
    for path in sorted(root.rglob("*")):
        if path.is_file() and not path.is_symlink():
            out[str(path.relative_to(root))] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


def key_order(path):
    raw = Path(path).read_text(encoding="utf-8")
    value = json.loads(raw)
    return list(value.keys())


def roster_kept():
    """The ids kept by name for one release (A1: they survive every fold)."""
    return ("dept-presentations", "dept-podcast", "dept-master-orchestrator")


def build_tree(root, stub_dir):
    """A 24-agent box in the ten-department layout, with bindings and jobs."""
    root = Path(root)
    depts = root / "workspace" / "departments"
    agents = root / "agents"
    entries = {
        "main": {"name": "CEO", "tools": {"sessions": {"visibility": "all"},
                                          "agentToAgent": True},
                 "subagents": {"allowAgents": ["*"]}},
        "dept-rescue-rangers": {"name": "Rescue Rangers"},
        "buzz": {"name": "Buzz"},
        "dept-graphics": {"name": "dept-graphics", "model": "client-choice"},
        "dept-presentations": {"name": "dept-presentations"},
        "dept-podcast": {"name": "dept-podcast"},
        "dept-master-orchestrator": {"name": "dept-master-orchestrator"},
        "dept-zebra": {"name": "not a shipped id"},  # a client's own dept- agent
    }
    for specialty in SHIP_SPECIALTIES:
        entries["dept-%s" % specialty] = {"name": specialty}
    bindings = [{"agentId": "main", "match": {"channel": "telegram"}}]
    for index, specialty in enumerate(SHIP_SPECIALTIES):
        count = 70 if specialty == "graphics" else 1
        for n in range(count):
            bindings.append({"agentId": "dept-%s" % specialty,
                             "match": {"channel": "buzz", "peer": {"id": "%d-%d" % (index, n)}}})
    bindings.append({"agentId": "buzz", "match": {"channel": "buzz", "peer": {"id": "buzz"}}})
    jobs = [
        {"id": "rr1", "name": "rr-repair-desk-nightly", "agent": "dept-rescue-rangers"},
        {"id": "rr2", "name": "rr-check-morning", "agent": "dept-rescue-rangers"},
        {"id": "j1", "name": "client-daily-digest", "agent": "dept-video"},
        {"id": "j2", "name": "client-weekly", "agent": "dept-marketing"},
    ]
    cfg = {"channels": {"telegram": {"enabled": True}},
           "plugins": {"p": 1},
           "models": {"m": 1},
           "agents": {"entries": entries, "ownership": "explicit"},
           "bindings": bindings,
           "cron": {"jobs": []},
           "extra": {"keep": "me"}}
    write_json(root / "openclaw.json", cfg)
    write_json(Path(stub_dir) / "jobs.json", jobs)
    for dept_id in ("creative-media", "customer-success", "finance-legal",
                    "leadership-planning", "marketing-growth", "operations-delivery",
                    "personal-assistance", "quality-reliability",
                    "sales-partnerships", "technology-automation", "general"):
        folder = depts / dept_id
        folder.mkdir(parents=True, exist_ok=True)
        (folder / ".department-container").write_text("", encoding="utf-8")
    for dept_id, specs in (
            ("creative-media", ("graphics", "video", "audio", "presentations", "podcast")),
            ("marketing-growth", ("marketing", "communications", "social-media",
                                  "paid-advertisement")),
            ("finance-legal", ("billing-finance", "legal")),
            ("sales-partnerships", ("sales",)),
            ("technology-automation", ("web-development", "funnels", "crm")),
            ("quality-reliability", ("bugs", "quality-control"))):
        for specialty in specs:
            folder = depts / dept_id / specialty
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "MEMORY.md").write_text("# %s memory\n" % specialty, encoding="utf-8")
            (folder / "memory").mkdir(exist_ok=True)
            (folder / "memory" / "note.md").write_text("%s note\n" % specialty,
                                                       encoding="utf-8")
    (depts / "operations-delivery" / "general-task").mkdir(parents=True, exist_ok=True)
    desk = depts / "quality-reliability" / "rescue-rangers"
    (desk / "repair-desk").mkdir(parents=True, exist_ok=True)
    (desk / "repair-desk" / "SOUL.md").write_text("Repair Desk\n", encoding="utf-8")
    (desk / "MEMORY.md").write_text("desk memory\n", encoding="utf-8")
    for agent_id in ("main", "dept-rescue-rangers"):
        folder = agents / agent_id
        folder.mkdir(parents=True, exist_ok=True)
        for name in ("AGENTS.md", "TOOLS.md", "USER.md"):
            (folder / name).write_text("shared %s\n" % name, encoding="utf-8")
    cc = root.parent / "command-center"
    (cc / "src" / "lib" / "routing").mkdir(parents=True, exist_ok=True)
    (cc / "src" / "lib" / "routing" / "executor-runtime.ts").write_text(
        "export const DEPARTMENT_HEAD_FALLBACK = 'core-v1';\n", encoding="utf-8")
    (root / "skills").mkdir(parents=True, exist_ok=True)
    (root / "skills" / ".command-center-state").write_text(
        "state=current\ndir=%s\nhead=%s\n" % (cc, "0" * 40), encoding="utf-8")
    state = {
        "interviewComplete": True, "status": "complete", "finalized": True,
        "completionVerification": {"verdict": "complete", "checkedAt": "2026-12-01T00:00:00Z"},
        "companySlug": "acme", "companyRoot": str(root.parent / "zhc" / "acme"),
        "commandCenterRoot": str(cc),
    }
    write_json(root / "workspace" / ".workforce-build-state.json", state)
    stub = Path(stub_dir) / "openclaw"
    stub.write_text(STUB % {"python": sys.executable}, encoding="utf-8")
    stub.chmod(0o755)
    # Delivered boxes carry scripts/oc-sqlite-store-cap.py; stub proves cover.
    cap = root / "scripts" / "oc-sqlite-store-cap.py"
    cap.parent.mkdir(parents=True, exist_ok=True)
    cap.write_text("import sys; sys.exit(0)\n", encoding="utf-8")
    # A real converted box carries shaped folders for every specialty agent
    # and a Command Center board its conversion reconciles; direct
    # build_tree boxes (k6/k7, a20, canary bases) need the same completion
    # copy_tree/fresh already do, or prove fails conditions 3/5/9.
    from test_core_ceo_routing import make_cc_db
    from test_r1_retired_folders import make_agent_folder
    make_cc_db(root)
    for aid in entries:
        if aid.startswith("dept-") and aid not in (
                "dept-rescue-rangers", "dept-presentations", "dept-podcast",
                "dept-master-orchestrator"):
            make_agent_folder(root, aid)
    return root


class Converter(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="core-convert-test-"))
        cls.stub = cls.tmp / "bin"
        cls.stub.mkdir()
        cls.base = build_tree(cls.tmp / "base" / ".openclaw", cls.stub)

    def setUp(self):
        # jobs.json is shared by every copied tree; start each test from the
        # one canonical list so no test inherits another's job move.
        write_json(self.stub / "jobs.json", self.canonical_jobs())

    def canonical_jobs(self):
        return [
            {"id": "rr1", "name": "rr-repair-desk-nightly", "agent": "dept-rescue-rangers"},
            {"id": "rr2", "name": "rr-check-morning", "agent": "dept-rescue-rangers"},
            {"id": "j1", "name": "client-daily-digest", "agent": "dept-video"},
            {"id": "j2", "name": "client-weekly", "agent": "dept-marketing"},
        ]

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def copy_tree(self, name):
        # ponytail: unique dst per call — two c15 tests share the "c15" name and
        # collided on re-run (FileExistsError in wfc-consolidation-guard).
        dst = self.tmp / name / ".openclaw"
        if dst.exists():
            dst = self.tmp / (name + "-" + uuid.uuid4().hex[:8]) / ".openclaw"
        shutil.copytree(self.base, dst)
        # A real converted box carries shaped folders for every agent and a
        # Command Center board its conversion reconciles; without them the
        # proof fails conditions 3/5/9 and no run may say consolidated.
        from test_core_ceo_routing import make_cc_db
        from test_r1_retired_folders import make_agent_folder
        make_cc_db(dst)
        try:
            entries = json.loads((dst / "openclaw.json").read_text())["agents"]["entries"]
        except Exception:  # noqa: BLE001 - c1's broken settings refuse every mode anyway
            entries = {}
        for aid in entries:
            if aid.startswith("dept-") and aid not in (
                    "dept-rescue-rangers", "dept-presentations", "dept-podcast",
                    "dept-master-orchestrator"):
                make_agent_folder(dst, aid)
        return dst

    def run_conv(self, root, *args, sessions=None, fail_edit=None, no_stub=False,
                 fail_delete=None):
        env = dict(os.environ)
        env["HOME"] = str(Path(root).parent)
        if not no_stub:
            env["PATH"] = str(self.stub) + os.pathsep + env.get("PATH", "")
        else:
            env["PATH"] = "/usr/bin:/bin"
        env["STUB_BOX"] = str(root)
        env["STUB_JOBS"] = str(self.stub / "jobs.json")
        if sessions is not None:
            env["STUB_SESSIONS"] = json.dumps(sessions)
        if fail_edit:
            env["STUB_FAIL_EDIT"] = ",".join(fail_edit)
        if fail_delete:
            env["STUB_FAIL_DELETE"] = ",".join(fail_delete)
            # Keep the gateway-delete poll from burning the full budget.
            env["OC_CONVERT_DELETE_POLL_SECONDS"] = "1"
        argv = [sys.executable, "-I", str(CONVERTER), "--root", str(root), *args]
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=180, env=env)
        return proc

    def entries(self, root):
        return json.loads((Path(root) / "openclaw.json").read_text())["agents"]["entries"]

    def bindings(self, root):
        return json.loads((Path(root) / "openclaw.json").read_text())["bindings"]

    def jobs(self, root=None):
        return json.loads((self.stub / "jobs.json").read_text())

    def set_jobs(self, jobs):
        write_json(self.stub / "jobs.json", jobs)

    def last_status(self, proc):
        lines = [l for l in proc.stdout.splitlines() if l.startswith("core-convert: STATUS=")]
        self.assertTrue(lines, proc.stdout + proc.stderr)
        return lines[-1]

    # ── c1 ──────────────────────────────────────────────────────────────────
    def test_c1_trailing_comma_refused_every_mode_bytes_unchanged(self):
        root = self.copy_tree("c1")
        cfg_path = root / "openclaw.json"
        text = cfg_path.read_text(encoding="utf-8")
        cfg_path.write_text(text.replace('"extra": {', '"extra": {"x": 1,},', 1),
                            encoding="utf-8")
        before = cfg_path.read_bytes()
        for args in ([], ["--check"], ["--apply", "--phase", "convert"],
                     ["--apply", "--phase", "add"], ["--apply", "--phase", "retire"],
                     ["--status", "--json"]):
            proc = self.run_conv(root, *args)
            if args == ["--status", "--json"]:
                self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            else:
                self.assertEqual(proc.returncode, 2, "%s: %s" % (args, proc.stdout))
            self.assertEqual(cfg_path.read_bytes(), before, args)
            if args != ["--status", "--json"]:
                self.assertIn("STATUS=refused", proc.stdout, args)

    # ── c2 ──────────────────────────────────────────────────────────────────
    def test_c2_convert_keeps_other_sections_and_key_order(self):
        root = self.copy_tree("c2")
        order_before = key_order(root / "openclaw.json")
        cfg_before = json.loads((root / "openclaw.json").read_text())
        proc = self.run_conv(root, "--apply", "--phase", "convert")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        cfg_after = json.loads((root / "openclaw.json").read_text())
        # WS1 item 9: key order preserved as loaded. A top-level section
        # _ensure_ceo CREATES (WS1-b: root `tools`) is appended and nothing
        # else moves; no before-key is reordered or lost.
        order_after = key_order(root / "openclaw.json")
        self.assertEqual([k for k in order_after if k in order_before], order_before,
                         "top-level key order changed")
        self.assertEqual(sorted(set(order_after) - set(order_before)), ["tools"],
                         "a top-level section other than tools was created")
        for key in cfg_before:
            if key in ("agents", "bindings"):
                continue
            if key == "tools":
                # WS1-b / addendum A27: _ensure_ceo extends ROOT tools with
                # sessions.visibility and agentToAgent {enabled, allow}. The
                # proof of what may change there is _ceo_tools_only, asserted
                # on its own below; every other tools key is unchanged.
                before_tools = dict(cfg_before.get("tools") or {})
                after_tools = dict(cfg_after.get("tools") or {})
                for tool_key in set(before_tools) | set(after_tools):
                    if tool_key in ("sessions", "agentToAgent"):
                        continue
                    self.assertEqual(after_tools.get(tool_key), before_tools.get(tool_key),
                                     "tools.%s" % tool_key)
                import importlib.util as _ilu
                _spec = _ilu.spec_from_file_location("cc_c2", str(CONVERTER))
                _cc = _ilu.module_from_spec(_spec)
                _spec.loader.exec_module(_cc)
                self.assertTrue(_cc._ceo_tools_only(cfg_before, cfg_after),
                                "tools changed beyond the CEO extension")
                continue
            self.assertEqual(cfg_after.get(key), cfg_before[key], key)

    # ── c3 ──────────────────────────────────────────────────────────────────
    def test_c3_before_copy_survives_kill_and_resume(self):
        root = self.copy_tree("c3")
        self.set_jobs(self.jobs())
        proc = self.run_conv(root, "--apply", "--phase", "convert")
        self.assertIn(proc.returncode, (0,), proc.stdout + proc.stderr)
        receipt_path = root / "workspace" / ".core-company-convert.receipt.json"
        receipt = json.loads(receipt_path.read_text())
        # Spec Part 3 WS1 item 9: the byte copy is
        # .core-company-convert.receipt.config.before.json
        first_before = (root / "workspace"
                        / ".core-company-convert.receipt.config.before.json")
        self.assertTrue(first_before.is_file())
        first_bytes = first_before.read_bytes()
        first_sha = hashlib.sha256(first_bytes).hexdigest()
        self.assertEqual(receipt.get("config_sha256_before"), first_sha)
        # A resumed run (receipt says unfinished) must not overwrite the copy.
        receipt["completed"] = False
        write_json(receipt_path, receipt)
        self.run_conv(root, "--apply", "--phase", "convert")
        self.assertEqual(first_before.read_bytes(), first_bytes)
        self.assertEqual(hashlib.sha256(first_before.read_bytes()).hexdigest(), first_sha)

    # ── c6 ──────────────────────────────────────────────────────────────────
    def test_c6_old_sessions_do_not_block_and_busy_agent_defers_alone(self):
        root = self.copy_tree("c6")
        import datetime
        import time as _time
        now_s = _time.time()
        busy = datetime.datetime.fromtimestamp(now_s - 5 * 60,
                                               datetime.timezone.utc).isoformat().replace("+00:00", "Z")
        old = (datetime.datetime.fromtimestamp(now_s - 30 * 86400,
                                              datetime.timezone.utc).isoformat()
               .replace("+00:00", "Z"))
        sessions = [{"agentId": "main", "updatedAt": old} for _ in range(100)]
        sessions.append({"agentId": "dept-video", "updatedAt": busy})
        proc = self.run_conv(root, "--apply", "--phase", "convert", sessions=sessions)
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
        entries = self.entries(root)
        self.assertIn("dept-video", entries, "the busy agent stays registered")
        self.assertNotIn("dept-marketing", entries, "every other agent folds")
        self.assertNotIn("dept-sales", entries)
        receipt = json.loads((root / "workspace" / ".core-company-convert.receipt.json")
                             .read_text())
        self.assertIn("dept-video", receipt.get("pending") or {})
        self.assertEqual(self.last_status(proc).split()[1], "STATUS=retire-pending")

    # ── c7 ──────────────────────────────────────────────────────────────────
    def test_c7_command_center_found_through_state_file(self):
        root = self.copy_tree("c7")
        cc = Path(json.loads((root / "workspace" / ".workforce-build-state.json")
                             .read_text())["commandCenterRoot"])
        # Move the checkout so only the state file names it.
        moved = Path(root).parent / "moved-cc"
        shutil.move(str(cc), str(moved))
        (root / "skills" / ".command-center-state").write_text(
            "state=current\ndir=%s\n" % moved, encoding="utf-8")
        state_path = root / "workspace" / ".workforce-build-state.json"
        state = json.loads(state_path.read_text())
        state.pop("commandCenterRoot", None)
        write_json(state_path, state)
        proc = self.run_conv(root, "--status", "--json")
        self.assertIn(proc.returncode, (0, 1, 3), proc.stdout + proc.stderr)
        sys.path.insert(0, str(HERE))
        import importlib.util
        spec = importlib.util.spec_from_file_location("cc7", str(CONVERTER))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        box = module.Box(root)
        ok, detail = module._proof_cc_marker(box, json.loads(state_path.read_text()))
        self.assertTrue(ok, detail)

    # ── c8 ──────────────────────────────────────────────────────────────────
    def test_c8_openclaw_missing_is_refused_never_pass(self):
        root = self.copy_tree("c8")
        before = sha_tree(root)
        proc = self.run_conv(root, "--apply", "--phase", "convert", no_stub=True)
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        line = self.last_status(proc)
        self.assertIn("STATUS=refused", line)
        self.assertIn("openclaw-unavailable", line)
        self.assertEqual(sha_tree(root), before)

    # ── c15 ─────────────────────────────────────────────────────────────────
    def test_c15_delete_proof_reads_the_build_not_a_help_page(self):
        """ROW A2: the real build prints no method names in `gateway call --help`.

        The probe must pass on a build whose --help is usage only and whose
        agents.delete answers "invalid ... required property 'agentId'" for
        empty params (that is the measured OpenClaw 2026.12.5 answer), and the
        real delete must send agentId, not id.
        """
        root = self.copy_tree("c15a")
        sys.path.insert(0, str(HERE))
        import importlib.util
        spec = importlib.util.spec_from_file_location("cc15", str(CONVERTER))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        old_path = os.environ.get("PATH", "")
        os.environ["PATH"] = str(self.stub) + os.pathsep + old_path
        os.environ["STUB_BOX"] = str(root)
        try:
            box = module.Box(root)
            ok, detail = module._proof_agents_delete(box, box.st())
            self.assertTrue(ok, detail)
            self.assertIn("agents.delete", detail)
            # The proof sent no real id: every agent is still on the roster.
            self.assertIn("dept-graphics", self.entries(root))
            # The delete path sends agentId (the closed schema rejects "id").
            good, detail = module.gateway_delete("dept-podcast")
            self.assertTrue(good, detail)
            self.assertNotIn("dept-podcast", self.entries(root))
        finally:
            os.environ["PATH"] = old_path

    # ── c9 ──────────────────────────────────────────────────────────────────
    def test_c9_rollback_restores_entries_bindings_jobs(self):
        root = self.copy_tree("c9")
        jobs_before = self.jobs()
        self.set_jobs(jobs_before)
        entries_before = json.loads(json.dumps(self.entries(root)))
        bindings_before = json.loads(json.dumps(self.bindings(root)))
        proc = self.run_conv(root, "--apply", "--phase", "convert")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        proc = self.run_conv(root, "--rollback", "--remove-heads")
        # Pre-conversion box again: the plan would change something -> "work".
        self.assertIn(proc.returncode, (0, 1), proc.stdout + proc.stderr)
        after = self.entries(root)
        for agent_id, entry in entries_before.items():
            self.assertEqual(after.get(agent_id), entry, agent_id)
        self.assertEqual(self.bindings(root), bindings_before)
        owners = {j.get("id"): j.get("agent") for j in self.jobs()}
        for job in jobs_before:
            self.assertEqual(owners.get(job.get("id")), job.get("agent"), job.get("id"))
        self.assertEqual(sorted(after), sorted(entries_before))

    # ── c10 ─────────────────────────────────────────────────────────────────
    def test_c10_memory_hashes_identical(self):
        root = self.copy_tree("c10")
        depts = root / "workspace" / "departments"
        before = {k: v for k, v in sha_tree(depts).items()
                  if k.endswith("MEMORY.md") or "/memory/" in k}
        self.assertTrue(before)
        proc = self.run_conv(root, "--apply", "--phase", "convert")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        after = {k: v for k, v in sha_tree(depts).items()
                 if k.endswith("MEMORY.md") or "/memory/" in k}
        # S3: every path that existed BEFORE keeps its exact bytes. New head
        # state files at a container root are allowed; lost or changed client
        # memory never is.
        for path, digest in before.items():
            self.assertEqual(after.get(path), digest, path)

    # ── c11 ─────────────────────────────────────────────────────────────────
    def test_c11_binding_count_unchanged_and_every_one_names_a_head(self):
        root = self.copy_tree("c11")
        count_before = len(self.bindings(root))
        by_match = {json.dumps(b.get("match"), sort_keys=True): b["agentId"]
                    for b in self.bindings(root)}
        proc = self.run_conv(root, "--apply", "--phase", "convert")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        bindings = self.bindings(root)
        self.assertEqual(len(bindings), count_before)
        heads = set()
        for dept_id, dept in json.loads((HERE.parent / "department-groups.json")
                                        .read_text(encoding="utf-8"))["departments"].items():
            heads.add(str(dept.get("agent") or "dept-%s" % dept_id))
        live = set(self.entries(root))
        folded = 0
        for binding in bindings:
            match = json.dumps(binding.get("match"), sort_keys=True)
            before = by_match.get(match)
            if before and before.startswith("dept-") and before not in live:
                folded += 1
                self.assertIn(binding["agentId"], heads,
                              "binding from %s must name a head: %s"
                              % (before, binding["agentId"]))
        self.assertGreater(folded, 0, "the fixture must move real bindings")

    # ── c12 ─────────────────────────────────────────────────────────────────
    def test_c12_unmovable_job_keeps_that_agent_and_its_job(self):
        root = self.copy_tree("c12")
        self.set_jobs(self.jobs())
        jobs_before = self.jobs()
        bindings_before_count = len(self.bindings(root))
        proc = self.run_conv(root, "--apply", "--phase", "convert", fail_edit=["j1"])
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
        self.assertIn("STATUS=retire-pending", self.last_status(proc))
        entries = self.entries(root)
        self.assertIn("dept-video", entries, "the job owner stays registered")
        job = next(j for j in self.jobs() if j["id"] == "j1")
        self.assertEqual(job["agent"], "dept-video", "its job is intact")
        self.assertEqual(len(self.bindings(root)), bindings_before_count,
                         "its connections are put back")
        self.assertNotIn("dept-marketing", entries, "every other agent still folds")
        receipt = json.loads((root / "workspace" / ".core-company-convert.receipt.json")
                             .read_text())
        self.assertTrue(any("scheduled job not moved" in str(v)
                            for v in (receipt.get("pending") or {}).values()))

    # ── z11 ─────────────────────────────────────────────────────────────────
    def test_z11_fold_retargets_dead_target_and_keeps_client_settings(self):
        """Z11 B1-B4 across one real convert and a second merge of the config."""
        root = self.copy_tree("z11")
        cfg_path = root / "openclaw.json"
        cfg = json.loads(cfg_path.read_text())
        main = cfg["agents"]["entries"]["main"]
        main["subagents"] = {"allowAgents": ["dept-video", "dept-marketing"],
                             "model": "client-choice"}
        main["model"] = "client-ceo-model"
        cfg["tools"] = {"sessions": {"visibility": "tree"},
                        "agentToAgent": {"enabled": False,
                                         "allow": ["dept-video", "dept-video"]}}
        cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
        proc = self.run_conv(root, "--apply", "--phase", "convert")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        after = json.loads(cfg_path.read_text())
        main_after = after["agents"]["entries"]["main"]
        # B1/B2: the model and the disabled flag stand; the retired id reads
        # back as its approved head, order kept, duplicate dropped, no wildcard.
        self.assertEqual(main_after["model"], "client-ceo-model")
        self.assertEqual(main_after["subagents"]["model"], "client-choice")
        self.assertEqual(after["tools"]["agentToAgent"],
                         {"enabled": False, "allow": ["dept-creative-media"]})
        self.assertEqual(after["tools"]["sessions"]["visibility"], "tree")
        # B2: listed specialties read back as their head, order kept, no dupes.
        self.assertEqual(main_after["subagents"]["allowAgents"],
                         ["dept-creative-media", "dept-marketing-growth"])
        receipt = json.loads((root / "workspace"
                              / ".core-company-convert.receipt.json").read_text())
        # B3: the reachability report is on the receipt with the conflict named.
        report = receipt["delegation_reachability"]
        self.assertEqual(report["ceo"]["agentToAgent"], "disabled")
        self.assertTrue(any(c["state"] == "disabled" for c in report["conflicts"]))
        self.assertEqual(receipt["delegation_before"]["main"]["allowAgents"],
                         ["dept-video", "dept-marketing"])
        # B4: a second merge of the same config writes nothing: no duplicate
        # entries, no renamed CEO identity, no new wildcard.
        once = cfg_path.read_bytes()
        proc2 = self.run_conv(root, "--apply", "--phase", "convert")
        self.assertEqual(proc2.returncode, 0, proc2.stdout + proc2.stderr)
        self.assertEqual(cfg_path.read_bytes(), once, "second convert rewrote the config")
        again = json.loads(cfg_path.read_text())["agents"]["entries"]["main"]
        self.assertEqual(again["name"], main_after["name"], "CEO identity renamed")
        self.assertEqual(again["subagents"], main_after["subagents"], "duplicate entries")

    # ── z11-d1 ──────────────────────────────────────────────────────────────
    def test_z11d1_failed_delete_keeps_live_ids_until_fold_is_done(self):
        """Z11-D1: a deferred fold must not retarget lists off its live agent.

        Force the gateway delete of dept-video to fail: the agent stays on
        the roster, so every allow list must still name it, and the receipt
        reachability must name the surviving target (no dead-target, no
        premature successor). A following --rollback leaves the same ids.
        """
        root = self.copy_tree("z11d1")
        cfg_path = root / "openclaw.json"
        cfg = json.loads(cfg_path.read_text())
        main = cfg["agents"]["entries"]["main"]
        main["subagents"] = {"allowAgents": ["dept-video", "dept-marketing"],
                             "model": "client-choice"}
        cfg["tools"] = {"agentToAgent": {"enabled": True,
                                         "allow": ["dept-video", "dept-marketing"]}}
        cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
        proc = self.run_conv(root, "--apply", "--phase", "convert",
                             fail_delete=["dept-video"])
        self.assertNotEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        after = json.loads(cfg_path.read_text())
        self.assertIn("dept-video", after["agents"]["entries"],
                      "the un-deleted agent stays registered")
        self.assertIn("dept-video", after["tools"]["agentToAgent"]["allow"],
                      "live agent target was replaced before its fold finished")
        self.assertIn("dept-video",
                      after["agents"]["entries"]["main"]["subagents"]["allowAgents"])
        receipt = json.loads((root / "workspace"
                              / ".core-company-convert.receipt.json").read_text())
        report = receipt.get("delegation_reachability") or {}
        dead = [c for c in report.get("conflicts") or []
                if c.get("to") == "dept-video" and c.get("state") == "dead-target"]
        self.assertEqual(dead, [], report)
        proc = self.run_conv(root, "--rollback", "--remove-heads")
        self.assertIn(proc.returncode, (0, 1, 3, 4), proc.stdout + proc.stderr)
        restored = json.loads(cfg_path.read_text())
        self.assertIn("dept-video", restored["tools"]["agentToAgent"]["allow"])
        self.assertIn("dept-video",
                      restored["agents"]["entries"]["main"]["subagents"]["allowAgents"])

    def test_z11d1r_archive_refused_after_delete_keeps_retarget_and_rollback(self):
        """Z11-D1R: archive Refused post-delete must not strand a dead id.

        A live lease row makes _archive_precondition refuse AFTER the
        gateway delete succeeded. The fold must still: (a) have retargeted
        the allow lists to the successor and recorded it, (b) leave
        row done=True, (c) complete the folder on rerun once the lease
        clears, (d) still roll back to the original ids afterwards.
        """
        import sqlite3
        root = self.copy_tree("z11d1r")
        cfg_path = root / "openclaw.json"
        cfg = json.loads(cfg_path.read_text())
        main = cfg["agents"]["entries"]["main"]
        main["subagents"] = {"allowAgents": ["dept-video", "dept-marketing"],
                             "model": "client-choice"}
        cfg["tools"] = {"agentToAgent": {"enabled": True,
                                         "allow": ["dept-video", "dept-marketing"]}}
        cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
        # Shaped folder so the archive actually attempts the move.
        folder = root / "agents" / "dept-video"
        (folder / "agent").mkdir(parents=True, exist_ok=True)  # copy_tree pre-shapes it now
        (folder / "agent" / "state").write_text("x\n", encoding="utf-8")
        db = root / "state" / "openclaw.sqlite"
        db.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(str(db))
        con.execute("CREATE TABLE agent_database_leases (agent_id TEXT)")
        con.execute("INSERT INTO agent_database_leases VALUES ('dept-video')")
        con.commit()
        con.close()
        proc = self.run_conv(root, "--apply", "--phase", "convert")
        self.assertNotEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        after = json.loads(cfg_path.read_text())
        self.assertNotIn("dept-video", after["agents"]["entries"])
        self.assertNotIn("dept-video", after["tools"]["agentToAgent"]["allow"],
                         "dead id still in a2a allow after archive refusal")
        self.assertNotIn("dept-video",
                         after["agents"]["entries"]["main"]["subagents"]["allowAgents"])
        receipt = json.loads((root / "workspace"
                              / ".core-company-convert.receipt.json").read_text())
        row = next(r for r in receipt["retired"] if r.get("id") == "dept-video")
        self.assertTrue(row.get("done"), row)
        self.assertTrue(row.get("delegation_retargeted"), row)
        self.assertIn("archive", str(row.get("archive_refused") or ""), row)
        # Clear the lease: rerun must finish the fold (folder archived).
        con = sqlite3.connect(str(db))
        con.execute("DELETE FROM agent_database_leases")
        con.commit()
        con.close()
        proc = self.run_conv(root, "--apply", "--phase", "convert")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertTrue((root / "agents-retired" / "dept-video").is_dir())
        # Rollback restores the original ids exactly.
        proc = self.run_conv(root, "--rollback", "--remove-heads")
        self.assertIn(proc.returncode, (0, 1, 3, 4), proc.stdout + proc.stderr)
        restored = json.loads(cfg_path.read_text())
        self.assertIn("dept-video", restored["tools"]["agentToAgent"]["allow"])
        self.assertIn("dept-video",
                      restored["agents"]["entries"]["main"]["subagents"]["allowAgents"])

    # ── c13 ─────────────────────────────────────────────────────────────────
    def test_c13_rerun_keeps_head_settings_and_never_doubles_added(self):
        """A second convert must not rebuild a live head's entry.

        Rebuilding it erased a heartbeat and a description set on the head since
        the first conversion, and recorded the head twice in ``added`` (22 rows,
        11 ids). Either one makes the receipt lie about what the tool did.
        """
        root = self.copy_tree("c13")
        self.set_jobs(self.jobs())
        proc = self.run_conv(root, "--apply", "--phase", "convert")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        cfg_path = root / "openclaw.json"
        cfg = json.loads(cfg_path.read_text())
        head = "dept-marketing-growth"
        self.assertIn(head, cfg["agents"]["entries"])
        cfg["agents"]["entries"][head]["heartbeat"] = {"every": "7m"}
        cfg["agents"]["entries"][head]["description"] = "client set"
        write_json(cfg_path, cfg)
        proc = self.run_conv(root, "--apply", "--phase", "convert")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        entry = json.loads(cfg_path.read_text())["agents"]["entries"][head]
        self.assertEqual(entry.get("heartbeat"), {"every": "7m"}, "heartbeat erased")
        self.assertEqual(entry.get("description"), "client set", "description erased")
        receipt = json.loads((root / "workspace" / ".core-company-convert.receipt.json")
                             .read_text())
        ids = [row.get("id") for row in receipt.get("added") or []]
        self.assertEqual(len(ids), len(set(ids)), "added recorded a head twice: %r" % (ids,))

    # ── c17 (c15 = ROW A2 delete-proof test, c16 = A1 about-15 test) ───────
    def test_c17_add_gives_each_head_its_own_files(self):
        """A11: a head must get the files that tell it to work from SOPs.

        On main, ``_head_own_files`` passed the department SLUG to
        ``write_head_files``, which takes the table ROW. The AttributeError was
        swallowed by a bare ``except``, so add printed ``STATUS=added`` while
        every head folder held no IDENTITY.md, SOUL.md or MEMORY.md -- heads
        that exist but are never told to use the procedures, skills and
        personas. This asserts the files exist and name the department's
        procedure and persona duties.
        """
        root = self.copy_tree("c15-heads-use-sops")
        self.set_jobs(self.jobs())
        proc = self.run_conv(root, "--apply", "--phase", "add")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("STATUS=added", proc.stdout, proc.stdout + proc.stderr)
        receipt = json.loads((root / "workspace" / ".core-company-convert.receipt.json")
                             .read_text())
        added = receipt.get("added") or []
        self.assertGreaterEqual(len(added), 1, "no head recorded")
        checked = 0
        for row in added:
            workspace = Path(str(row.get("entry", {}).get("workspace") or ""))
            self.assertTrue(workspace.is_dir(), "head %s has no workspace" % row.get("id"))
            for leaf in ("IDENTITY.md", "SOUL.md", "MEMORY.md"):
                self.assertTrue((workspace / leaf).is_file(),
                                "A11: head %s missing %s" % (row.get("id"), leaf))
            identity = (workspace / "IDENTITY.md").read_text(encoding="utf-8")
            soul = (workspace / "SOUL.md").read_text(encoding="utf-8")
            name = str(row.get("entry", {}).get("name") or "")
            self.assertTrue(identity.startswith("# " + name),
                            "A11: %s IDENTITY first line: %r"
                            % (row.get("id"), identity.splitlines()[0] if identity else ""))
            self.assertIn("procedure", soul.lower(),
                          "A11: %s SOUL never tells the head to use its procedures"
                          % row.get("id"))
            self.assertIn("persona", soul.lower(),
                          "A11: %s SOUL never tells the head to use its personas"
                          % row.get("id"))
            checked += 1
        self.assertGreaterEqual(checked, 1, "A11: no head folder found to check")

    # ── c14 ─────────────────────────────────────────────────────────────────
    def test_c14_kill_between_delete_and_flush_still_rolls_back_that_agent(self):
        """Item 14: undo restores every folded agent, including a crash window.

        The delete happens AFTER the receipt row is flushed ``done: false``, so a
        kill in between leaves the agent off the roster with its row not done.
        ``--rollback`` skips not-done rows, so that agent would never come back.
        """
        root = self.copy_tree("c14")
        self.set_jobs(self.jobs())
        before = json.loads(json.dumps(self.entries(root)))
        before_bindings = json.loads(json.dumps(self.bindings(root)))
        proc = self.run_conv(root, "--apply", "--phase", "convert")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        receipt_path = root / "workspace" / ".core-company-convert.receipt.json"
        receipt = json.loads(receipt_path.read_text())
        victim = next(row for row in receipt["retired"] if row.get("done"))
        # The kill window: the entry is already gone, the row never got `done`.
        victim["done"] = False
        write_json(receipt_path, receipt)
        proc = self.run_conv(root, "--apply", "--phase", "convert")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        receipt = json.loads(receipt_path.read_text())
        row = next(r for r in receipt["retired"] if r.get("id") == victim["id"])
        self.assertTrue(row.get("done"), "the resume left the folded agent unproven")
        proc = self.run_conv(root, "--rollback", "--remove-heads")
        self.assertIn(proc.returncode, (0, 1), proc.stdout + proc.stderr)
        after = self.entries(root)
        self.assertIn(victim["id"], after, "undo did not bring the agent back")
        self.assertEqual(after.get(victim["id"]), before.get(victim["id"]),
                         "the restored entry is not the one recorded")
        self.assertEqual(self.bindings(root), before_bindings)


    # ── c15a (A17) ──────────────────────────────────────────────────────────
    def test_c15a_convert_records_the_kept_agents_in_the_receipt(self):
        """A17: the three named agents kept for one release leave a record.

        Check A3 (consolidation-proof.py) reads the receipt's ``kept`` field. The
        only phase 3.0 uses is ``--apply --phase convert``, so if that phase does
        not write ``kept`` the rule cannot be proven from the box it ran on.
        """
        root = self.copy_tree("c15a")
        self.set_jobs(self.jobs())
        proc = self.run_conv(root, "--apply", "--phase", "convert")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        receipt = json.loads((root / "workspace" /
                              ".core-company-convert.receipt.json").read_text())
        kept = {row.get("id"): row for row in receipt.get("kept") or []
                if row.get("kind", "agent") == "agent"}
        for agent_id in ("dept-presentations", "dept-podcast",
                         "dept-master-orchestrator"):
            self.assertIn(agent_id, kept, "the kept agent has no receipt row")
            self.assertEqual(kept[agent_id].get("reason"), "kept by name")
            # Kept means kept: it is still registered and not on the fold list.
            self.assertIn(agent_id, self.entries(root))
            self.assertNotIn(agent_id, [r.get("id") for r in receipt["retired"]])
        self.assertEqual(len([k for k in kept if k in (
            "dept-presentations", "dept-podcast", "dept-master-orchestrator")]), 3)
    # ── c16 (A1) ────────────────────────────────────────────────────────────
    def test_c16_a_client_box_ends_at_about_fifteen_agents(self):
        """A1: "about 15 agents per box, a core group of agents not 50".

        Two defects stopped this on every real box, both measured on the
        operator Mac's own OpenClaw 2026.12.5 build on 2026-12-09:

        (1) ``_proof_agents_delete`` read ``openclaw gateway call --help`` for
            the string ``agents.delete``. The real build prints only
            ``health/status/system-presence/cron.*`` there, so every box was
            ``retire-pending reason=unsupported`` forever and no agent moved.
        (2) ``gateway_delete`` sent ``{"id": ...}``; the real gateway schema is
            ``{agentId: NonEmptyString, deleteFiles?: boolean}``, so every
            delete call was invalid params.

        The stub now mirrors both facts (no ``agents.delete`` in
        ``gateway call --help``; ``agentId`` required; ``openclaw agents
        delete`` exists), so the test goes RED on main and GREEN on the branch.
        """
        root = self.copy_tree("c16")
        self.set_jobs([])
        # A client-shaped box: no operator desk, no client-only dept- agents,
        # only shipped specialties — 16 agents plus 3 kept by name.
        cfg_path = root / "openclaw.json"
        cfg = json.loads(cfg_path.read_text())
        entries = cfg["agents"]["entries"]
        for drop in ("buzz", "dept-rescue-rangers", "dept-zebra"):
            entries.pop(drop, None)
        keep = set(roster_kept()) | {"main", "dept-general-task"}
        sys.path.insert(0, str(HERE))
        import core_roster
        shipped = core_roster.shipped_agent_ids()
        for agent_id in list(entries):
            if agent_id.startswith("dept-") and agent_id not in shipped and agent_id not in keep:
                entries.pop(agent_id)
        cfg["bindings"] = [b for b in cfg.get("bindings") or []
                           if b.get("agentId") in entries]
        write_json(cfg_path, cfg)
        start = len(entries)
        self.assertGreater(start, 15, "the fixture starts bigger than a core company")
        proc = self.run_conv(root, "--apply", "--phase", "convert")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        line = self.last_status(proc)
        self.assertIn("STATUS=consolidated", line, proc.stdout)
        after = self.entries(root)
        self.assertEqual(len(after), 15,
                         "A1: a client box must end at about 15 agents, got %d: %s"
                         % (len(after), sorted(after)))
        for agent_id in sorted(after):
            self.assertTrue(
                agent_id == "main" or agent_id == "dept-general-task"
                or agent_id in roster_kept()
                or agent_id in {h["id"] for h in core_roster.roster(
                    json.loads((root / "workspace" / ".workforce-build-state.json")
                               .read_text()), config=cfg)["heads"]},
                "A1: leftover agent %s is not a head, the CEO or a kept agent" % agent_id)
        # The two defects, directly: the delete happened through a path the
        # real build offers, and the gateway call carried agentId.
        receipt = json.loads((root / "workspace"
                              / ".core-company-convert.receipt.json").read_text())
        self.assertTrue(receipt.get("retired"))
        self.assertTrue(all(r.get("done") for r in receipt["retired"]))

    # ── c4 ──────────────────────────────────────────────────────────────────
    def grow_to(self, root, target):
        """Add shipped specialty agents until the box carries ``target`` ids."""
        entries = self.entries(root)
        extra = ("account-management", "reviews-management", "recurring-service",
                 "client-experience-booking", "founding-member-concierge",
                 "client-meeting-intelligence", "relationships", "accounting",
                 "local-market-intelligence", "product-management", "ai-ceo",
                 "brainstorming", "future-launches", "daily-briefing",
                 "communications", "paid-advertisement", "community-management",
                 "listings", "lead-generation", "open-house", "merchandising",
                 "anthology", "copywriting", "public-relations",
                 "publishing-studio", "signature-quotes-hooks", "speaker-engagements",
                 "trevors-books", "no-script", "scheduling-dispatch",
                 "logistics-fulfillment", "client-coaches", "course-creator",
                 "showings", "closing-coordinator", "field-operations",
                 "project-management", "launch-operations", "product-production")
        for name in extra:
            if len(entries) >= target:
                break
            agent_id = "dept-%s" % name
            if agent_id in entries or name in ("rescue-rangers",):
                continue
            entries[agent_id] = {"name": name}
        write_json(root / "openclaw.json",
                   dict(json.loads((root / "openclaw.json").read_text()),
                        agents={"entries": entries, "ownership": "explicit"}))
        return entries

    def test_c4_peak_live_never_exceeds_start_plus_one(self):
        root = self.copy_tree("c4")
        self.grow_to(root, 54)
        start = len(self.entries(root))
        self.assertEqual(start, 54, "the fixture is a 54-agent box")
        self.set_jobs([])
        proc = self.run_conv(root, "--apply", "--phase", "convert")
        self.assertIn(proc.returncode, (0, 1, 3), proc.stdout + proc.stderr)
        receipt = json.loads((root / "workspace" / ".core-company-convert.receipt.json")
                             .read_text())
        peak = receipt.get("peak_live")
        self.assertIsNotNone(peak, receipt)
        self.assertLessEqual(peak, 55, "peak_live %r must be at most start+1" % (peak,))
        self.assertLessEqual(len(self.entries(root)), max(start, len(receipt.get("added") or [])
                                                          + start))

    # ── c5 ──────────────────────────────────────────────────────────────────
    def test_c5_status_line_parses_in_every_mode_and_check_exit(self):
        import re
        root = self.copy_tree("c5")
        self.set_jobs([])
        shape = re.compile(r"^core-convert: STATUS=(consolidated|not-applicable|work|"
                           r"refused|retire-pending|failed|added|retired) live=\d+ "
                           r"expected=\d+ added=\d+ retired=\d+ kept=\d+ reason=\S.*$")
        words = {}
        proc = self.run_conv(root)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        line = self.last_status(proc)
        self.assertRegex(line, shape)
        self.assertIn("STATUS=work", line, "an unconverted box is work")
        words["plan"] = proc.returncode
        proc = self.run_conv(root, "--check")
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertRegex(self.last_status(proc), shape)
        proc = self.run_conv(root, "--status")
        self.assertRegex(self.last_status(proc), shape)
        proc = self.run_conv(root, "--status", "--json")
        self.assertRegex(self.last_status(proc), shape)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        proc = self.run_conv(root, "--apply", "--phase", "convert")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        line = self.last_status(proc)
        self.assertRegex(line, shape)
        self.assertIn("STATUS=consolidated", line)
        proc = self.run_conv(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("STATUS=consolidated", self.last_status(proc))


class HeadMemoryPaths(unittest.TestCase):
    """ROW A21 (check E4): a head can search EVERY specialty memory under it.

    The order is "each head can search its specialties' memory". Check E4's
    pass line is "every path covered" -- every ``MEMORY.md`` and ``memory/``
    folder under the department folder, at any depth: on a real box a
    specialty keeps its roles two or three folders down
    (``creative-media/video/02-video-editor/MEMORY.md``). A direct-children
    scan covers 112 of the 989 memory objects on the operator Mac, so the
    deep rows below are the rows that separate main from the fix.
    """

    def test_a21_head_covers_nested_specialty_memory(self):
        tmp = Path(tempfile.mkdtemp(prefix="core-a21-"))
        stub = tmp / "bin"
        stub.mkdir()
        root = build_tree(tmp / "box" / ".openclaw", stub)
        depts = root / "workspace" / "departments"
        # Two-and-three-deep specialty roles, the shape a real box carries.
        nested = depts / "creative-media" / "video" / "02-video-editor"
        nested.mkdir(parents=True, exist_ok=True)
        (nested / "MEMORY.md").write_text("# video editor memory\n", encoding="utf-8")
        (nested / "memory").mkdir(exist_ok=True)
        (nested / "memory" / "note.md").write_text("editor note\n", encoding="utf-8")
        deeper = depts / "marketing-growth" / "anthology" / "director-of-anthology"
        deeper.mkdir(parents=True, exist_ok=True)
        (deeper / "MEMORY.md").write_text("# anthology memory\n", encoding="utf-8")
        # The head's own root memory is the head's, never one of its specialties'.
        (depts / "creative-media" / "MEMORY.md").write_text("# head memory\n",
                                                            encoding="utf-8")
        # An old-layout link inside the department must not double-list a file.
        legacy = depts / "creative-media" / "legacy-video"
        try:
            legacy.symlink_to(depts / "creative-media" / "video", target_is_directory=True)
        except OSError:
            legacy = None
        # Shaped folders + the board a real box carries (conditions 3/5/9).
        from test_core_ceo_routing import make_cc_db
        from test_r1_retired_folders import make_agent_folder
        make_cc_db(root)
        for aid in json.loads((root / "openclaw.json").read_text())["agents"]["entries"]:
            if aid.startswith("dept-") and aid not in (
                    "dept-rescue-rangers", "dept-presentations", "dept-podcast",
                    "dept-master-orchestrator"):
                make_agent_folder(root, aid)
        env = dict(os.environ)
        env["HOME"] = str(tmp / "box")
        env["PATH"] = str(stub) + os.pathsep + env.get("PATH", "")
        env["STUB_BOX"] = str(root)
        env["STUB_JOBS"] = str(stub / "jobs.json")
        write_json(stub / "jobs.json", [])
        proc = subprocess.run(
            [sys.executable, "-I", str(CONVERTER), "--root", str(root),
             "--apply", "--phase", "convert"],
            capture_output=True, text=True, timeout=180, env=env)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        entries = json.loads((root / "openclaw.json").read_text())["agents"]["entries"]
        paths = (((entries.get("dept-creative-media") or {}).get("memory") or {})
                 .get("search") or {}).get("extraPaths") or []
        self.assertIn(str(nested / "MEMORY.md"), paths, paths)
        self.assertIn(str(nested / "memory"), paths, paths)
        anthology = (((entries.get("dept-marketing-growth") or {}).get("memory") or {})
                     .get("search") or {}).get("extraPaths") or []
        self.assertIn(str(deeper / "MEMORY.md"), anthology, anthology)
        self.assertNotIn(str(depts / "creative-media" / "MEMORY.md"), paths,
                         "the head's own memory must not be listed as a specialty's")
        self.assertEqual(len(paths), len(set(paths)), "a symlink double-listed a path")
        if legacy is not None:
            self.assertFalse([p for p in paths if "/legacy-video/" in p],
                             "a symbolic link was followed into the extra paths")
        shutil.rmtree(tmp, ignore_errors=True)


class StatusLine(unittest.TestCase):
    """Every mode ends with exactly one STATUS= line that parses (c5's contract)."""

    def test_status_line_in_every_mode(self):
        import subprocess as sp
        tmp = Path(tempfile.mkdtemp(prefix="core-status-"))
        stub = tmp / "bin"
        stub.mkdir()
        root = build_tree(tmp / "box" / ".openclaw", stub)
        env = dict(os.environ)
        env["HOME"] = str(tmp / "box")
        env["PATH"] = str(stub) + os.pathsep + env.get("PATH", "")
        env["STUB_BOX"] = str(root)
        env["STUB_JOBS"] = str(stub / "jobs.json")
        for args in ([], ["--check"], ["--status", "--json"],
                     ["--apply", "--phase", "convert"],
                     ["--apply", "--phase", "retire"],
                     ["--rollback"]):
            proc = sp.run([sys.executable, "-I", str(CONVERTER), "--root", str(root)] + args,
                          capture_output=True, text=True, timeout=180, env=env)
            lines = [l for l in proc.stdout.splitlines()
                     if l.startswith("core-convert: STATUS=")]
            assert len(lines) == 1, "%s printed %d status lines: %r" % (
                args, len(lines), proc.stdout[-400:])
            word = lines[0].split("STATUS=")[1].split()[0]
            assert word in ("consolidated", "not-applicable", "work", "refused",
                            "retire-pending", "failed", "added", "retired"), word
            expected = {"consolidated": 0, "not-applicable": 0, "work": 1, "refused": 2,
                        "retire-pending": 3, "failed": 4, "added": 0, "retired": 0}[word]
            assert proc.returncode == expected, (args, word, proc.returncode)
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
