#!/usr/bin/env python3
"""XMAS-U8: custom agents (registered, NOT a department) keep their OWN
AGENTS.md / TOOLS.md / USER.md -- never replaced by the shared core.

2026-12-31 unify-replaces-custom-agent-agents-md: the update's unify step
replaced a custom agent's own 40-line AGENTS.md with the 2,409-line shared core
(backup AGENTS.md.bak-unify-<sha8> from core_ceo_repair.unify_shared). Rule
("not sure = custom"): a workspace is a department workspace only when its
agent id starts with dept-, or its workspace is the canonical/defaults one, or
its path is under a departments folder or the workspaces/command-center
container. Everything else registered is a custom agent and is skipped.

Covers the REAL code:
  * link_shared_core_files in update-skills.sh AND install.sh (extracted, run)
  * core_ceo_repair.unify_shared / shared_drift
  * consolidation-proof.shared_file_check and core_files._custom_agent_shared_skip

Hermetic: temp trees only, fake HOME. Never touches a real box.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "23-ai-workforce-blueprint" / "scripts"


def tree_hashes(p):
    p = Path(p)
    return {str(f.relative_to(p)): hashlib.sha256(f.read_bytes()).hexdigest()
            for f in sorted(p.rglob("*")) if f.is_file() and not f.is_symlink()}


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class LinkSharedCustomAgent(unittest.TestCase):
    def test_custom_agent_own_core_never_written_both_scripts(self):
        for src_name in ("update-skills.sh", "install.sh"):
            with self.subTest(script=src_name), tempfile.TemporaryDirectory() as tmp:
                sandbox = Path(tmp)
                home = sandbox / "home"
                ws = home / ".openclaw" / "workspace"
                ws.mkdir(parents=True)
                (ws / "AGENTS.md").write_text("# Shared agents\n" + "rule\n" * 200)
                (ws / "TOOLS.md").write_text("# Shared tools\n" + "tool\n" * 50)
                (ws / "USER.md").write_text("# Shared user\n")
                dept = ws / "departments" / "creative-media"
                dept.mkdir(parents=True)
                (dept / "IDENTITY.md").write_text("# dept\n")
                (dept / "AGENTS.md").write_text("OLD DEPT AGENTS\n" + "old\n" * 30)
                custom = home / ".openclaw" / "agents" / "staff-support"
                custom.mkdir(parents=True)
                (custom / "IDENTITY.md").write_text("# staff support\n")
                (custom / "AGENTS.md").write_text(
                    "# Staff Support\n\n## fleet_check\nrun fleet_check first\n" + "x\n" * 20)
                (custom / "TOOLS.md").write_text("staff tools only\n")
                (custom / "USER.md").write_text("staff user notes\n")
                scanbot = home / ".openclaw" / "workspaces" / "helper-bot"
                scanbot.mkdir(parents=True)
                (scanbot / "IDENTITY.md").write_text("# helper bot\n")
                (scanbot / "AGENTS.md").write_text("helper bot own agents\n" + "h\n" * 30)
                cfg = {"agents": {"defaults": {"workspace": str(ws)}, "entries": {
                    "main": {"workspace": str(ws)},
                    "dept-creative-media": {"workspace": str(dept)},
                    "staff-support": {"workspace": str(custom)},
                    "helper-bot": {"workspace": str(scanbot)},
                }}}
                (home / ".openclaw" / "openclaw.json").write_text(json.dumps(cfg))
                before_custom, before_scan = tree_hashes(custom), tree_hashes(scanbot)
                lines = (REPO / src_name).read_text().splitlines()
                start = next(i for i, l in enumerate(lines)
                             if l.startswith("link_shared_core_files() {"))
                end = next(i for i in range(start, len(lines)) if lines[i] == "}")
                runner = sandbox / "run.sh"
                runner.write_text(
                    "note() { printf '%s\\n' \"$*\"; }\n"
                    "warn() { printf 'WARN %s\\n' \"$*\" >&2; }\n"
                    + "\n".join(lines[start:end + 1])
                    + "\nSKILLS_DIR=\"$HOME/.openclaw/skills\"\nexport SKILLS_DIR\n"
                      "link_shared_core_files \"$@\"\n")
                env = dict(os.environ)
                env["HOME"] = str(home)
                env["OC_JSON"] = str(home / ".openclaw" / "openclaw.json")
                env.pop("COMPANY_SLUG", None)
                proc = subprocess.run(["bash", str(runner), str(ws)], capture_output=True,
                                      text=True, timeout=300, env=env, cwd=str(sandbox))
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                self.assertEqual(tree_hashes(custom), before_custom,
                                 src_name + ": wrote inside a custom agent workspace")
                self.assertEqual(tree_hashes(scanbot), before_scan,
                                 src_name + ": wrote inside a scan-found custom agent workspace")
                self.assertEqual((dept / "AGENTS.md").read_text(), (ws / "AGENTS.md").read_text(),
                                 src_name + ": department head was not synced")
                self.assertTrue(list(dept.glob("AGENTS.md.bak-unify-*")),
                                src_name + ": department backup missing")
                self.assertIn("SKIP (custom agent", proc.stdout + proc.stderr)
                # repeat run: custom untouched, department unchanged, no churn
                before_dept = tree_hashes(dept)
                proc2 = subprocess.run(["bash", str(runner), str(ws)], capture_output=True,
                                       text=True, timeout=300, env=env, cwd=str(sandbox))
                self.assertEqual(proc2.returncode, 0, proc2.stdout + proc2.stderr)
                self.assertEqual(tree_hashes(custom), before_custom)
                self.assertEqual(tree_hashes(dept), before_dept)


class RepairUnifyCustomAgent(unittest.TestCase):
    def test_unify_shared_skips_custom_agent_and_custom_department(self):
        repair = load_module("u8_repair", SCRIPTS / "core_ceo_repair.py")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            oc = root / ".openclaw"
            ws = oc / "workspace"
            ws.mkdir(parents=True)
            for n, body in (("AGENTS.md", "CANON AGENTS\n" + "a\n" * 10),
                            ("TOOLS.md", "CANON TOOLS\n"), ("USER.md", "CANON USER\n")):
                (ws / n).write_text(body)
            dept = ws / "departments" / "creative-media"
            dept.mkdir(parents=True)
            (dept / "IDENTITY.md").write_text("d\n")
            (dept / "AGENTS.md").write_text("DEPT OLD AGENTS\n")
            custom = root / "staff-support"
            custom.mkdir()
            own = {"AGENTS.md": "# Staff Support\n## fleet_check\n",
                   "TOOLS.md": "staff tools\n", "USER.md": "staff user\n"}
            for n, t in own.items():
                (custom / n).write_text(t)
            cdept = ws / "departments" / "acme-print"
            cdept.mkdir(parents=True)
            (cdept / "IDENTITY.md").write_text("c\n")
            cdept_agents = "CLIENT CUSTOM DEPT AGENTS\n" + "z\n" * 20
            (cdept / "AGENTS.md").write_text(cdept_agents)
            cfg = {"agents": {"entries": {
                "main": {"workspace": str(ws)},
                "dept-creative-media": {"workspace": str(dept)},
                "dept-acme-print": {"workspace": str(cdept)},
                "staff-support": {"workspace": str(custom)},
            }}}
            state = {"company": {"agentNames": {}},
                     "departments": [{"slug": "acme-print", "name": "Acme Print"}],
                     "customDepartments": [{"slug": "acme-print", "name": "Acme Print"}]}
            keep = repair.CEO_WS
            old = os.environ.get("OC_REPAIR_LINK_GUARD")
            repair.CEO_WS = lambda: ws
            os.environ["OC_REPAIR_LINK_GUARD"] = "reject"
            try:
                changed = [str(Path(c)) for c in repair.unify_shared(root, cfg, state)]
                for n, t in own.items():
                    self.assertEqual((custom / n).read_text(), t,
                                     "custom agent overwritten: " + n)
                self.assertFalse(list(custom.glob("*.bak-unify-*")))
                self.assertEqual((cdept / "AGENTS.md").read_text(), cdept_agents,
                                 "custom department head overwritten")
                self.assertEqual((dept / "AGENTS.md").read_bytes(),
                                 (ws / "AGENTS.md").read_bytes(),
                                 "department head not synced")
                self.assertTrue(list(dept.glob("AGENTS.md.bak-unify-*")))
                self.assertNotIn(str(custom / "AGENTS.md"), changed)
                self.assertIn(str(dept / "AGENTS.md"), changed)
                self.assertEqual(repair.shared_drift(root, cfg, state), [],
                                 "custom agent must not read as drift")
                self.assertEqual(repair.unify_shared(root, cfg, state), [],
                                 "repeat run must change nothing")
            finally:
                repair.CEO_WS = keep
                if old is None:
                    os.environ.pop("OC_REPAIR_LINK_GUARD", None)
                else:
                    os.environ["OC_REPAIR_LINK_GUARD"] = old


class SharedChecksExemptCustomAgents(unittest.TestCase):
    def test_shared_file_check_and_not_shared_skip_custom_only(self):
        proof = load_module("u8_proof", REPO / "scripts" / "consolidation-proof.py")
        files = load_module("u8_corefiles", SCRIPTS / "core_files.py")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / ".openclaw"
            ws = root / "workspace"
            ws.mkdir(parents=True)
            shared = {"AGENTS.md": "CANON A\n", "TOOLS.md": "CANON T\n", "USER.md": "CANON U\n"}
            for n, t in shared.items():
                (ws / n).write_text(t)
            custom = Path(tmp) / "staff-support"
            custom.mkdir()
            for n in shared:
                (custom / n).write_text("staff own " + n + "\n")
            dept = ws / "departments" / "creative-media"
            dept.mkdir(parents=True)
            for n, t in shared.items():
                (dept / n).write_text(t)
            (dept / "AGENTS.md").write_text("DEPT DRIFTED AGENTS\n")
            cfg = {"agents": {"defaults": {"workspace": str(ws)}, "entries": {
                "main": {"workspace": str(ws)},
                "dept-creative-media": {"workspace": str(dept)},
                "staff-support": {"workspace": str(custom)},
            }}}
            old = proof.openclaw_root
            proof.openclaw_root = lambda: root
            try:
                differing, missing, checked = proof.shared_file_check(cfg)
            finally:
                proof.openclaw_root = old
            self.assertIn("dept-creative-media", differing,
                          "department drift must still be caught")
            self.assertNotIn("staff-support", differing,
                             "custom agent own files must not count as differing")
            self.assertEqual(missing, [])
            self.assertFalse(files._custom_agent_shared_skip(
                "dept-creative-media", dept, cfg))
            self.assertFalse(files._custom_agent_shared_skip("main", ws, cfg))
            self.assertTrue(files._custom_agent_shared_skip("staff-support", custom, cfg))


if __name__ == "__main__":
    unittest.main(verbosity=2)
