#!/usr/bin/env python3
"""Fable PR L: converter operating faults (L1 to L3).

  L1  _cap_check refusal names the exact supported command
      (scripts/oc-sqlite-store-cap.py) and that it does one gateway restart;
      it exits refused and never runs the apply itself.
  L2  the root refusal names running as the box user, including the
      container form docker exec -i -u node -e HOME=/data <container> ...;
      folds print one flushed progress line per agent.
  L3  heads proof on freshly added heads and dept-general-task/TOOLS.md:
      a head with NO workspace shared copy gets the reference written before
      the proof (a box with 4 new heads); a reference that is older than the
      updater-refreshed departmental canon is not used (dept-general-task/TOOLS.md
      on a client box).

Run: python3 -I tests/unit/dec21-fable-l-converter-faults.test.py
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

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
SHARED = ("AGENTS.md", "TOOLS.md", "USER.md")

def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2), encoding="utf-8")

def load_converter():
    spec = importlib.util.spec_from_file_location("conv_fable_l", CONVERTER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

class _BoxFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="fable-l-"))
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
        # Shaped folders + the board a real box carries (prove 3/5/9).
        from test_core_ceo_routing import make_cc_db
        from test_r1_retired_folders import make_agent_folder
        make_cc_db(dst)
        for aid in json.loads((dst / "openclaw.json").read_text())["agents"]["entries"]:
            if aid.startswith("dept-") and aid not in (
                    "dept-rescue-rangers", "dept-presentations", "dept-podcast",
                    "dept-master-orchestrator"):
                make_agent_folder(dst, aid)
        return dst

    def run_conv(self, root):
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
             "--apply", "--phase", "convert"],
            capture_output=True, text=True, timeout=600, env=env)

    def receipt(self, root):
        return json.loads((Path(root) / "workspace"
                           / ".core-company-convert.receipt.json").read_text())

class L1CapRefusal(_BoxFixture):
    def cap_stub(self, root, code=10):
        cap = Path(root) / "scripts" / "oc-sqlite-store-cap.py"
        cap.parent.mkdir(parents=True, exist_ok=True)
        log = Path(root) / "cap-argv.log"
        cap.write_text(
            "import sys\n"
            "open(%r, 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"
            "raise SystemExit(%d)\n" % (str(log), code), encoding="utf-8")
        return log

    def test_refusal_names_command_and_restart_and_never_runs_apply(self):
        root = self.fresh("cap10")
        log = self.cap_stub(root, 10)
        proc = self.run_conv(root)
        out = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 2, out)
        self.assertIn("STATUS=refused", out)
        self.assertIn("database limit (cap check code 10)", out)
        self.assertIn("scripts/oc-sqlite-store-cap.py", out)
        self.assertIn("gateway restart", out)
        # the converter only ever asked for --check; it never ran the tool to apply
        calls = log.read_text().splitlines()
        self.assertTrue(calls, "cap tool was never invoked")
        for line in calls:
            self.assertIn("--check", line)
            self.assertNotIn("--apply", line)
            self.assertNotIn("--no-restart", line)

    def test_not_bundled_refusal_still_names_the_command(self):
        root = self.fresh("capmissing")
        (Path(root) / "scripts" / "oc-sqlite-store-cap.py").unlink(missing_ok=True)
        proc = self.run_conv(root)
        out = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 2, out)
        self.assertIn("database limit (cap check not bundled)", out)
        self.assertIn("scripts/oc-sqlite-store-cap.py", out)
        self.assertIn("gateway restart", out)

class L2RootAndProgress(_BoxFixture):
    def test_root_refusal_names_box_user_and_container_exec(self):
        m = load_converter()
        root = self.fresh("root")
        old = m.is_root
        m.is_root = lambda: True
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                rc = m.main(["--root", str(root), "--apply", "--phase", "convert"])
        finally:
            m.is_root = old
        out = buf.getvalue()
        self.assertEqual(rc, 2, out)
        self.assertIn("STATUS=refused", out)
        self.assertIn("run as the box user", out)
        self.assertIn("docker exec -i -u node -e HOME=/data <container>", out)
        self.assertIn("running as root", out)

    def test_preconditions_carries_the_same_guidance(self):
        m = load_converter()
        box = m.Box(self.tmp)
        old = m.is_root
        m.is_root = lambda: True
        try:
            msg = m.preconditions(box, {})
        finally:
            m.is_root = old
        self.assertIn("run as the box user", msg)
        self.assertIn("docker exec -i -u node -e HOME=/data", msg)

    def test_one_progress_line_per_folded_agent(self):
        root = self.fresh("foldprogress")
        proc = self.run_conv(root)
        out = proc.stdout
        self.assertEqual(proc.returncode, 0, out + proc.stderr)
        self.assertIn("STATUS=consolidated", out)
        retired = [r["id"] for r in self.receipt(root).get("retired") or []
                   if r.get("done")]
        self.assertTrue(retired)
        for agent_id in retired:
            self.assertRegex(out, r"fold %s -> dept-[a-z-]+: ok after \d+s" % agent_id)

class L3HeadsProof(_BoxFixture):
    def _ceo_only_agents(self, root, core):
        home = Path(root).parent
        ceo_ws = home / "clawd"
        ceo_ws.mkdir(parents=True, exist_ok=True)
        (ceo_ws / "AGENTS.md").write_text(core["AGENTS.md"], encoding="utf-8")
        cfg = json.loads((Path(root) / "openclaw.json").read_text())
        cfg["agents"]["entries"]["main"]["workspace"] = str(ceo_ws)
        write_json(Path(root) / "openclaw.json", cfg)
        # CEO agentDir holds no shared files: the CEO workspace is the only source
        for name in SHARED:
            (Path(root) / "agents" / "main" / name).unlink(missing_ok=True)
        return cfg

    def test_new_head_without_workspace_copy_gets_reference_and_consolidates(self):
        """4 new heads had NO workspace shared copy; the proof
        fell back to the agentDir copy and failed."""
        root = self.fresh("new-heads")
        core = {"AGENTS.md": "# CEO canonical AGENTS\n" + "rule line\n" * 600,
                "TOOLS.md": "# canonical tools\n" + "tool line\n" * 200,
                "USER.md": "# canonical user\n" + "user line\n" * 80}
        cfg = self._ceo_only_agents(root, core)
        # the template candidate (first agentDir holding all three) is a STALE stub
        stale = {"AGENTS.md": "# STALE agentDir AGENTS\n" + "old agent\n" * 100,
                 "TOOLS.md": "# STALE agentDir TOOLS\n" + "old tool\n" * 100,
                 "USER.md": "# STALE agentDir USER\n" + "old user\n" * 50}
        tpl = Path(root) / "agents" / "dept-creative-media"
        tpl.mkdir(parents=True, exist_ok=True)
        for name, text in stale.items():
            (tpl / name).write_text(text, encoding="utf-8")
        # no department workspace has a shared copy at all (fresh layout)
        for folder in (Path(root) / "workspace" / "departments").rglob("*"):
            if folder.is_dir():
                for name in SHARED:
                    (folder / name).unlink(missing_ok=True)
        cfg = json.loads((Path(root) / "openclaw.json").read_text())
        personal = Path(root) / "workspace" / "departments" / "personal-assistance"
        cfg["agents"]["entries"]["dept-personal-assistance"] = {
            "name": "Head Of Personal Assistance",
            "workspace": str(personal),
            "agentDir": str(Path(root) / "agents" / "dept-personal-assistance"),
        }
        write_json(Path(root) / "openclaw.json", cfg)
        proc = self.run_conv(root)
        out = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, out)
        self.assertIn("STATUS=consolidated", out)
        self.assertEqual((personal / "AGENTS.md").read_bytes(),
                         core["AGENTS.md"].encode(),
                         "new head workspace AGENTS.md was not written from the reference")
        healed = {row.get("id"): row for row in (self.receipt(root).get("heads_healed") or [])
                  if isinstance(row, dict)}
        self.assertIn("dept-personal-assistance", healed, out)
        self.assertIn("AGENTS.md", healed["dept-personal-assistance"].get("files") or {})

    def test_reference_older_than_updater_refreshed_canon_is_not_used(self):
        """dept-general-task/TOOLS.md on a client box; the
        reference copy (agentDir) was older than the updater-refreshed
        department copies."""
        root = self.fresh("gtools")
        core = {"AGENTS.md": "# core agents\n" + "a line\n" * 600,
                "TOOLS.md": "# core tools\n" + "t line\n" * 80,
                "USER.md": "# core user\n" + "u line\n" * 80}
        old_tools = "# tools\n" + "old tool line\n" * 200
        new_tools = old_tools + "## updater section\n" + "new tool line\n" * 100
        cfg = self._ceo_only_agents(root, core)
        depts = Path(root) / "workspace" / "departments"
        for folder in depts.iterdir():
            if not folder.is_dir():
                continue
            (folder / "AGENTS.md").write_text(core["AGENTS.md"], encoding="utf-8")
            (folder / "USER.md").write_text(core["USER.md"], encoding="utf-8")
            (folder / "TOOLS.md").write_text(new_tools, encoding="utf-8")
        gt_ws = depts / "operations-delivery" / "general-task"
        gt_ws.mkdir(parents=True, exist_ok=True)
        (gt_ws / "AGENTS.md").write_text(core["AGENTS.md"], encoding="utf-8")
        (gt_ws / "USER.md").write_text(core["USER.md"], encoding="utf-8")
        (gt_ws / "TOOLS.md").write_text(new_tools, encoding="utf-8")
        # every agentDir holds the OLD tools copy (template + heads)
        for ad in (Path(root) / "agents").iterdir():
            if not ad.is_dir():
                continue
            (ad / "TOOLS.md").write_text(old_tools, encoding="utf-8")
            if ad.name != "main":
                (ad / "AGENTS.md").write_text(core["AGENTS.md"], encoding="utf-8")
                (ad / "USER.md").write_text(core["USER.md"], encoding="utf-8")
        cfg = json.loads((Path(root) / "openclaw.json").read_text())
        cfg["agents"]["entries"]["dept-general-task"] = {
            "name": "Head Of General",
            "workspace": str(gt_ws),
            "agentDir": str(Path(root) / "agents" / "dept-general-task"),
        }
        write_json(Path(root) / "openclaw.json", cfg)
        proc = self.run_conv(root)
        out = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, out)
        self.assertIn("STATUS=consolidated", out)
        # the updater-refreshed canon is kept, never replaced by the old reference
        self.assertEqual((gt_ws / "TOOLS.md").read_bytes(), new_tools.encode())
        self.assertEqual((depts / "creative-media" / "TOOLS.md").read_bytes(),
                         new_tools.encode())

    def test_divergent_department_copy_is_not_promoted_to_reference(self):
        """Control: a newer divergent TOOLS copy (not the shipped canon) does
        not become the reference; the proof still fails on it."""
        root = self.fresh("divergent")
        core = {"AGENTS.md": "# core agents\n" + "a line\n" * 600,
                "TOOLS.md": "# core tools\n" + "t line\n" * 80,
                "USER.md": "# core user\n" + "u line\n" * 80}
        old_tools = "# tools\n" + "old tool line\n" * 200
        divergent = "# client custom tools\n" + "only this box\n" * 50
        cfg = self._ceo_only_agents(root, core)
        depts = Path(root) / "workspace" / "departments"
        for folder in depts.iterdir():
            if not folder.is_dir():
                continue
            (folder / "AGENTS.md").write_text(core["AGENTS.md"], encoding="utf-8")
            (folder / "USER.md").write_text(core["USER.md"], encoding="utf-8")
            (folder / "TOOLS.md").write_text(old_tools, encoding="utf-8")
        gt_ws = depts / "operations-delivery" / "general-task"
        gt_ws.mkdir(parents=True, exist_ok=True)
        (gt_ws / "AGENTS.md").write_text(core["AGENTS.md"], encoding="utf-8")
        (gt_ws / "USER.md").write_text(core["USER.md"], encoding="utf-8")
        (gt_ws / "TOOLS.md").write_text(old_tools, encoding="utf-8")
        (depts / "creative-media" / "TOOLS.md").write_text(divergent, encoding="utf-8")
        for ad in (Path(root) / "agents").iterdir():
            if ad.is_dir():
                (ad / "TOOLS.md").write_text(old_tools, encoding="utf-8")
        cfg = json.loads((Path(root) / "openclaw.json").read_text())
        cfg["agents"]["entries"]["dept-general-task"] = {
            "name": "Head Of General",
            "workspace": str(gt_ws),
            "agentDir": str(Path(root) / "agents" / "dept-general-task"),
        }
        write_json(Path(root) / "openclaw.json", cfg)
        proc = self.run_conv(root)
        out = proc.stdout + proc.stderr
        self.assertNotIn("STATUS=consolidated", out)
        self.assertIn("STATUS=retire-pending", out)
        self.assertEqual((depts / "creative-media" / "TOOLS.md").read_bytes(),
                         divergent.encode(), "divergent custom content was overwritten")

class U35PutBackAgent(_BoxFixture):
    """U35: an agent an earlier run retired that is live again was put back by somebody. It is not ours to
    retire a second time: the full pass marks its receipt row restored, as the consolidated exit already did."""

    AGENT, SHIPPED = "client-helper", "dept-audio"

    def entries(self, root):
        return json.loads((Path(root) / "openclaw.json").read_text())["agents"]["entries"]

    def put_live(self, root, agent_id, entry, folder=True):
        from test_r1_retired_folders import make_agent_folder
        cfg = json.loads((Path(root) / "openclaw.json").read_text())
        cfg["agents"]["entries"][agent_id] = entry
        write_json(Path(root) / "openclaw.json", cfg)
        if folder:
            make_agent_folder(root, agent_id)

    def entry(self, root, name):
        workspace = Path(root) / "workspace" / self.AGENT
        workspace.mkdir(exist_ok=True)
        return {"name": name, "workspace": str(workspace), "agentDir": str(Path(root) / "agents" / self.AGENT / "agent")}

    def row(self, root, agent_id):
        return next(r for r in self.receipt(root)["retired"] if r["id"] == agent_id)

    def retired_then_live_again(self, name, folder=True):
        """A converted box whose receipt retired AGENT; AGENT is live again with a new entry, and one shipped
        specialty came back too, so the next --apply has a fold to do and takes the full pass."""
        root = self.fresh(name)
        self.assertIn("STATUS=consolidated", self.run_conv(root).stdout)
        self.put_live(root, self.AGENT, self.entry(root, "Client Helper"))
        env = {"HOME": str(Path(root).parent), "PATH": str(self.stub) + os.pathsep + os.environ["PATH"],
               "STUB_BOX": str(root), "STUB_JOBS": str(self.stub / "jobs.json")}
        with mock.patch.dict(os.environ, env):
            conv = load_converter()
            box = conv.Box(root)
            receipt = box.rc()
            self.assertEqual(conv._fold_one(box, receipt, self.AGENT, "dept-marketing-growth")[0], "ok")
            conv.flush_receipt(box, receipt)
        self.assertNotIn(self.AGENT, self.entries(root))
        self.put_live(root, self.AGENT, self.entry(root, "Client Helper, Again"), folder=folder)
        self.put_live(root, self.SHIPPED, self.row(root, self.SHIPPED)["entry"])
        return root

    def test_put_back_agent_stays_and_the_same_run_finishes(self):
        root = self.retired_then_live_again("putback")
        archive = Path(self.row(root, self.AGENT)["archived_to"])
        proc = self.run_conv(root)
        out = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, out)
        self.assertIn("STATUS=consolidated", out)
        self.assertIn("receipt row marked restored: %s\n" % self.AGENT, out)
        self.assertEqual(self.entries(root)[self.AGENT], self.entry(root, "Client Helper, Again"))
        self.assertTrue((Path(root) / "agents" / self.AGENT / "agent").is_dir())
        self.assertTrue(archive.is_dir(), "the folder archived by the first retirement is gone")
        row = self.row(root, self.AGENT)
        self.assertEqual((row["done"], row["restored"]), (False, True), row)
        # a shipped specialty that came back is still ours: folded again, never marked restored
        self.assertNotIn(self.SHIPPED, self.entries(root))
        self.assertTrue(self.row(root, self.SHIPPED)["done"])
        # a second run changes nothing
        files = [Path(root) / "openclaw.json", Path(root) / "workspace" / ".core-company-convert.receipt.json"]
        before = [f.read_bytes() for f in files]
        self.assertIn("STATUS=consolidated", self.run_conv(root).stdout)
        self.assertEqual([f.read_bytes() for f in files], before)

    def test_entry_without_its_own_folder_is_a_lost_removal_and_still_fails(self):
        """Control: only the settings entry is back. Nothing shows the agent was put back, so the row stays
        retired, check 3 names it on every run and the entry is left alone."""
        root = self.retired_then_live_again("lost-removal", folder=False)
        for _ in range(2):  # the full pass, then the consolidated exit
            out = self.run_conv(root).stdout
            self.assertIn("STATUS=retire-pending", out)
            self.assertIn("%s: entry still in openclaw.json" % self.AGENT, out)
            self.assertIn(self.AGENT, self.entries(root))
            self.assertTrue(self.row(root, self.AGENT)["done"])

class U35ContentCurrentConvert(_BoxFixture):
    """U35: on the content-current path a due catch-up only archived folders, so a converted box whose
    Command Center lost a head stayed that way on every run. The convert step now follows it once."""

    FUNCS = ("_oc_bound_pin", "_registry_parity_ocjson", "_oc_root_dir", "_oc_already_converted",
             "_oc_retired_sweep_due", "_oc_retired_catchup_due", "_oc_repair_due",
             "_oc_catchup_pending_with_retired_marker", "_oc_run_retired_catchup", "_oc_cc_field",
             "oc_convert_core_company", "_c8_convert_before_gate_exit", "_oc_catchup_before_ghl_exit", "_content_current_exit",
             "_oc_convert_again_after_unify", "_oc_prove_deferred_zhe", "oc_resolve_workspace_announced",
             "oc_file_size_bytes", "link_shared_core_files")
    MAIN = (("  oc_convert_core_company convert", "  # WS20 step 7: own files"),
            ("  if link_shared_core_files; then", "  # v17.0.21: make roll-time activation"),
            ("  # ONB-UNIFYORDER: unification failed after the stamp", '  if [ "${_REASONING_GUARD_RC'))

    def content_current_exit(self, root):
        return self.updater(root, ["_content_current_exit"])

    def full_pass(self, root):
        """The real main() lines: convert, unify the shared files, exit-2 verdicts."""
        src = (REPO / "update-skills.sh").read_text(encoding="utf-8").splitlines()
        src, body = src[src.index("main() {"):], ["_CC_CONVERT_FATAL=no", "_SHAREDCORE_STATUS=ok", "full_pass() {"]
        for first, end in self.MAIN:
            start = next(i for i, line in enumerate(src) if line.startswith(first))
            body += src[start:next(i for i in range(start, len(src)) if src[i].startswith(end))]
        return self.updater(root, body + ["return 0; }", "full_pass"])

    def updater(self, root, body):
        src = (REPO / "update-skills.sh").read_text(encoding="utf-8").splitlines()
        lib = ["set -euo pipefail", "oc_core_files() { return 0; }", "oc_run_warn() { echo \"WARN $*\"; }", "wire_ghl_mcp() { return 0; }"] + [
            "%s() { return 0; }" % n for n in ("migrate_backups_out_of_departments", "_m5_marker_sweep",
                                               "oc_zhc_welcome_step", "frontdoor_final_verdict",
                                               "oc_dec8_record_cc_from_call")]
        for name in self.FUNCS:
            start = next(i for i, line in enumerate(src) if line.lstrip().startswith("%s() {" % name))
            indent = src[start][:len(src[start]) - len(src[start].lstrip())]
            lib += src[start:src.index(indent + "}", start) + 1]
        (self.tmp / "roll.log").unlink(missing_ok=True)
        path = self.tmp / "content-current.sh"
        path.write_text("\n".join(lib + body) + "\n", encoding="utf-8")
        env = dict(os.environ, HOME=str(Path(root).parent), PATH=str(self.stub) + os.pathsep + os.environ["PATH"],
                   STUB_BOX=str(root), STUB_JOBS=str(self.stub / "jobs.json"), OPENCLAW_ROOT=str(root),
                   OC_ROOT=str(root), OC_CONFIG=str(root), SKILLS_DIR=str(REPO), EXTRACTED_DIR="", ONBOARDING_DIR="",
                   LOG_FILE=str(self.tmp / "roll.log"), TEMP_EXTRACT=str(self.tmp / "x"), TEMP_ZIP=str(self.tmp / "z"))
        return subprocess.run(["bash", str(path)], capture_output=True, text=True, timeout=600, env=env)

    def test_catchup_is_followed_by_the_convert_that_reheads_the_board(self):
        import sqlite3
        root = self.fresh("content-current")
        first = self.run_conv(root)
        self.assertIn("STATUS=consolidated", first.stdout, first.stdout + first.stderr)
        retired = self.receipt(root)["retired"][0]["id"]
        left = Path(root) / "agents" / retired / "agent"
        left.mkdir(parents=True)
        (left / "keep.txt").write_text("left over\n", encoding="utf-8")
        board = Path(root).parent / "data" / "mission-control.db"

        def headless():
            with contextlib.closing(sqlite3.connect(str(board))) as db:
                return db.execute("SELECT COUNT(*) FROM workspaces WHERE head_agent_id IS NULL").fetchone()[0]
        self.assertEqual(headless(), 0)
        with contextlib.closing(sqlite3.connect(str(board))) as db:
            db.execute("UPDATE workspaces SET head_agent_id=NULL")
            db.commit()
        receipt = self.receipt(root)
        receipt["completed"] = False
        write_json(Path(root) / "workspace" / ".core-company-convert.receipt.json", receipt)
        proc = self.content_current_exit(root)
        out = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, out)
        self.assertFalse(left.parent.exists(), out)
        self.assertEqual(headless(), 0, "the convert step never re-headed the board: " + out)
        self.assertIs(self.receipt(root)["completed"], True, out)
        # nothing pending on the next clean rerun: no converter apply at all
        again = self.content_current_exit(root)
        self.assertNotIn("[core-company]", again.stdout + again.stderr)

    def stale_copy(self, name):
        """An unfinished converted box whose CEO got new rules in this run: one head still reads the old ones."""
        root = self.fresh(name)
        self.assertIn("STATUS=consolidated", self.run_conv(root).stdout)
        workspace = Path(root) / "workspace"
        for shared in SHARED:
            (workspace / shared).write_text("canonical %s\nrule of this run\nend\n" % shared, encoding="utf-8")
            (Path(root) / "agents" / "main" / shared).unlink()
        # the CEO's USER.md is a link, so the converter's own drift repair finds no canonical folder to copy from
        (workspace / "USER.md").rename(Path(root) / "owner.md")
        (workspace / "USER.md").symlink_to(Path(root) / "owner.md")
        copy = workspace / "departments" / "creative-media" / "AGENTS.md"
        copy.write_text("canonical AGENTS.md\nrule of the last run\nend\n", encoding="utf-8")
        receipt = self.receipt(root)
        receipt["completed"] = False
        write_json(workspace / ".core-company-convert.receipt.json", receipt)
        return root, copy

    def assert_finished(self, root, copy, out):
        self.assertIn("heads proof: shared copy differs from the CEO's: dept-creative-media/AGENTS.md", out)
        self.assertEqual(copy.read_bytes(), (Path(root) / "workspace" / "AGENTS.md").read_bytes(), out)
        receipt = self.receipt(root)
        self.assertEqual((receipt["completed"], receipt["pending"]), (True, {}), out)

    def test_heads_proof_that_unification_settles_does_not_fail_the_run(self):
        """The convert reads a copy the same run makes equal only later: the second pass finishes the box, and
        with it the receipt row of an agent somebody put back after its retirement."""
        from test_r1_retired_folders import make_agent_folder
        root, copy = self.stale_copy("heads-timing")
        aid, workspace = "client-helper", Path(root) / "workspace" / "client-helper"
        workspace.mkdir()
        for shared in SHARED:
            shutil.copy(Path(root) / "workspace" / shared, workspace / shared)
        cfg = json.loads((Path(root) / "openclaw.json").read_text())
        entry = {"name": "Client Helper", "workspace": str(workspace), "agentDir": str(Path(root) / "agents" / aid / "agent")}
        cfg["agents"]["entries"][aid] = entry
        write_json(Path(root) / "openclaw.json", cfg)
        make_agent_folder(root, aid)
        archive = Path(root) / "agents-retired" / aid
        archive.mkdir()
        receipt = self.receipt(root)
        receipt["retired"].append({"id": aid, "head": "dept-marketing-growth", "done": True, "archived_to": str(archive)})
        write_json(Path(root) / "workspace" / ".core-company-convert.receipt.json", receipt)

        proc = self.full_pass(root)
        out = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, out)
        self.assert_finished(root, copy, out)
        self.assertEqual((self.tmp / "roll.log").read_text().count("core-convert: STATUS="), 2, out)
        row = next(r for r in self.receipt(root)["retired"] if r["id"] == aid)
        self.assertEqual((row["done"], row["restored"]), (False, True), row)
        self.assertEqual(json.loads((Path(root) / "openclaw.json").read_text())["agents"]["entries"][aid], entry)
        self.assertTrue(archive.is_dir() and (Path(root) / "agents" / aid / "agent").is_dir())

    def test_content_current_path_has_the_same_second_pass(self):
        """No unify step runs on that path, and its fast repair may have just rewritten the CEO's AGENTS.md."""
        root, copy = self.stale_copy("content-current-heads")
        left = Path(root) / "agents" / self.receipt(root)["retired"][0]["id"] / "agent"
        left.mkdir(parents=True)
        (left / "keep.txt").write_text("left over\n", encoding="utf-8")
        proc = self.content_current_exit(root)
        out = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, out)
        self.assert_finished(root, copy, out)

if __name__ == "__main__":
    unittest.main(verbosity=2)
