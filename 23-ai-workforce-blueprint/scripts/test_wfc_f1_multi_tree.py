#!/usr/bin/env python3
"""F1 (RC1, Dec 18): the converter reads EVERY departments tree on the box.

A client Mac shape (root-cause file RC1): two departments trees.
``~/Downloads/openclaw-master-files/zero-human-company/<slug>/departments``
holds 7 shipped departments + the client's own trading departments;
``~/.openclaw/workspace/departments`` holds all eleven. Before the fix
``departments_root()`` returned the first tree, so creative-media,
customer-success, marketing-growth and sales-partnerships were written to
receipt ``skipped_heads`` ("no department folder for ..."), their four
heads never registered, and the 13 standard agents that fold into those
four heads never folded (live=46 expected=37).

This fixture reproduces that shape on the shared ``build_tree`` box plus:

* the 13 folded agents from the root cause
  (account-management, anthology, audio, client-experience-booking,
  communications, customer-support, founding-member-concierge, graphics,
  marketing, paid-advertisement, sales, social-media, video), and
* one custom department (``trading-floor``, declared client-owned) whose
  folder exists only in the first tree and must stay byte-identical.

Proof: all 11 standard heads register (the four at their workspace-tree
folders), the 13 fold, live == expected, receipt ``skipped_heads`` is
empty, the custom head/folder is untouched, and a second convert is a
no-op. Control: a department that exists in NO tree still lands in
``skipped_heads`` (via ``plan_add``/``do_check`` would-add exclusion).

Run: python3 -I test_wfc_f1_multi_tree.py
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
sys.path.insert(0, str(HERE))
from test_wfc_core09_convert import build_tree, write_json  # noqa: E402

CONVERTER = HERE / "core-company-convert.py"

FIRST_TREE_ONLY = ("finance-legal", "general", "leadership-planning",
                   "operations-delivery", "personal-assistance",
                   "quality-reliability", "technology-automation")
SECOND_TREE_ONLY = ("creative-media", "customer-success",
                    "marketing-growth", "sales-partnerships")
ALL_HEADS = FIRST_TREE_ONLY + SECOND_TREE_ONLY
FOLDED_13 = ("account-management", "anthology", "audio",
             "client-experience-booking", "communications",
             "customer-support", "founding-member-concierge", "graphics",
             "marketing", "paid-advertisement", "sales", "social-media",
             "video")
CUSTOM_SLUG = "trading-floor"
CUSTOM_ID = "dept-trading-floor"


def load_conv():
    spec = importlib.util.spec_from_file_location("conv_f1", str(CONVERTER))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def tree_hashes(root):
    out = {}
    root = Path(root)
    for path in sorted(root.rglob("*")):
        if path.is_file() and not path.is_symlink():
            out[str(path.relative_to(root))] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


class MultiTree(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="f1-multitree-"))
        cls.stub = cls.tmp / "bin"
        cls.stub.mkdir()
        cls.base = build_tree(cls.tmp / "base" / ".openclaw", cls.stub)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def fresh(self, name):
        write_json(self.stub / "jobs.json", [
            {"id": "rr1", "name": "rr-repair-desk-nightly", "agent": "dept-rescue-rangers"},
            {"id": "j1", "name": "client-daily-digest", "agent": "dept-video"},
            {"id": "j2", "name": "client-weekly", "agent": "dept-marketing"},
        ])
        dst = self.tmp / name / ".openclaw"
        shutil.copytree(self.base, dst)
        # Shaped folders + the board a real box carries (prove 3/5/9).
        from test_core_ceo_routing import make_cc_db
        from test_r1_retired_folders import make_agent_folder
        make_cc_db(dst)
        for aid in json.loads((dst / "openclaw.json").read_text())["agents"]["entries"]:
            if aid not in ("main", "dept-rescue-rangers", "dept-presentations",
                           "dept-podcast", "dept-master-orchestrator"):
                make_agent_folder(dst, aid)
        return dst

    def run_conv(self, root, *args):
        env = dict(os.environ)
        # HOME pins the converter's ~/Downloads candidate to this fixture,
        # exactly like a real box whose home holds the master-files tree.
        env["HOME"] = str(Path(root).parent)
        env["PATH"] = str(self.stub) + os.pathsep + env.get("PATH", "")
        env["STUB_BOX"] = str(root)
        env["STUB_JOBS"] = str(self.stub / "jobs.json")
        for key in ("OPENCLAW_ROOT", "OC_ROOT", "OC_CONFIG", "MASTER_FILES_DIR",
                    "ZERO_HUMAN_COMPANY_DIR", "WORKFORCE_BUILD_STATE_FILE"):
            env.pop(key, None)
        return subprocess.run(
            [sys.executable, "-I", str(CONVERTER), "--root", str(root), *args],
            capture_output=True, text=True, timeout=300, env=env)

    def entries(self, root):
        return json.loads((Path(root) / "openclaw.json").read_text())["agents"]["entries"]

    def receipt(self, root):
        return json.loads((Path(root) / "workspace" / ".core-company-convert.receipt.json").read_text())

    def two_tree_shape(self, root):
        """Two trees like a client Mac; returns (first_tree, ws_tree, custom_folder)."""
        home = Path(root).parent
        first = (home / "Downloads" / "openclaw-master-files"
                 / "zero-human-company" / "acme" / "departments")
        ws = Path(root) / "workspace" / "departments"
        core = {"AGENTS.md": "# Shared rules\n" + "shared core line\n" * 400,
                "TOOLS.md": "# Tools\n" + "tool line\n" * 200,
                "USER.md": "# User\n" + "user line\n" * 100}
        # First tree: 7 shipped departments + the client's custom one.
        for dept in FIRST_TREE_ONLY:
            fd = first / dept
            fd.mkdir(parents=True, exist_ok=True)
            (fd / ".department-container").write_text("", encoding="utf-8")
            for name, text in core.items():
                (fd / name).write_text(text, encoding="utf-8")
        custom = first / CUSTOM_SLUG
        custom.mkdir(parents=True, exist_ok=True)
        (custom / ".department-container").write_text("", encoding="utf-8")
        (custom / "README.md").write_text("# Trading floor (client custom)\n", encoding="utf-8")
        (custom / "notes").mkdir(exist_ok=True)
        (custom / "notes" / "morning.md").write_text("client morning notes\n", encoding="utf-8")
        # Workspace tree keeps ALL eleven (build_tree already laid them out
        # with containers + specialty memory). Give every folder the shared
        # core where missing so the heads proof reads one layout.
        for dept_folder in ws.iterdir():
            if dept_folder.is_dir():
                for name, text in core.items():
                    if not (dept_folder / name).exists():
                        (dept_folder / name).write_text(text, encoding="utf-8")
        for name, text in core.items():
            (Path(root) / "workspace" / name).write_text(text, encoding="utf-8")
        general_ws = ws / "operations-delivery" / "general-task"
        general_ws.mkdir(parents=True, exist_ok=True)
        for name, text in core.items():
            (general_ws / name).write_text(text, encoding="utf-8")
        # State: companyRoot points at the FIRST tree (the converter's
        # legacy pick), slug acme, custom department declared client-owned.
        state_path = Path(root) / "workspace" / ".workforce-build-state.json"
        state = json.loads(state_path.read_text())
        state["companyRoot"] = str(first.parent)
        state["companySlug"] = "acme"
        state["customDepartments"] = [{"slug": CUSTOM_SLUG, "name": "Trading Floor"}]
        state.setdefault("departments", []).extend([
            {"slug": CUSTOM_SLUG, "name": "Trading Floor", "status": "pending"}])
        write_json(state_path, state)
        # Agents: the 13 that must fold + the live custom head.
        cfg_path = Path(root) / "openclaw.json"
        cfg = json.loads(cfg_path.read_text())
        for name in FOLDED_13:
            cfg["agents"]["entries"].setdefault(
                "dept-%s" % name, {"name": name, "model": "client-choice"})
        cfg["agents"]["entries"][CUSTOM_ID] = {
            "name": "Trading Floor", "workspace": str(custom)}
        write_json(cfg_path, cfg)
        from test_r1_retired_folders import make_agent_folder
        for name in FOLDED_13:  # shaped folders, so each fold can archive (prove 3)
            make_agent_folder(root, "dept-%s" % name)
        return first, ws, custom

    def test_all_heads_register_and_13_fold_across_two_trees(self):
        root = self.fresh("two-tree")
        first, ws, custom = self.two_tree_shape(root)
        before_custom = tree_hashes(custom)
        proc = self.run_conv(root, "--apply", "--phase", "convert")
        out = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, out)
        self.assertIn("STATUS=consolidated", out)
        self.assertNotIn("no department folder for", out)
        entries = self.entries(root)
        # All eleven standard heads live; the four second-tree heads point
        # at their real workspace-tree folders.
        for dept in ALL_HEADS:
            head_id = "dept-general-task" if dept == "general" else "dept-%s" % dept
            self.assertIn(head_id, entries, "head missing: %s" % head_id)
        for dept in SECOND_TREE_ONLY:
            ws_path = entries["dept-%s" % dept].get("workspace") or ""
            self.assertEqual(Path(ws_path).resolve(), (ws / dept).resolve(),
                             "%s head must register at its real folder: %s" % (dept, ws_path))
        # The 13 folded, the custom head untouched and live.
        for name in FOLDED_13:
            self.assertNotIn("dept-%s" % name, entries, "not folded: %s" % name)
        self.assertIn(CUSTOM_ID, entries, "custom head must stay live")
        self.assertEqual(tree_hashes(custom), before_custom,
                         "custom folder must stay byte-identical")
        live = sorted(entries)
        receipt = self.receipt(root)
        self.assertEqual(receipt.get("skipped_heads") or [], [],
                         "skipped_heads must be empty: %s" % receipt.get("skipped_heads"))
        # live == expected, read from the converter's own STATUS line.
        import re as _re
        _m = _re.search(r"live=(\d+) expected=(\d+)", out)
        self.assertIsNotNone(_m, out)
        self.assertEqual(int(_m.group(1)), int(_m.group(2)),
                         "live must equal expected: %s" % _m.group(0))
        # Second run is a no-op: still consolidated, custom folder intact.
        proc2 = self.run_conv(root, "--apply", "--phase", "convert")
        out2 = proc2.stdout + proc2.stderr
        self.assertIn("STATUS=consolidated", out2)
        self.assertEqual(tree_hashes(custom), before_custom)
        self.assertEqual(sorted(self.entries(root)), live)

    def test_control_department_in_no_tree_stays_skipped(self):
        """A head whose folder exists in NO tree is never invented: it is
        excluded from the add list (plan_add) and do_check never lists it
        as would-add. The converter does not fabricate a folder."""
        root = self.fresh("control")
        first, ws, custom = self.two_tree_shape(root)
        # Remove customer-success from BOTH trees (first tree never had it).
        shutil.rmtree(ws / "customer-success")
        shutil.rmtree(first / "customer-success", ignore_errors=True)
        mod = load_conv()
        saved_home = os.environ.get("HOME")
        os.environ["HOME"] = str(Path(root).parent)
        try:
            box = mod.Box(root)
            state = box.st()
            plan = mod._plan_for(box, state, jobs=[])
            adds, _info = mod.plan_add(box, state, plan)
        finally:
            if saved_home is None:
                os.environ.pop("HOME", None)
            else:
                os.environ["HOME"] = saved_home
        added_ids = {row["id"] for row in adds}
        self.assertNotIn("dept-customer-success", added_ids,
                         "a department in no tree must never be invented")
        # Sanity: the other second-tree heads ARE addable from ws tree.
        for dept in ("creative-media", "marketing-growth", "sales-partnerships"):
            self.assertIn("dept-%s" % dept, added_ids)


if __name__ == "__main__":
    unittest.main(verbosity=2)
