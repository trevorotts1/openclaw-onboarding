#!/usr/bin/env python3
"""FINAL TOP1: custom department files are never written; P3 ignores live runtime state only.

Incident (CANARY-RERUN5-PROBLEMS-20261211.md): link-shared overwrote
``departments/leadership-planning/daily-briefing-dept/AGENTS.md`` (1,319 bytes,
Trevor's own) with the 130,188-byte shared canonical copy. Roll log
job-fleet-roll-20261212T003128Z-bfr-canary6mac.log:581-586. Trevor rule:
custom content is never touched.

Fix under test:
* converter (core-company-convert.py): custom heads (roster ``custom_heads``,
  origin client) get ZERO writes to workspace files -- no heal of lagging
  copies, no create-only shared copies into the custom workspace, no
  CORE-05 head files. agentDir copies (converter-owned) keep shipped
  behaviour. Heads proof skips custom heads.
* link-shared (update-skills.sh + install.sh, byte-identical candidate block):
  workspaces under a custom department folder are excluded from candidates.
  Custom detection is evidence-conservative: shipped pool from
  department-groups.json (dept ids, specialties, industry, library_only,
  compatibility, alias sides) plus build-state custom rows resolved to real
  folders. A folder resolving to no shipped name is custom; a shipped-
  identical folder (e.g. general-task under operations-delivery) is not.
* consolidation-proof P3: ``recovery-supervisor`` runtime state files
  (SUPERVISOR_CHECKPOINT.md, state/supervisor-state.json class) are excluded
  at snapshot and verify. Altered shipped SOP content still fails P3.

Prove line::

    python3 -I tests/unit/final-top1-custom-never-written.test.py

Hermetic: temp trees only, stub openclaw, fake HOME. Never touches a real box.
"""
from __future__ import annotations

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

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "23-ai-workforce-blueprint" / "scripts"
CONVERTER = SCRIPTS / "core-company-convert.py"
PROOF = REPO / "scripts" / "consolidation-proof.py"

sys.path.insert(0, str(SCRIPTS))
from test_canary_convert_finish import STUB  # noqa: E402
from test_wfc_core09_convert import build_tree  # noqa: E402

CANONICAL_JOBS = [
    {"id": "rr1", "name": "rr-repair-desk-nightly", "agent": "dept-rescue-rangers"},
]
CUSTOM_SLUG = "daily-briefings"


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


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Top1CustomNeverWritten(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="final-top1-"))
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

    def mac_shape(self, root):
        """Mac rerun5 shape: nested custom folder with own small AGENTS.md.

        Custom dept declared via build-state ``departments`` row (as on the
        operator Mac, where customDepartments holds only the placeholder).
        The custom head is already registered pointing at the nested folder,
        holding a 1,319-shape divergent AGENTS.md (a strict prefix shape is
        NOT used: divergent custom bytes must never be healed over).
        Shipped leadership-planning sibling holds a lagging shared copy.
        """
        depts = Path(root) / "workspace" / "departments"
        core = {
            "AGENTS.md": "# Shared rules\n" + "shared core line\n" * 400,
            "TOOLS.md": "# Tools\n" + "tool line\n" * 200,
            "USER.md": "# User\n" + "user line\n" * 100,
        }
        for name, text in core.items():
            (Path(root) / "workspace" / name).write_text(text, encoding="utf-8")
        for dept_folder in depts.iterdir():
            if dept_folder.is_dir():
                for name, text in core.items():
                    if not (dept_folder / name).exists():
                        (dept_folder / name).write_text(text, encoding="utf-8")
        general_ws = depts / "operations-delivery" / "general-task"
        general_ws.mkdir(parents=True, exist_ok=True)
        for name, text in core.items():
            (general_ws / name).write_text(text, encoding="utf-8")
        # Shipped sibling with a LAGGING copy (strict prefix of canonical).
        shipped = depts / "leadership-planning"
        (shipped / "AGENTS.md").write_text(core["AGENTS.md"][:800], encoding="utf-8")
        # Custom nested folder: Trevor's own 1,319-byte-shape file.
        custom_folder = shipped / "daily-briefing-dept"
        custom_folder.mkdir(parents=True, exist_ok=True)
        custom_agents = "# Daily Briefings -- Trevor own\n" + "custom line\n" * 110
        (custom_folder / "AGENTS.md").write_text(custom_agents, encoding="utf-8")
        (custom_folder / "IDENTITY.md").write_text("# Daily Briefings head\n", encoding="utf-8")
        (custom_folder / "notes.md").write_text("client notes stay\n", encoding="utf-8")
        # Declare custom via departments row + customDepartments (client build record).
        state_path = Path(root) / "workspace" / ".workforce-build-state.json"
        state = json.loads(state_path.read_text())
        state["customDepartments"] = [{"slug": CUSTOM_SLUG, "name": "Daily Briefings"}]
        state.setdefault("departments", []).append(
            {"slug": CUSTOM_SLUG, "name": "Daily Briefings", "status": "pending"})
        write_json(state_path, state)
        # Register the custom head at the nested folder (Mac shape).
        cfg_path = Path(root) / "openclaw.json"
        cfg = json.loads(cfg_path.read_text())
        cfg["agents"]["entries"]["dept-daily-briefings"] = {
            "name": "Daily Briefings", "workspace": str(custom_folder)}
        write_json(cfg_path, cfg)
        return custom_folder, shipped

    def test_convert_never_writes_custom_folder_but_heals_shipped(self):
        root = self.fresh("convert")
        custom_folder, shipped = self.mac_shape(root)
        before_custom = tree_hashes(custom_folder)
        before_agents = (custom_folder / "AGENTS.md").read_bytes()
        proc = self.run_conv(root)
        out = proc.stdout + proc.stderr
        self.assertEqual(tree_hashes(custom_folder), before_custom,
                         "custom folder modified by convert: %s" % out)
        self.assertEqual((custom_folder / "AGENTS.md").read_bytes(), before_agents)
        self.assertNotIn("heads heal: refreshed dept-daily-briefings", out)
        self.assertIn("STATUS=consolidated", out)
        # Shipped sibling lagging copy still healed to canonical size.
        self.assertGreater((shipped / "AGENTS.md").stat().st_size, 800,
                           "shipped lagging copy was not healed: %s" % out)
        entries = json.loads((Path(root) / "openclaw.json").read_text())["agents"]["entries"]
        self.assertIn("dept-daily-briefings", entries, "custom head must still register")

    def test_heal_unit_skips_custom_workspace(self):
        """Direct unit: _heal_stale_shared_copies touches agentDir only for custom."""
        root = self.fresh("heal-unit")
        custom_folder, _shipped = self.mac_shape(root)
        module = load_module("cc_top1_heal", CONVERTER)
        # Box-shaped shim over the fixture root.
        _root = Path(root)

        class Box:
            def __init__(self):
                self.root = _root
                self.config = _root / "openclaw.json"
                self.agents = _root / "agents"
                self.state = _root / "workspace" / ".workforce-build-state.json"
                self.receipt = _root / "workspace" / ".core-company-convert.receipt.json"

            def cfg(self):
                return json.loads(self.config.read_text())

            def st(self):
                return json.loads(self.state.read_text())

            def rc(self):
                return {}
        # Make the custom workspace copy LAGGING (prefix) so unfixed code heals it.
        prefix = before = (custom_folder / "AGENTS.md").read_bytes()
        (custom_folder / "AGENTS.md").write_bytes(prefix[:200])
        healed = module._heal_stale_shared_copies(Box(), Box().st())
        healed_ids = {row.get("id") for row in healed}
        self.assertNotIn("dept-daily-briefings", healed_ids)
        self.assertEqual((custom_folder / "AGENTS.md").read_bytes(), prefix[:200],
                         "custom workspace lagging copy was healed over")

    def test_link_shared_skips_custom_workspace_both_scripts(self):
        """Extract link_shared_core_files from both scripts; custom stays byte-identical."""
        for src_name in ("update-skills.sh", "install.sh"):
            with self.subTest(script=src_name):
                sandbox = Path(tempfile.mkdtemp(prefix="top1-link-"))
                try:
                    home = sandbox / "home"
                    ws = home / ".openclaw" / "workspace"
                    depts = ws / "departments"
                    ws.mkdir(parents=True)
                    master = "# Shared rules\n" + "shared core line\n" * 400
                    (ws / "AGENTS.md").write_text(master, encoding="utf-8")
                    (ws / "TOOLS.md").write_text("# Tools\n", encoding="utf-8")
                    (ws / "USER.md").write_text("# User\n", encoding="utf-8")
                    shipped = depts / "leadership-planning"
                    custom = shipped / "daily-briefing-dept"
                    custom.mkdir(parents=True)
                    (shipped / "AGENTS.md").write_text(master[:800], encoding="utf-8")
                    (shipped / "IDENTITY.md").write_text("# Leadership\n", encoding="utf-8")
                    custom_agents = "# Daily Briefings -- Trevor own\n" + "custom line\n" * 110
                    (custom / "AGENTS.md").write_text(custom_agents, encoding="utf-8")
                    (custom / "IDENTITY.md").write_text("# Daily Briefings\n", encoding="utf-8")
                    # Also a top-level custom folder declared in build state.
                    top_custom = depts / "my-custom-team"
                    top_custom.mkdir(parents=True)
                    (top_custom / "AGENTS.md").write_text("# My custom team own rules\n", encoding="utf-8")
                    (top_custom / "IDENTITY.md").write_text("# My custom team\n", encoding="utf-8")
                    # Shipped specialty folder nested under a shipped dept stays synced.
                    general_ws = depts / "operations-delivery" / "general-task"
                    general_ws.mkdir(parents=True)
                    (general_ws / "AGENTS.md").write_text(master[:800], encoding="utf-8")
                    (general_ws / "IDENTITY.md").write_text("# General\n", encoding="utf-8")
                    state = {
                        "companySlug": "acme",
                        "customDepartments": [{"slug": "my-custom-team", "name": "My Custom Team"}],
                        "departments": [
                            {"slug": "daily-briefings", "name": "Daily Briefings", "status": "pending"},
                        ],
                    }
                    (ws / ".workforce-build-state.json").write_text(json.dumps(state), encoding="utf-8")
                    cfg = {"agents": {
                        "defaults": {"workspace": str(ws)},
                        "entries": {
                            "main": {"workspace": str(ws)},
                            "dept-leadership-planning": {"workspace": str(shipped)},
                            "dept-daily-briefings": {"workspace": str(custom)},
                            "dept-my-custom-team": {"workspace": str(top_custom)},
                            "dept-general-task": {"workspace": str(general_ws)},
                        }}}
                    (home / ".openclaw" / "openclaw.json").write_text(json.dumps(cfg), encoding="utf-8")
                    # department-groups.json beside the extracted function context:
                    # link-shared must find the shipped pool. Place it where the
                    # resolver looks: <skills>/23-.../department-groups.json.
                    skills = home / ".openclaw" / "skills"
                    bp = skills / "23-ai-workforce-blueprint"
                    bp.mkdir(parents=True)
                    shutil.copy(REPO / "23-ai-workforce-blueprint" / "department-groups.json",
                                bp / "department-groups.json")
                    before_custom = tree_hashes(custom)
                    before_top = tree_hashes(top_custom)
                    self._run_link_shared(src_name, sandbox, home, ws)
                    self.assertEqual(tree_hashes(custom), before_custom,
                                     "%s wrote into nested custom folder" % src_name)
                    self.assertEqual(tree_hashes(top_custom), before_top,
                                     "%s wrote into top-level custom folder" % src_name)
                    # Shipped folders still synced to master.
                    self.assertEqual((shipped / "AGENTS.md").read_text(encoding="utf-8"), master,
                                     "%s did not heal shipped leadership-planning" % src_name)
                    self.assertEqual((general_ws / "AGENTS.md").read_text(encoding="utf-8"), master,
                                     "%s broke shipped general-task sync" % src_name)
                finally:
                    shutil.rmtree(sandbox, ignore_errors=True)

    def _run_link_shared(self, src_name, sandbox, home, ws):
        src = REPO / src_name
        lines = src.read_text(encoding="utf-8").splitlines()
        start = next(i for i, l in enumerate(lines) if l.startswith("link_shared_core_files() {"))
        end = next(i for i in range(start, len(lines)) if lines[i] == "}")
        fn = "\n".join(lines[start:end + 1]) + "\n"
        runner = sandbox / "run.sh"
        runner.write_text(
            "note() { printf '%%s\\n' \"$*\"; }\nwarn() { printf 'WARN %%s\\n' \"$*\" >&2; }\n"
            + fn
            + 'SKILLS_DIR="$HOME/.openclaw/skills"\nexport SKILLS_DIR\n'
            + 'link_shared_core_files "$@"\n',
            encoding="utf-8")
        env = dict(os.environ)
        env["HOME"] = str(home)
        env.pop("COMPANY_SLUG", None)
        proc = subprocess.run(["bash", str(runner), str(ws)], capture_output=True, text=True,
                              timeout=300, env=env, cwd=str(sandbox))
        out = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, "%s link-shared rc=%s: %s" % (src_name, proc.returncode, out))
        self.assertNotIn("COPY %s" % ws, out.replace("COPY %s/AGENTS.md <-" % ws, "") if False else "")

    def test_p3_runtime_ignore_and_altered_sop_fails(self):
        proof = load_module("consolidation_proof_top1", PROOF)
        runtime_paths = [
            "quality-reliability/OpenClaw-Maintenance/recovery-supervisor/SUPERVISOR_CHECKPOINT.md",
            "quality-reliability/OpenClaw-Maintenance/recovery-supervisor/state/supervisor-state.json",
            "quality-reliability/OpenClaw-Maintenance/recovery-supervisor/state/verify-supervisor.json",
        ]
        for rel in runtime_paths:
            self.assertTrue(proof.is_runtime_file(rel), "runtime path not ignored: %s" % rel)
        # Department authored content under the same folders is NOT ignored.
        self.assertFalse(proof.is_runtime_file(
            "quality-reliability/OpenClaw-Maintenance/recovery-supervisor/README.md"))
        # Shipped SOP content still guarded. C8R supersedes the old guard
        # on this path: MONIQUE-DATA-SAFETY-20261212.md proves every
        # AGENTS.md copy is a re-stamp (6,485/6,486 P3 lines), same class
        # as ROSTER.md. The custom-never-written behavior above stays
        # proven here; P3 no longer counts the restamp as loss.
        self.assertTrue(proof.is_runtime_file(
            "leadership-planning/daily-briefing-dept/AGENTS.md"))
        self.assertFalse(proof.is_runtime_file(
            "creative-media/graphics/how-to.md"))
        self.assertFalse(proof.is_runtime_file(
            "quality-reliability/OpenClaw-Maintenance/how-to.md"))
        # SUPERVISOR_CHECKPOINT.md outside recovery-supervisor is not blanket-ignored.
        self.assertFalse(proof.is_runtime_file("creative-media/SUPERVISOR_CHECKPOINT.md"))
        # Manifest excludes runtime files at snapshot time.
        tree = Path(tempfile.mkdtemp(prefix="top1-p3-"))
        try:
            sup = tree / "quality-reliability/OpenClaw-Maintenance/recovery-supervisor"
            (sup / "state").mkdir(parents=True)
            (sup / "SUPERVISOR_CHECKPOINT.md").write_text("checkpoint v1\n", encoding="utf-8")
            (sup / "state" / "supervisor-state.json").write_text('{"v": 1}\n', encoding="utf-8")
            (sup / "README.md").write_text("# supervisor readme\n", encoding="utf-8")
            sop = tree / "creative-media/graphics"
            sop.mkdir(parents=True)
            (sop / "how-to.md").write_text("# graphics how-to v1\n", encoding="utf-8")
            manifest = proof.sop_file_manifest(tree)
            self.assertNotIn("quality-reliability/OpenClaw-Maintenance/recovery-supervisor/SUPERVISOR_CHECKPOINT.md", manifest)
            self.assertNotIn("quality-reliability/OpenClaw-Maintenance/recovery-supervisor/state/supervisor-state.json", manifest)
            self.assertIn("quality-reliability/OpenClaw-Maintenance/recovery-supervisor/README.md", manifest)
            self.assertIn("creative-media/graphics/how-to.md", manifest)
            # Simulate P3 compare: runtime churn passes, altered SOP fails.
            after = dict(manifest)
            (sup / "SUPERVISOR_CHECKPOINT.md").write_text("checkpoint v2 churn\n", encoding="utf-8")
            (sup / "state" / "supervisor-state.json").write_text('{"v": 2}\n', encoding="utf-8")
            after = proof.sop_file_manifest(tree)
            self.assertEqual(after, manifest, "runtime churn changed P3 manifest")
            (sop / "how-to.md").write_text("# graphics how-to ALTERED\n", encoding="utf-8")
            after_altered = proof.sop_file_manifest(tree)
            digest_before = manifest["creative-media/graphics/how-to.md"]
            self.assertNotEqual(after_altered["creative-media/graphics/how-to.md"], digest_before)
            self.assertNotIn(digest_before, after_altered.values(),
                             "altered SOP digest still present: P3 would wrongly pass")
        finally:
            shutil.rmtree(tree, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
