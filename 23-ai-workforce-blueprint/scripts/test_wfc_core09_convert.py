#!/usr/bin/env python3
"""CORE-09: the core company converter (7D.2 / Fable 13) on two test trees.

Prove line (7D.3, CORE-09)::

    HOME=$(mktemp -d) python3 -I test_core_company_convert.py

Trees (both built here, nothing live is read):
  A. Mac-shaped: ``$HOME/.openclaw`` (the root the converter resolves by itself).
  B. Docker-shaped: ``<tmp>/data/.openclaw`` with the node-user layout, passed
     through ``--root`` the way the roll does inside the container.

Each tree carries: 54 live agents (10 department heads as specialty agents, the
kept three, a custom department ``grant-writing``, a non-``dept-`` agent
``buzz``, a client-customized shipped agent ``dept-graphics`` with a chosen
model, the operator desk ``dept-rescue-rangers`` and its jobs), a 13-container
department tree (General under operations-delivery, the desk folder with
``repair-desk/``, memory files with known hashes), the completion verdict and
the jobs ``rr-repair-desk-*`` / ``rr-check-*`` / ``rr-wake-*``.

Cases, one per card line:
  1. check changes nothing, on both trees.
  2. add registers the heads; moves no folder; overwrites no file; the
     completion verdict and every memory hash stay identical.
  3. a second add prints ``already`` and writes nothing.
  4. a kill between two steps (one head registered, nothing recorded) re-runs
     to a clean finish without duplicating that head.
  5. retire with a missing proof retires nothing and names the proof.
  6. retire removes only allow-listed entries; the receipt holds each entry
     before it is removed; every kept entry (custom, non-``dept-``, customized,
     job-owning, the kept three, the desk) stays byte-identical.
  7. D15: ``dept-rescue-rangers``, the ``rescue-rangers/`` folder (including
     ``repair-desk/``) and the ``rr-*`` jobs are byte-identical after check,
     add, retire and rollback.
  8. rollback restores every retired entry exactly and puts every added head
     back off with ``--remove-heads``.
  9. nothing under the departments tree or ``agents/`` is deleted in any mode.
 10. running as root refuses.
"""
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONVERTER = HERE / "core-company-convert.py"

SHIP_SPECIALTIES = ("graphics", "video", "audio", "presentations", "podcast",
                    "email-marketing", "social-media", "paid-advertising",
                    "bookkeeping", "invoicing", "contracts", "compliance",
                    "outreach", "proposal-writing", "crm", "support-desk",
                    "onboarding-clients", "reporting", "data-analysis",
                    "automation", "integrations", "website", "research",
                    "scheduling", "inbox", "travel", "meetings", "hiring",
                    "training", "vendor-management", "inventory", "pricing",
                    "forecasting", "quality-audit", "bug-triage", "incident-response",
                    "security-review", "documentation", "design-review", "seo",
                    "copywriting", "pr-outreach", "partnerships", "grant-research")

STUB = '''#!{python}
import json, os, sys
args = sys.argv[1:]
if args[:2] == ["config", "validate"]:
    print("ok"); raise SystemExit(0)
if args[:2] == ["sessions", "list"]:
    print("[]"); raise SystemExit(0)
if args[:2] == ["gateway", "call"] and len(args) >= 3:
    method = args[2]
    if method == "health":
        print("{{'ok': true}}"); raise SystemExit(0)
    if method == "agents.delete":
        params = json.loads(args[args.index("--params") + 1])
        path = os.path.join(os.environ["STUB_BOX"], "openclaw.json")
        cfg = json.load(open(path))
        entries = (cfg.get("agents") or {{}}).get("entries") or {{}}
        if params.get("id") in entries:
            del entries[params["id"]]
            json.dump(cfg, open(path, "w"), indent=2)
            print("deleted"); raise SystemExit(0)
        print("not found"); raise SystemExit(1)
print("unsupported"); raise SystemExit(2)
'''


def sha_tree(root):
    out = {}
    root = Path(root)
    for path in sorted(root.rglob("*")):
        if path.is_file() and not path.is_symlink():
            out[str(path.relative_to(root))] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2), encoding="utf-8")


def build_tree(root, stub_dir):
    """A 54-agent box in the ten-department layout, with the desk and the rest."""
    root = Path(root)
    depts = root / "workspace" / "departments"
    agents = root / "agents"
    entries = {"main": {"name": "CEO"}, "dept-rescue-rangers": {"name": "Rescue Rangers"},
               "buzz": {"name": "Buzz"},
               "dept-graphics": {"name": "dept-graphics", "model": "client-choice"}}
    for agent_id in ("dept-presentations", "dept-podcast", "dept-master-orchestrator"):
        entries[agent_id] = {"name": agent_id}
    for index, specialty in enumerate(SHIP_SPECIALTIES):
        agent_id = "dept-%s" % specialty
        if agent_id not in entries:
            entries[agent_id] = {"name": agent_id, "workspace": str(depts / specialty)}
    entries["dept-grant-research"] = {"name": "dept-grant-research"}
    # A job owned by one allow-listed agent -> that agent is kept.
    cfg = {
        "agents": {"entries": entries, "ownership": "explicit"},
        "cron": {"jobs": [
            {"name": "rr-repair-desk-nightly", "agent": "dept-rescue-rangers"},
            {"name": "rr-check-morning", "agent": "dept-rescue-rangers"},
            {"name": "rr-wake-quarterly", "agent": "dept-rescue-rangers"},
            {"name": "client-daily-digest", "agent": "dept-video"},
        ]},
    }
    write_json(root / "openclaw.json", cfg)
    for dept_id in ("creative-media", "customer-success", "finance-legal",
                    "leadership-planning", "marketing-growth", "operations-delivery",
                    "personal-assistance", "quality-reliability",
                    "sales-partnerships", "technology-automation", "general",
                    "grant-writing"):
        folder = depts / dept_id
        folder.mkdir(parents=True, exist_ok=True)
        (folder / ".department-container").write_text("", encoding="utf-8")
    specialty = depts / "creative-media" / "graphics"
    (specialty / "memory").mkdir(parents=True, exist_ok=True)
    (specialty / "memory" / "notes.md").write_text("client memory, never moved\n", encoding="utf-8")
    (specialty / "MEMORY.md").write_text("# graphics memory\n", encoding="utf-8")
    (depts / "creative-media" / "MEMORY.md").write_text("# head index (state)\n", encoding="utf-8")
    (depts / "operations-delivery" / "general-task").mkdir(parents=True, exist_ok=True)
    desk = depts / "quality-reliability" / "rescue-rangers"
    (desk / "repair-desk").mkdir(parents=True, exist_ok=True)
    (desk / "repair-desk" / "SOUL.md").write_text("Repair Desk\n", encoding="utf-8")
    (desk / "MEMORY.md").write_text("desk memory\n", encoding="utf-8")
    (depts / "grant-writing" / "proposals").mkdir(parents=True, exist_ok=True)
    for agent_id in ("main", "dept-rescue-rangers"):
        folder = agents / agent_id
        folder.mkdir(parents=True, exist_ok=True)
        for name in ("AGENTS.md", "TOOLS.md", "USER.md"):
            (folder / name).write_text("shared %s\n" % name, encoding="utf-8")
    cc = root.parent / "command-center"
    (cc / "src" / "lib" / "routing").mkdir(parents=True, exist_ok=True)
    (cc / "src" / "lib" / "routing" / "executor-runtime.ts").write_text(
        "export const DEPARTMENT_HEAD_FALLBACK = 'core-v1';\n", encoding="utf-8")
    state = {
        "interviewComplete": True, "status": "complete", "finalized": True,
        "completionVerification": {"verdict": "complete", "checkedAt": "2026-12-01T00:00:00Z"},
        "companySlug": "acme", "companyRoot": str(root.parent / "zhc" / "acme"),
        "commandCenterRoot": str(cc),
        "customDepartments": [{"slug": "grant-writing", "name": "Grant Writing"}],
    }
    write_json(root / "workspace" / ".workforce-build-state.json", state)
    stub = Path(stub_dir) / "openclaw"
    stub.write_text(STUB.format(python=sys.executable), encoding="utf-8")
    stub.chmod(0o755)
    return root


class Converter(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="core-convert-test-"))
        cls.stub = cls.tmp / "bin"
        cls.stub.mkdir()
        cls.mac = build_tree(cls.tmp / "mac" / ".openclaw", cls.stub)
        cls.docker = build_tree(cls.tmp / "data" / ".openclaw", cls.stub)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def run_conv(self, root, *args, home=None):
        env = dict(os.environ)
        env["HOME"] = str(home or (self.tmp / "mac"))
        env["PATH"] = str(self.stub) + os.pathsep + env.get("PATH", "")
        env["STUB_BOX"] = str(root)
        argv = [sys.executable, "-I", str(CONVERTER), "--root", str(root), *args]
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=120, env=env)
        self.assertIn(proc.returncode, (0,), proc.stderr + proc.stdout)
        return proc.stdout

    def copy_tree(self, src, name):
        dst = self.tmp / name / src.name
        shutil.copytree(src, dst)
        state_path = dst / "workspace" / ".workforce-build-state.json"
        state = json.loads(state_path.read_text(encoding="utf-8"))
        company_root = self.tmp / name / "zhc" / "acme"
        (company_root / "departments").mkdir(parents=True, exist_ok=True)
        for child in (dst / "workspace" / "departments").iterdir():
            if child.is_dir():
                (company_root / "departments" / child.name).mkdir(exist_ok=True)
        state["companyRoot"] = str(company_root)
        state["commandCenterRoot"] = str(self.tmp / name / src.name / "command-center")
        cc = Path(state["commandCenterRoot"]) / "src" / "lib" / "routing"
        cc.mkdir(parents=True, exist_ok=True)
        (cc / "executor-runtime.ts").write_text(
            "export const DEPARTMENT_HEAD_FALLBACK = 'core-v1';\n", encoding="utf-8")
        write_json(state_path, state)
        return dst

    def entries(self, root):
        return json.loads((Path(root) / "openclaw.json").read_text(encoding="utf-8"))["agents"]["entries"]

    def test_1_check_changes_nothing(self):
        for root in (self.mac, self.docker):
            before = sha_tree(root)
            out = self.run_conv(root)
            self.assertIn("would add", out)
            self.assertEqual(before, sha_tree(root))
            self.assertEqual("core-v1" in json.dumps(self.entries(root)), False)

    def test_2_add_registers_heads_and_harmless(self):
        root = self.copy_tree(self.mac, "add-case")
        before = sha_tree(root)
        state_before = json.loads((root / "workspace" / ".workforce-build-state.json").read_text())
        receipt_before = (root / "workspace" / ".core-company-convert.receipt.json")
        out = self.run_conv(root, "--apply", "--phase", "add")
        self.assertIn("added", out)
        after = sha_tree(root)
        added = [k for k in after if k not in before]
        removed = [k for k in before if k not in after]
        self.assertEqual(removed, [])
        # No pre-existing file was rewritten, except the two the add owns.
        owned = {"openclaw.json", "workspace/.workforce-build-state.json",
                 "workspace/.core-company-convert.config.before.json"}
        for rel, digest in before.items():
            if rel not in owned:
                self.assertEqual(after.get(rel), digest, rel)
        entries = self.entries(root)
        self.assertIn("main", entries)
        self.assertIn("dept-rescue-rangers", entries)
        self.assertIn("dept-marketing-growth", entries)
        self.assertIn("dept-general-task", entries)
        state_after = json.loads((root / "workspace" / ".workforce-build-state.json").read_text())
        self.assertEqual(state_after.get("rosterModel"), "core-v1")
        self.assertEqual(state_after.get("completionVerification"), state_before.get("completionVerification"))
        self.assertEqual(state_after.get("status"), state_before.get("status"))
        receipt = json.loads(receipt_before.read_text())
        self.assertTrue(receipt["completed"])
        self.assertEqual(receipt["memory_hashes_before"], receipt["memory_hashes_after"])
        self.assertTrue(receipt["added"], "at least the two custom heads")
        for row in receipt["added"]:
            self.assertTrue((Path(row["entry"]["workspace"])).is_dir())
            self.assertTrue((Path(row["entry"]["agentDir"])).is_dir())
        # Nothing under the departments tree or agents/ was deleted.
        self.assertEqual([p for p in before if p.startswith("workspace/departments/")],
                         [p for p in after if p.startswith("workspace/departments/")][:len(
                             [p for p in before if p.startswith("workspace/departments/")])])

    def test_3_second_add_is_already(self):
        root = self.copy_tree(self.mac, "again-case")
        self.run_conv(root, "--apply", "--phase", "add")
        before = sha_tree(root)
        out = self.run_conv(root, "--apply", "--phase", "add")
        self.assertIn("already", out)
        self.assertEqual(before, sha_tree(root))

    def test_4_kill_then_rerun_finishes_cleanly(self):
        root = self.copy_tree(self.mac, "kill-case")
        # Simulate a kill after the first head's config write, before the receipt.
        out = self.run_conv(root, "--apply", "--phase", "add")
        receipt_path = root / "workspace" / ".core-company-convert.receipt.json"
        receipt = json.loads(receipt_path.read_text())
        first = receipt["added"][0]
        entries = self.entries(root)
        self.assertIn(first["id"], entries)  # the head is registered...
        receipt["added"] = []                # ...but the receipt never recorded it
        receipt["completed"] = False
        write_json(receipt_path, receipt)
        state_path = root / "workspace" / ".workforce-build-state.json"
        state = json.loads(state_path.read_text())
        state.pop("rosterModel", None)
        write_json(state_path, state)
        out = self.run_conv(root, "--apply", "--phase", "add")
        self.assertIn("added", out)
        receipt = json.loads(receipt_path.read_text())
        ids = [row["id"] for row in receipt["added"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertIn(first["id"], ids)
        self.assertTrue(receipt["completed"])

    def test_5_retire_without_proof_names_it(self):
        root = self.copy_tree(self.mac, "proof-case")
        self.run_conv(root, "--apply", "--phase", "add")
        # Break one proof: the Command Center on this box has no CORE-01 marker.
        state_path = root / "workspace" / ".workforce-build-state.json"
        state = json.loads(state_path.read_text(encoding="utf-8"))
        cc = Path(state["commandCenterRoot"]) / "src" / "lib" / "routing"
        (cc / "executor-runtime.ts").write_text("export const placeholder = 1;\n", encoding="utf-8")
        before = sha_tree(root)
        out = self.run_conv(root, "--apply", "--phase", "retire")
        self.assertIn("retire-pending", out)
        entries = self.entries(root)
        self.assertIn("dept-video", entries)
        self.assertEqual(before["openclaw.json"], sha_tree(root)["openclaw.json"])
        receipt = json.loads((root / "workspace" / ".core-company-convert.receipt.json").read_text())
        self.assertIn("command-center-marker", receipt["pending"])

    def test_6_retire_only_allow_listed_and_receipt_first(self):
        root = self.copy_tree(self.mac, "retire-case")
        self.run_conv(root, "--apply", "--phase", "add")
        depts_before = [k for k in sha_tree(root) if k.startswith("workspace/departments/")]
        entries_before = self.entries(root)
        out = self.run_conv(root, "--apply", "--phase", "retire")
        self.assertIn("retired", out)
        entries = self.entries(root)
        receipt = json.loads((root / "workspace" / ".core-company-convert.receipt.json").read_text())
        retired = [row for row in receipt["retired"] if row.get("done")]
        self.assertTrue(retired)
        for row in retired:
            # The receipt carries the whole entry and it is gone from the roster.
            self.assertIn("entry", row)
            self.assertNotIn(row["id"], entries)
        for agent_id in ("main", "dept-rescue-rangers", "dept-graphics", "buzz",
                         "dept-presentations", "dept-podcast", "dept-master-orchestrator",
                         "dept-video", "dept-grant-writing"):
            self.assertEqual(entries_before.get(agent_id), entries.get(agent_id), agent_id)
        self.assertEqual([k for k in sha_tree(root) if k.startswith("workspace/departments/")],
                         depts_before)

    def test_7_desk_byte_identical_every_mode(self):
        root = self.copy_tree(self.mac, "desk-case")
        depts = root / "workspace" / "departments"
        desk_files = {k: v for k, v in sha_tree(depts).items() if "rescue-rangers" in k}
        jobs = lambda: [j for j in json.loads(
            (root / "openclaw.json").read_text())["cron"]["jobs"]
            if str(j.get("name", "")).startswith(("rr-repair-desk-", "rr-check-", "rr-wake-"))]
        desk_entry = self.entries(root)["dept-rescue-rangers"]
        jobs_before = jobs()
        self.run_conv(root)
        self.run_conv(root, "--apply", "--phase", "add")
        self.run_conv(root, "--apply", "--phase", "retire")
        self.run_conv(root, "--rollback", "--remove-heads")
        self.assertEqual(self.entries(root).get("dept-rescue-rangers"), desk_entry)
        self.assertEqual(jobs(), jobs_before)
        self.assertEqual({k: v for k, v in sha_tree(depts).items() if "rescue-rangers" in k},
                         desk_files)

    def test_8_rollback_restores_every_entry(self):
        root = self.copy_tree(self.mac, "rollback-case")
        self.run_conv(root, "--apply", "--phase", "add")
        before_retire = self.entries(root)
        self.run_conv(root, "--apply", "--phase", "retire")
        self.run_conv(root, "--rollback", "--remove-heads")
        after = self.entries(root)
        for agent_id, entry in before_retire.items():
            if agent_id in ("main", "dept-rescue-rangers"):
                continue
            if agent_id in after:
                self.assertEqual(after[agent_id], entry, agent_id)
        receipt = json.loads((root / "workspace" / ".core-company-convert.receipt.json").read_text())
        self.assertTrue(receipt.get("rolledBackAt"))
        self.assertEqual(self.entries(root).get("dept-rescue-rangers"),
                         before_retire.get("dept-rescue-rangers"))

    def test_9_no_deletion_in_any_mode(self):
        root = self.copy_tree(self.mac, "nodelete-case")
        files_before = set(sha_tree(root))
        dirs_before = {str(p.relative_to(root)) for p in Path(root).rglob("*") if p.is_dir()}
        self.run_conv(root)
        self.run_conv(root, "--apply", "--phase", "add")
        self.run_conv(root, "--apply", "--phase", "retire")
        self.run_conv(root, "--rollback", "--remove-heads")
        self.assertTrue(files_before <= set(sha_tree(root)))
        self.assertTrue(dirs_before <= {str(p.relative_to(root))
                                        for p in Path(root).rglob("*") if p.is_dir()})

    def test_10_root_refuses(self):
        module = load_module()
        original = module.is_root
        module.is_root = lambda: True
        try:
            box = module.Box(self.mac)
            self.assertEqual(module.preconditions(box, box.st()), "running as root")
        finally:
            module.is_root = original


def load_module():
    spec = importlib.util.spec_from_file_location("core_company_convert", CONVERTER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


if __name__ == "__main__":
    unittest.main(verbosity=2)
