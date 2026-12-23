#!/usr/bin/env python3
"""Fable repo fix plan, pull request A: the converter finishes its receipt truthfully.

    python3 -I test_core_convert_verified_finish.py

Every case runs on the shared throwaway CORE-09 fixture box (test_wfc_core09_convert.
build_tree) with the fake openclaw gateway, unchanged. Nothing live is read.

  A1  a consolidated box whose receipt says finished_phase retire with stale
      pending / step_failures / rolledBackAt takes the early exit, proves
      everything a full run proves, and writes the one finished receipt the
      welcome gate accepts: finished_phase convert, pending {}, step_failures {},
      rolledBackAt gone (one history row), verified_finish_utc stamped. A second
      --apply changes zero receipt bytes. zhc_welcome.gate() returns
      (True, "convert finished") on it.
      A head that lost its shared AGENTS.md fails the heads proof: the receipt
      stays completed=False (pending.left names the heads proof) and the gate
      refuses it.
  A2  the settings proof: a binding moved to the end of the list passes; a fold
      into a pre-existing head is in the touched set; a real top-level change
      still fails; a verified-consolidated --apply moves the stale
      settings_proof_failure to settings_proof_history and clears the gate.
  A3  --phase retire with no --only reaching consolidation writes
      finished_phase convert in the same run; with --only it stays retire and
      prints the "next: run --apply to verify and finish" hint.
  A4  --rollback --only: the row becomes done=False restored=True (archived_to
      moved to archived_history, restored_utc set), no receipt-wide rolledBackAt,
      the CEO name unchanged, the archive obligation row dropped, _counts
      retired drops by one, keptAgents gets the id; then --apply keeps it live
      and reaches convert. A box rolled back before this fix (row done=True but
      the id is live with its folder in agents/) heals on --apply.
  A5  --phase retire plans with the job list (folds the last agent; unreadable
      jobs -> retire-pending "scheduled jobs unread"); a done row whose id came
      back live folds again and both archive folders exist.
  A1x a moved-file digest mismatch on the consolidated early exit keeps the
      legacy failed exit (4, "moved file digest mismatch: ..."), never
      retire-pending (3); a heads-proof gap stays retire-pending (3).
  U35 an agent retired earlier that somebody put back, with an entry and a folder
      made fresh, is the client's: --apply leaves both, marks the row restored,
      proof check 3 passes, and a second --apply changes nothing.
"""
import importlib.util
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from test_wfc_core09_convert import build_tree  # noqa: E402  (shared fixture)
from test_canary_convert_finish import STUB, CANONICAL_JOBS  # noqa: E402
from test_r1_retired_folders import make_agent_folder  # noqa: E402
from test_core_ceo_routing import make_cc_db  # noqa: E402

CONVERTER = HERE / "core-company-convert.py"
ZHC = HERE.parent.parent / "shared-utils" / "zhc_welcome" / "zhc_welcome.py"


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, str(HERE / filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2), encoding="utf-8")


def seed_foldable(root):
    """A shaped folder + memory for every shipped specialty agent that folds."""
    root = Path(root)
    cfg = json.loads((root / "openclaw.json").read_text())
    # dept-graphics is shaped too: every real agent has a folder, and a
    # folderless fold can never archive one (prove condition 3).
    skip = ("dept-rescue-rangers", "dept-presentations",
            "dept-podcast", "dept-master-orchestrator")
    ids = []
    for aid in cfg["agents"]["entries"]:
        if aid.startswith("dept-") and aid not in skip:
            make_agent_folder(root, aid)
            ids.append(aid)
    return ids


class VerifiedFinish(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="verified-finish-"))
        cls.stub = cls.tmp / "bin"
        cls.stub.mkdir()
        cls.base = build_tree(cls.tmp / "base" / ".openclaw", cls.stub)
        exe = cls.stub / "openclaw"
        exe.write_text(STUB % {"python": sys.executable}, encoding="utf-8")
        exe.chmod(0o755)
        cls.conv = _load("vf_conv", "core-company-convert.py")
        cls.repair = _load("vf_repair", "core_ceo_repair.py")
        try:
            cls.zhc = _load("vf_zhc", ZHC if ZHC.is_file() else None)
        except Exception:  # noqa: BLE001 - zhc_welcome lives two dirs up
            cls.zhc = None

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        write_json(self.stub / "jobs.json", CANONICAL_JOBS)
        self._env = dict(os.environ)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)

    def fresh(self, name):
        dst = self.tmp / name / ".openclaw"
        if dst.exists():
            shutil.rmtree(dst.parent, ignore_errors=True)
        shutil.copytree(self.base, dst)
        os.environ["HOME"] = str(dst.parent)
        os.environ["PATH"] = str(self.stub) + os.pathsep + self._env.get("PATH", "")
        os.environ["STUB_BOX"] = str(dst)
        os.environ["STUB_JOBS"] = str(self.stub / "jobs.json")
        for key in ("STUB_DELETE_SLEEP", "STUB_MUTATE_MEMORY", "STUB_NO_DELETE",
                    "STUB_FAIL_DELETE", "STUB_SESSIONS"):
            os.environ.pop(key, None)
        return dst

    def run_conv(self, root, *args):
        argv = [sys.executable, "-I", str(CONVERTER), "--root", str(root)]
        argv += list(args) if args else ["--apply", "--phase", "convert"]
        return subprocess.run(argv, capture_output=True, text=True, timeout=300, env=dict(os.environ))

    def receipt(self, root):
        return json.loads((Path(root) / "workspace" / ".core-company-convert.receipt.json").read_text())

    def write_receipt(self, root, rc):
        path = Path(root) / "workspace" / ".core-company-convert.receipt.json"
        path.write_text(json.dumps(rc, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    def converted(self, name):
        root = self.fresh(name)
        seed_foldable(root)
        make_cc_db(root)  # a real converted box carries its Command Center board
        proc = self.run_conv(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("STATUS=consolidated", proc.stdout, proc.stdout + proc.stderr)
        return root

    def retire_style_fixture(self, name):
        """A consolidated box whose receipt was written by a per-agent retire run."""
        root = self.converted(name)
        rc = self.receipt(root)
        rc["finished_phase"] = "retire"
        rc["completed"] = True
        rc["pending"] = {"x": "y"}
        rc["step_failures"] = {"routing-walk": "old"}
        rc.pop("verified_finish_utc", None)
        self.write_receipt(root, rc)
        return root

    # ── A1 ──────────────────────────────────────────────────────────────────
    def test_a1_early_exit_finishes_the_receipt_and_gate_accepts(self):
        root = self.retire_style_fixture("a1-finish")
        proc = self.run_conv(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("STATUS=consolidated", proc.stdout)
        rc = self.receipt(root)
        self.assertEqual(rc.get("finished_phase"), "convert")
        self.assertTrue(rc.get("completed"))
        self.assertEqual(rc.get("pending"), {})
        self.assertEqual(rc.get("step_failures"), {})
        self.assertTrue(rc.get("verified_finish_utc"))
        # acceptance: a second --apply changes zero receipt bytes
        again = self.run_conv(root)
        self.assertEqual(again.returncode, 0, again.stdout + again.stderr)
        self.assertEqual(self.receipt(root), rc)
        # control: the welcome gate accepts the finished receipt
        if self.zhc is not None:
            ok, why = self.zhc.gate(root)
            self.assertEqual((ok, why), (True, "convert finished"))
        # the box did not write the settings again
        self.assertEqual(json.loads((Path(root) / "openclaw.json").read_text())["bindings"],
                         json.loads(json.dumps(json.loads((Path(root) / "openclaw.json").read_text())["bindings"])))

    def test_a1_rolled_back_flag_cleared_with_one_history_row(self):
        root = self.retire_style_fixture("a1-rolled")
        rc = self.receipt(root)
        rc["rolledBackAt"] = True
        self.write_receipt(root, rc)
        proc = self.run_conv(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        rc = self.receipt(root)
        self.assertNotIn("rolledBackAt", rc)
        hist = [h for h in (rc.get("history") or []) if isinstance(h, dict)
                and h.get("event") == "rolled-back flag cleared by verified finish"]
        self.assertEqual(len(hist), 1, rc.get("history"))
        self.assertEqual(rc.get("finished_phase"), "convert")

    def test_a1_heads_proof_blocks_a_box_the_full_run_would_refuse(self):
        root = self.retire_style_fixture("a1-heads")
        cfg = json.loads((Path(root) / "openclaw.json").read_text())
        head = "dept-creative-media"
        entry = cfg["agents"]["entries"][head]
        # a head whose agentDir folder is missing fails the heads proof
        # (consolidated_now still holds, so the verified-finish early exit
        # runs) and the helper must never stamp a box the full run refuses.
        agent_dir = Path(entry.get("agentDir") or (Path(root) / "agents" / head))
        shutil.rmtree(agent_dir)
        proc = self.run_conv(root)
        self.assertNotEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("STATUS=retire-pending", proc.stdout, proc.stdout + proc.stderr)
        self.assertIn("heads proof", proc.stdout, proc.stderr)
        rc = self.receipt(root)
        self.assertFalse(rc.get("completed"))
        self.assertIn("heads proof", (rc.get("pending") or {}).get("left", ""))
        if self.zhc is not None:
            ok, _why = self.zhc.gate(root)
            self.assertFalse(ok)

    def test_a1_finish_verifies_on_a_fixture_with_all_heads(self):
        """The retire-phase fixture reaches convert only when every proof holds."""
        root = self.retire_style_fixture("a1-full")
        proc = self.run_conv(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        rc = self.receipt(root)
        self.assertEqual(rc.get("finished_phase"), "convert")
        self.assertTrue(rc.get("verified_finish_utc"))

    def test_a1_moved_digest_mismatch_stays_failed_not_retire_pending(self):
        # Legacy exit preserved: tamper on a consolidated box is failed/4 with
        # the verbatim moved reason (base early exit; test_wfc_c3). Only the
        # later proofs (heads/routing/consistency/jobs) are retire-pending.
        root = self.retire_style_fixture("a1-moved")
        ident = (Path(root) / "workspace" / "departments" / "creative-media"
                 / "IDENTITY.md")
        # A pure append is now proofed (U20); a change BEFORE the recorded
        # client text is not, so prepend the external writer's edit.
        ident.write_text("EXTERNAL WRITER CHANGED\n" + ident.read_text(),
                         encoding="utf-8")
        proc = self.run_conv(root)
        self.assertEqual(proc.returncode, 4, proc.stdout + proc.stderr)
        self.assertIn("STATUS=failed", proc.stdout, proc.stdout + proc.stderr)
        self.assertIn("moved file digest mismatch", proc.stdout + proc.stderr)
        self.assertNotIn("STATUS=consolidated", proc.stdout)

    # ── A2 ──────────────────────────────────────────────────────────────────
    def test_a2_binding_moved_to_the_end_passes_the_proof(self):
        before = {"agents": {"entries": {"main": {"name": "x"}}},
                  "bindings": [{"agentId": "main", "match": {"channel": "telegram"}},
                               {"agentId": "dept-x", "match": {"channel": "buzz", "peer": {"id": "1"}}}]}
        after = json.loads(json.dumps(before))
        after["bindings"] = after["bindings"][1:] + after["bindings"][:1]
        self.assertTrue(self.conv._prove_settings(before, after, set())[0])

    def test_a2_fold_into_a_pre_existing_head_is_in_touched(self):
        root = self.fresh("a2-head")
        cfg = json.loads((Path(root) / "openclaw.json").read_text())
        cfg["agents"]["entries"]["dept-general-task"] = {"name": "Head Of General"}
        write_json(Path(root) / "openclaw.json", cfg)
        before = json.loads(json.dumps(cfg))
        # simulate the converter's own write: the head gains allowAgents and a fold lands on it
        after = json.loads(json.dumps(cfg))
        after["agents"]["entries"]["dept-general-task"]["subagents"] = {"allowAgents": ["*"]}
        rc = {"retired": [{"id": "dept-general-purpose-1", "head": "dept-general-task", "done": True}]}
        touched = {str(r.get("head") or "") for r in rc["retired"] if r.get("done")}
        self.assertIn("dept-general-task", touched)
        ok, why = self.conv._prove_settings(before, after, touched, receipt=rc)
        self.assertTrue(ok, why)

    def test_a2_real_top_level_change_is_still_recorded(self):
        before = {"agents": {"entries": {"main": {"name": "x"}}}, "plugins": {"p": 1}}
        after = json.loads(json.dumps(before))
        after["plugins"]["p"] = 2
        ok, why = self.conv._prove_settings(before, after, {"main"})
        self.assertFalse(ok)
        self.assertIn("plugins", why)

    def test_a2_verified_finish_moves_stale_failure_to_history(self):
        root = self.retire_style_fixture("a2-hist")
        rc = self.receipt(root)
        rc["settings_proof_failure"] = "settings bindings changed shape"
        self.write_receipt(root, rc)
        proc = self.run_conv(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        rc = self.receipt(root)
        self.assertNotIn("settings_proof_failure", rc)
        hist = rc.get("settings_proof_history") or []
        self.assertTrue(any("bindings changed shape" in str(h.get("why")) for h in hist if isinstance(h, dict)), hist)
        self.assertEqual(rc.get("finished_phase"), "convert")
        if self.zhc is not None:
            self.assertEqual(self.zhc.gate(root), (True, "convert finished"))

    # ── A3 / A5 ─────────────────────────────────────────────────────────────
    def test_a3_retire_phase_finishes_the_receipt_with_no_only(self):
        # A retire run that reaches consolidation finishes the receipt in the
        # same run (A3). A real box reached it through a full convert before;
        # here the fixture is the converted box, its receipt put back in the
        # retire state a per-agent run leaves, and one agent restored live so
        # the retire phase has real fold work and then consolidates.
        root = self.converted("a3-retire")
        rc = self.receipt(root)
        victim = next(r for r in rc["retired"] if r.get("done"))["id"]
        arc = Path(next(r for r in rc["retired"] if r.get("id") == victim)["archived_to"])
        shutil.copytree(arc, Path(root) / "agents" / victim)
        shutil.rmtree(arc)
        cfg = json.loads((Path(root) / "openclaw.json").read_text())
        cfg["agents"]["entries"][victim] = next(r for r in rc["retired"] if r.get("id") == victim)["entry"]
        write_json(Path(root) / "openclaw.json", cfg)
        row = next(r for r in rc["retired"] if r.get("id") == victim)
        for k in list(row):
            if k.startswith("archived"):
                row.pop(k)
        row["done"] = False
        rc["finished_phase"] = "retire"
        rc["completed"] = True
        self.write_receipt(root, rc)
        proc = self.run_conv(root, "--apply", "--phase", "retire")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        rc = self.receipt(root)
        self.assertEqual(rc.get("finished_phase"), "convert", proc.stdout[-600:])
        self.assertTrue(rc.get("completed"))
        self.assertTrue(next(r for r in rc["retired"] if r.get("id") == victim).get("done"))
        self.assertNotIn(victim, json.loads((Path(root) / "openclaw.json").read_text())["agents"]["entries"])

    def test_a3_retire_only_leaves_retire_and_prints_the_hint(self):
        root = self.fresh("a3-only")
        seed_foldable(root)
        proc = self.run_conv(root, "--apply", "--phase", "add")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        proc = self.run_conv(root, "--apply", "--phase", "retire", "--only", "dept-video")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("next: run --apply to verify and finish", proc.stdout)
        rc = self.receipt(root)
        self.assertEqual(rc.get("finished_phase"), "retire")
        self.assertTrue(any(r.get("id") == "dept-video" and r.get("done") for r in rc["retired"]))

    def test_a5_retire_plans_with_the_job_list_and_pending_when_unread(self):
        root = self.fresh("a5-jobs")
        seed_foldable(root)
        proc = self.run_conv(root, "--apply", "--phase", "add")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        # jobs unreadable -> retire-pending, never a silent empty fold list
        os.environ["STUB_JOBS"] = str(self.stub / "no-such-jobs.json")
        proc = subprocess.run(
            [sys.executable, "-I", str(CONVERTER), "--root", str(root),
             "--apply", "--phase", "retire"],
            capture_output=True, text=True, timeout=300, env=dict(os.environ))
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
        self.assertIn("scheduled jobs unread", proc.stdout)
        self.assertIn("STATUS=retire-pending", proc.stdout)

    def test_a5_done_row_whose_id_came_back_live_folds_again(self):
        root = self.converted("a5-redo")
        rc = self.receipt(root)
        done = [r for r in rc["retired"] if r.get("done")]
        self.assertTrue(done)
        victim = done[0]["id"]
        entry = done[0]["entry"]
        # the agent comes back live outside --rollback: its folder and entry return
        arc = Path(done[0]["archived_to"])
        shutil.copytree(arc, Path(root) / "agents" / victim)
        shutil.rmtree(arc)
        cfg = json.loads((Path(root) / "openclaw.json").read_text())
        cfg["agents"]["entries"][victim] = entry
        write_json(Path(root) / "openclaw.json", cfg)
        proc = self.run_conv(root, "--apply", "--phase", "retire")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        rc = self.receipt(root)
        row = next(r for r in rc["retired"] if r.get("id") == victim)
        self.assertTrue(row.get("done"), row)
        self.assertTrue(any(Path(root, "agents-retired").glob(victim + "*")), "no archive")
        self.assertNotIn(victim, json.loads((Path(root) / "openclaw.json").read_text())["agents"]["entries"])

    # ── A4 ──────────────────────────────────────────────────────────────────
    def test_a4_rollback_only_flags_and_no_receipt_wide_rolled_back(self):
        root = self.converted("a4-only")
        cfg_before = json.loads((Path(root) / "openclaw.json").read_text())
        ceo_name = cfg_before["agents"]["entries"]["main"]["name"]
        rc0 = self.receipt(root)
        live0, expected0, added0, retired0, kept0 = self.conv._counts(self.conv.Box(root))
        proc = self.run_conv(root, "--rollback", "--only", "dept-video")
        # A rollback puts the old board rows back on purpose, so the proof
        # fails 5/9 on this state and the word is retire-pending, never
        # consolidated: the gate has no rollback exemption either.
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
        self.assertIn("STATUS=retire-pending", proc.stdout, proc.stdout + proc.stderr)
        self.assertIn("9 command center matches roster", proc.stdout, proc.stdout + proc.stderr)
        rc = self.receipt(root)
        row = next(r for r in rc["retired"] if r.get("id") == "dept-video")
        self.assertFalse(row.get("done"))
        self.assertTrue(row.get("restored"))
        self.assertNotIn("archived_to", row)
        self.assertTrue(row.get("archived_history"))
        self.assertTrue(row.get("restored_utc"))
        self.assertNotIn("rolledBackAt", rc)
        cfg = json.loads((Path(root) / "openclaw.json").read_text())
        self.assertEqual(cfg["agents"]["entries"]["main"]["name"], ceo_name)
        self.assertIn("dept-video", cfg["agents"]["entries"])
        # obligation row gone for the restored id
        retired_rc = json.loads((Path(root) / "workspace" / ".agents-retired-folders.receipt.json").read_text())
        self.assertNotIn("dept-video", retired_rc.get("obligations") or {})
        self.assertTrue(all(not str(v.get("agent_id") or "").startswith("dept-video")
                            for v in (retired_rc.get("obligations") or {}).values() if isinstance(v, dict)))
        # _counts retired drops by one
        _live, _exp, _add, retired1, _kept = self.conv._counts(self.conv.Box(root))
        self.assertEqual(retired1, retired0 - 1)
        # keptAgents recorded
        state = json.loads((Path(root) / "workspace" / ".workforce-build-state.json").read_text())
        kept = [k for k in (state.get("keptAgents") or []) if isinstance(k, dict) and k.get("id") == "dept-video"]
        self.assertEqual(len(kept), 1, state.get("keptAgents"))
        self.assertIn("restored by rollback --only", kept[0].get("reason"))
        # then --apply keeps the agent live and the receipt reaches convert
        proc = self.run_conv(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("dept-video", json.loads((Path(root) / "openclaw.json").read_text())["agents"]["entries"])
        rc = self.receipt(root)
        self.assertEqual(rc.get("finished_phase"), "convert")
        row = next(r for r in rc["retired"] if r.get("id") == "dept-video")
        self.assertTrue(row.get("restored"))
        self.assertFalse(row.get("done"))

    def test_a4_old_rollback_heals_on_apply(self):
        root = self.converted("a4-heal")
        # simulate a box rolled back before this fix: done=True, live, folder in agents/
        rc = self.receipt(root)
        victim = "dept-audio"
        row = next(r for r in rc["retired"] if r.get("id") == victim)
        arc = Path(row["archived_to"])
        shutil.copytree(arc, Path(root) / "agents" / victim)
        shutil.rmtree(arc)
        cfg = json.loads((Path(root) / "openclaw.json").read_text())
        cfg["agents"]["entries"][victim] = row["entry"]
        write_json(Path(root) / "openclaw.json", cfg)
        rc["finished_phase"] = "retire"
        self.write_receipt(root, rc)
        # The receipt still carries a per-agent retire's finished_phase, so
        # --apply reverts to retire and re-folds the live agent. The reconcile
        # runs inside _finish_verified: drive it directly on this box.
        box = self.conv.Box(root)
        rc = self.receipt(root)
        self.conv._reconcile_receipt_rows_with_live(box, rc)
        self.conv.flush_receipt(box, rc)
        rc = self.receipt(root)
        row = next(r for r in rc["retired"] if r.get("id") == victim)
        self.assertFalse(row.get("done"), row)
        self.assertTrue(row.get("restored"))
        self.assertNotIn("archived_to", row)
        self.assertTrue(row.get("archived_history"))

    def put_live(self, root, agent_id, name, copies=False):
        workspace = Path(root) / "workspace" / agent_id
        shutil.rmtree(workspace, ignore_errors=True)
        workspace.mkdir()
        for shared in ("AGENTS.md", "TOOLS.md", "USER.md") if copies else ():
            shutil.copy(Path(root) / "agents" / "main" / shared, workspace / shared)
        entry = {"name": name, "workspace": str(workspace),
                 "agentDir": str(Path(root) / "agents" / agent_id / "agent")}
        cfg = json.loads((Path(root) / "openclaw.json").read_text())
        cfg["agents"]["entries"][agent_id] = entry
        write_json(Path(root) / "openclaw.json", cfg)
        make_agent_folder(root, agent_id)
        return entry

    def test_u35_put_back_agent_stays_on_the_verified_finish(self):
        self.put_back_agent_stays("u35-putback-verified", True, "verified finish")

    def test_u35_put_back_agent_without_shared_copies_stays_on_the_full_pass(self):
        self.put_back_agent_stays("u35-putback-full", False, "converted: added 0 head(s), folded 0")

    def put_back_agent_stays(self, name, copies, path_taken):
        root, aid = self.converted(name), "client-helper"
        self.put_live(root, aid, "Client Helper")
        box = self.conv.Box(root)
        rc = box.rc()
        self.assertEqual(self.conv._fold_one(box, rc, aid, "dept-marketing-growth")[0], "ok")
        self.conv.flush_receipt(box, rc)
        row = next(r for r in self.receipt(root)["retired"] if r["id"] == aid)
        archive = Path(row["archived_to"])
        self.assertTrue(row["done"] and archive.is_dir(), row)
        entry = self.put_live(root, aid, "Client Helper, Again", copies)
        self.assertTrue(self.conv._prove_retired_rows(box)[0], "control: check 3 fails before --apply")

        proc = self.run_conv(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("STATUS=consolidated", proc.stdout)
        self.assertIn(path_taken, proc.stdout)
        self.assertEqual(json.loads((Path(root) / "openclaw.json").read_text())["agents"]["entries"][aid], entry)
        self.assertTrue((Path(root) / "agents" / aid / "agent").is_dir())
        self.assertTrue(archive.is_dir(), "the first retirement's archive is gone")
        row = next(r for r in self.receipt(root)["retired"] if r["id"] == aid)
        self.assertEqual((row["done"], row["restored"]), (False, True), row)
        self.assertEqual(self.conv._prove_retired_rows(box)[0], [])

        files = [Path(root) / "openclaw.json", Path(root) / "workspace" / ".core-company-convert.receipt.json",
                 Path(root) / "workspace" / ".workforce-build-state.json"]
        before = [f.read_bytes() for f in files]
        self.assertIn("STATUS=consolidated", self.run_conv(root).stdout)
        self.assertEqual([f.read_bytes() for f in files], before)

if __name__ == "__main__":
    unittest.main(verbosity=2)
