#!/usr/bin/env python3
"""CANARY ROUND 4 G1: custom department with no table row must never fail convert.

Roll 20261211T174724Z-bfr-canary4 (Mac blackceomacmini), rerun3 item 1:
converter printed ``STATUS=failed ... reason=head files not written for
dept-daily-briefings: CORE-05 wrote none`` (warn: ``no department row for
'daily-briefings'``). ``department-groups.json`` holds 11 shipped rows and
no ``daily-briefings`` row, so ``_head_own_files`` returned ``[]`` and
``_require_head_files`` failed the whole conversion.

Fixture mirrors that Mac shape on the shared ``build_tree`` box:

* a custom ``daily-briefings`` department folder (dept root + own content)
  is declared in build state under ``customDepartments`` and has NO row in
  ``department-groups.json``;
* ``dept-daily-briefings`` is NOT registered yet, so the converter must add
  the head -- before the fix it fails CORE-05; after the fix it completes
  (``STATUS=consolidated``), the custom folder stays byte-identical, and
  the shipped departments still consolidate;
* shipped behaviour stays strict: a shipped head whose CORE-05 files are
  all client-kept (no markers, nothing written) still fails the convert.

Run: python3 -I tests/unit/canary-r4-g1-custom-dept.test.py
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "23-ai-workforce-blueprint" / "scripts"
CONVERTER = SCRIPTS / "core-company-convert.py"

sys.path.insert(0, str(SCRIPTS))
from test_canary_convert_finish import STUB  # noqa: E402
from test_wfc_core09_convert import build_tree  # noqa: E402

CANONICAL_JOBS = [
    {"id": "rr1", "name": "rr-repair-desk-nightly", "agent": "dept-rescue-rangers"},
    {"id": "rr2", "name": "rr-check-morning", "agent": "dept-rescue-rangers"},
    {"id": "j1", "name": "client-daily-digest", "agent": "dept-video"},
    {"id": "j2", "name": "client-weekly", "agent": "dept-marketing"},
]
CUSTOM_SLUG = "daily-briefings"
CUSTOM_ID = "dept-daily-briefings"


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2), encoding="utf-8")


def tree_hashes(root):
    out = {}
    root = Path(root)
    for path in sorted(root.rglob("*")):
        if path.is_file() and not path.is_symlink():
            out[str(path.relative_to(root))] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


class G1CustomDept(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="canary-r4-g1-"))
        cls.stub = cls.tmp / "bin"
        cls.stub.mkdir()
        cls.base = build_tree(cls.tmp / "base" / ".openclaw", cls.stub)
        exe = cls.stub / "openclaw"
        exe.write_text(STUB % {"python": sys.executable}, encoding="utf-8")
        exe.chmod(0o755)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def fresh(self, name):
        write_json(self.stub / "jobs.json", CANONICAL_JOBS)
        dst = self.tmp / name / ".openclaw"
        shutil.copytree(self.base, dst)
        return dst

    def run_conv(self, root, phase="convert"):
        env = dict(os.environ)
        env["HOME"] = str(Path(root).parent)
        env["PATH"] = str(self.stub) + os.pathsep + env.get("PATH", "")
        env["STUB_BOX"] = str(root)
        env["STUB_JOBS"] = str(self.stub / "jobs.json")
        for key in ("STUB_DELETE_SLEEP", "STUB_MUTATE_MEMORY", "STUB_NO_DELETE",
                    "OC_CONVERT_DELETE_TIMEOUT", "OC_CONVERT_DELETE_POLL_SECONDS",
                    "OC_CONVERT_DELETE_POLL_INTERVAL"):
            env.pop(key, None)
        return subprocess.run(
            [sys.executable, "-I", str(CONVERTER), "--root", str(root),
             "--apply", "--phase", phase],
            capture_output=True, text=True, timeout=600, env=env)

    def mac_shape_custom(self, root):
        """Rerun3 Mac shape: custom folder present, no table row, head unregistered."""
        depts = Path(root) / "workspace" / "departments"
        folder = depts / CUSTOM_SLUG
        folder.mkdir(parents=True, exist_ok=True)
        (folder / ".department-container").write_text("", encoding="utf-8")
        (folder / "README.md").write_text("# Daily briefings (client custom)\n", encoding="utf-8")
        (folder / "notes").mkdir(exist_ok=True)
        (folder / "notes" / "morning.md").write_text("client morning notes\n", encoding="utf-8")
        # Shared core everywhere heads read (F2 layout), so heads proof is not
        # the blocker under test.
        core = {
            "AGENTS.md": "# Shared rules\n" + "shared core line\n" * 400,
            "TOOLS.md": "# Tools\n" + "tool line\n" * 200,
            "USER.md": "# User\n" + "user line\n" * 100,
        }
        for dept_folder in depts.iterdir():
            if dept_folder.is_dir():
                for name, text in core.items():
                    if not (dept_folder / name).exists():
                        (dept_folder / name).write_text(text, encoding="utf-8")
        # CEO workspace (canonical <root>/workspace) and the general head's
        # legacy workspace hold the same core, as on the real Mac (F2 shape).
        for name, text in core.items():
            (Path(root) / "workspace" / name).write_text(text, encoding="utf-8")
        general_ws = depts / "operations-delivery" / "general-task"
        general_ws.mkdir(parents=True, exist_ok=True)
        for name, text in core.items():
            (general_ws / name).write_text(text, encoding="utf-8")
        # Declare the custom department in build state, exactly as a client
        # build record does. No agents.entries row for the custom head yet.
        state_path = Path(root) / "workspace" / ".workforce-build-state.json"
        state = json.loads(state_path.read_text())
        state["customDepartments"] = [{"slug": CUSTOM_SLUG, "name": "Daily Briefings"}]
        write_json(state_path, state)
        return folder

    def test_custom_dept_without_table_row_converts_and_stays_untouched(self):
        # C1F supersedes the G1 no-touch rule for kept custom heads: the
        # folder keeps its client files byte-identical, but the head's own
        # SOUL/MEMORY (and marker IDENTITY) are written from a derived row.
        root = self.fresh("custom")
        folder = self.mac_shape_custom(root)
        before = tree_hashes(folder)
        proc = self.run_conv(root)
        out = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, out)
        self.assertIn("STATUS=consolidated", out)
        self.assertNotIn("CORE-05 wrote none", out)
        after = tree_hashes(folder)
        for rel, digest in before.items():
            if rel in ("SOUL.md", "MEMORY.md", "IDENTITY.md"):
                continue
            self.assertEqual(after.get(rel), digest,
                             "client file changed: %s" % rel)
        self.assertTrue((folder / "SOUL.md").is_file())
        self.assertTrue((folder / "MEMORY.md").is_file())
        entries = json.loads((Path(root) / "openclaw.json").read_text())["agents"]["entries"]
        self.assertIn(CUSTOM_ID, entries, "custom head must still register")
        self.assertIn("dept-creative-media", entries, "shipped heads unaffected")

    def test_add_phase_custom_dept_without_table_row_never_fails(self):
        root = self.fresh("custom-add")
        folder = self.mac_shape_custom(root)
        before = tree_hashes(folder)
        proc = self.run_conv(root, phase="add")
        out = proc.stdout + proc.stderr
        self.assertNotIn("STATUS=failed", out)
        self.assertNotIn("CORE-05 wrote none", out)
        after = tree_hashes(folder)
        for rel, digest in before.items():
            if rel in ("SOUL.md", "MEMORY.md", "IDENTITY.md"):
                continue
            self.assertEqual(after.get(rel), digest,
                             "client file changed in add phase: %s" % rel)
        self.assertTrue((folder / "SOUL.md").is_file())
        self.assertTrue((folder / "MEMORY.md").is_file())

    def test_shipped_head_with_no_written_files_still_fails(self):
        """Strictness kept: shipped row, write_head_files raises -> no files."""
        import importlib.util
        spec = importlib.util.spec_from_file_location("cc_g1", str(CONVERTER))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        original = module.agent_files.write_head_files

        def boom(*_args, **_kwargs):
            raise ValueError("simulated CORE-05 failure for shipped head")

        module.agent_files.write_head_files = boom
        try:
            written = module._head_own_files(
                None,
                {"id": "dept-creative-media", "department": "creative-media",
                 "name": "Creative & Media", "workspace": "/tmp/unused"})
        finally:
            module.agent_files.write_head_files = original
        self.assertEqual(written, [])
        with self.assertRaises(module.HeadFilesFailed):
            module._require_head_files("dept-creative-media", written)


if __name__ == "__main__":
    unittest.main(verbosity=2)
