#!/usr/bin/env python3
"""Dec 20 (E.R. Spaulding box): the department fold's renames leave no move record, and
ready-check, which never read one, read the move as loss. Shapes are the box's real ones
(billing -> finance-legal/billing-finance, creative-media dangling symlinks, presentations
scheduler status, a retired head's cron job); every body is a placeholder, no client text.
Run: python3 -I tests/unit/dec20-er-spaulding-moves.test.py
"""
import hashlib, importlib.util, json, os, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
_spec = importlib.util.spec_from_file_location("f4", HERE / "fable-f4-ready-check.test.py")
F4 = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(F4)
SCRIPTS = REPO / "23-ai-workforce-blueprint" / "scripts"
sys.path.insert(0, str(SCRIPTS))
_cspec = importlib.util.spec_from_file_location("cer", SCRIPTS / "core_ceo_repair.py")
CER = importlib.util.module_from_spec(_cspec); _cspec.loader.exec_module(CER)

def sha(b): return hashlib.sha256(b).hexdigest()


class Dec20Ready(unittest.TestCase):
    setUp, tearDown, run_tool, snap, verify = (F4.ReadyCheck.setUp, F4.ReadyCheck.tearDown, F4.ReadyCheck.run_tool,
                                             F4.ReadyCheck.snap, F4.ReadyCheck.verify)

    @property
    def dept(self): return self.root / "workspace" / "departments"

    def _billing(self, name="billing"):
        d = self.dept / name / "sops"; d.mkdir(parents=True)
        (d / "invoice-sop.md").write_text("placeholder sop body one\n")
        return d / "invoice-sop.md"

    def _fold(self, old):
        new = self.dept / "finance-legal" / "billing-finance" / "sops" / "invoice-sop.md"
        new.parent.parent.parent.mkdir(parents=True, exist_ok=True); shutil.move(str(old.parent.parent), str(new.parent.parent))
        return new

    # finding 3: rename to the alias name, no record
    def test_alias_rename_without_record_is_a_move_not_a_loss(self):
        old = self._billing(); before = self.snap("before.json"); self._fold(old)
        rc, out = self.verify(before)
        self.assertNotIn("identical bytes sit in another team", out, out)

    def test_same_bytes_in_a_different_specialty_still_fails(self):
        old = self._billing(); before = self.snap("before.json")
        other = self.dept / "sales-partnerships" / "other-thing" / "sops"; other.mkdir(parents=True)
        shutil.move(str(old), str(other / "invoice-sop.md")); shutil.rmtree(self.dept / "billing")
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("identical bytes sit in another team", out)

    def test_recorded_move_to_a_new_name_passes_and_deleted_target_fails(self):
        old = self._billing(); before = self.snap("before.json")
        new = self.dept / "sales-partnerships" / "other-thing" / "sops" / "invoice-sop.md"
        new.parent.mkdir(parents=True); shutil.move(str(old), str(new)); shutil.rmtree(self.dept / "billing")
        (self.root / "state").mkdir(exist_ok=True)
        (self.root / "state" / "department-fold-moves.json").write_text(json.dumps({"moves": [
            {"old_path": str(old), "new_path": str(new), "sha256": sha(new.read_bytes())}]}))
        rc, out = self.verify(before)
        self.assertNotIn("identical bytes sit in another team", out, out)
        new.unlink()
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out)

    def test_file_reached_through_a_new_alias_link_is_present(self):
        real = self.dept / "finance-legal" / "billing-finance" / "sops"; real.mkdir(parents=True)
        (real / "invoice-sop.md").write_text("placeholder sop body one\n")
        before = self.snap("before.json")
        os.symlink("finance-legal", str(self.dept / "aaa-alias"))  # sorts first, so walk keys the file under it
        rc, out = self.verify(before)
        self.assertNotIn("identical bytes sit in another team", out, out)

    # finding 1: scheduler status is rewritten every few minutes
    def test_presentations_scheduler_status_is_live_state_but_other_json_is_not(self):
        pres = self.dept / "creative-media" / "presentations"; (pres / "runs").mkdir(parents=True)
        (pres / ".scheduler-readiness.json").write_text('{"t": 1}\n')
        (pres / "runs" / "supervisor-restarts.json").write_text('{"t": 1}\n')
        (pres / "runs" / "client-notes.json").write_text('{"client": "placeholder"}\n')
        before = self.snap("before.json")
        (pres / ".scheduler-readiness.json").write_text('{"t": 2}\n')
        (pres / "runs" / "supervisor-restarts.json").unlink()
        rc, out = self.verify(before)
        self.assertNotIn("digests missing", out, out)
        (pres / "runs" / "client-notes.json").unlink()
        rc, out = self.verify(self.snap("before2.json"))  # control: the client json was in this snapshot
        self.assertIn("READY", out)

    def test_deleting_a_non_status_json_still_fails(self):
        pres = self.dept / "creative-media" / "presentations" / "runs"; pres.mkdir(parents=True)
        (pres / "client-notes.json").write_text('{"client": "placeholder"}\n')
        before = self.snap("before.json"); (pres / "client-notes.json").unlink()
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("digests missing", out)

    # finding 4: client files after the fold
    def _memory(self, name="billing"):
        d = self.dept / name; d.mkdir(parents=True, exist_ok=True)
        (d / "MEMORY.md").write_text("placeholder memory body\n"); return d

    def test_memory_moved_with_the_fold_is_not_a_lost_tail(self):
        old = self._memory(); before = self.snap("before.json")
        new = self.dept / "finance-legal" / "billing-finance"; new.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(old), str(new))
        rc, out = self.verify(before)
        self.assertNotIn("client content tail", out, out)

    def test_memory_changed_after_the_move_still_fails(self):
        old = self._memory(); before = self.snap("before.json")
        new = self.dept / "finance-legal" / "billing-finance"; new.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(old), str(new)); (new / "MEMORY.md").write_text("different\n")
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("client content tail", out)

    def test_restamped_agents_with_bak_unify_beside_the_new_home_is_preserved(self):
        old = self._memory(); (old / "AGENTS.md").write_text("old core\nplaceholder client line\n")
        before = self.snap("before.json")
        new = self.dept / "finance-legal" / "billing-finance"; new.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(old), str(new))
        (new / "AGENTS.md.bak-unify-20261220-031715").write_text("old core\nplaceholder client line\n")
        (new / "AGENTS.md").write_text("regenerated core\n")
        rc, out = self.verify(before)
        self.assertNotIn("client content tail", out, out)

    def test_retired_folder_core_text_kept_in_three_workspaces_is_shared_core(self):
        d = self.dept / "marketing-growth" / "anthology"; d.mkdir(parents=True)
        body = "old shared core revision\nmore core\n"
        (d / "AGENTS.md").write_text(body); before = self.snap("before.json"); shutil.rmtree(d)
        for i in range(2):
            w = self.root / ("workspace-x%d" % i); w.mkdir(); (w / "AGENTS.md.bak-unify-fb32a4bd").write_text(body)
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("client content tail", out)  # two copies are not enough
        w = self.root / "workspace-x2"; w.mkdir(); (w / "AGENTS.md.bak-unify-fb32a4bd").write_text(body)
        rc, out = self.verify(before)
        self.assertNotIn("client content tail", out, out)

    # checker (Dec 20): try to break the fixes
    def test_group_level_file_gone_with_same_bytes_in_another_group_still_fails(self):
        a = self.dept / "finance-legal"; b = self.dept / "creative-media"; a.mkdir(parents=True, exist_ok=True); b.mkdir(parents=True, exist_ok=True)
        (a / "group-sop.md").write_text("placeholder group sop\n"); (b / "group-sop.md").write_text("placeholder group sop\n")
        before = self.snap("before.json"); (a / "group-sop.md").unlink()
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("identical bytes sit in another team", out)

    def test_group_memory_gone_with_same_tail_in_another_group_still_fails(self):
        a = self.dept / "finance-legal"; b = self.dept / "creative-media"; a.mkdir(parents=True, exist_ok=True); b.mkdir(parents=True, exist_ok=True)
        (a / "MEMORY.md").write_text("placeholder memory body\n"); (b / "MEMORY.md").write_text("placeholder memory body\n")
        before = self.snap("before.json"); (a / "MEMORY.md").unlink()
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("client content tail", out)

    def test_fold_home_found_even_when_another_team_sorts_first(self):
        old = self._billing(); other = self.dept / "app-development" / "sops"; other.mkdir(parents=True)
        (other / "invoice-sop.md").write_text("placeholder sop body one\n")
        before = self.snap("before.json"); self._fold(old)
        rc, out = self.verify(before)
        self.assertNotIn("identical bytes sit in another team", out, out)

    def test_user_md_in_three_workspaces_is_never_shared_core(self):
        d = self.dept / "marketing-growth" / "anthology"; d.mkdir(parents=True)
        body = "placeholder client profile\n"
        (d / "USER.md").write_text(body); before = self.snap("before.json"); shutil.rmtree(d)
        for i in range(4):
            w = self.root / ("workspace-x%d" % i); w.mkdir(); (w / "USER.md.bak-unify-fb32a4bd").write_text(body)
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("client content tail", out)

    def test_status_file_in_an_old_snapshot_without_live_state_is_not_loss(self):
        pres = self.dept / "creative-media" / "presentations"; (pres / "runs").mkdir(parents=True)
        (pres / "runs" / "supervisor-restarts.json").write_text('{"t": 1}\n')
        (pres / "runs" / "client-notes.json").write_text('{"client": "placeholder"}\n')
        st = pres / "runs" / "supervisor-restarts.json"; d = sha(st.read_bytes())
        before = self.snap("before.json"); b = json.loads(Path(before).read_text()); b["live_state"] = {}
        # the box's 3:54 AM baseline predates the new classification: it counted the status file as data
        b["digests"][d] = b["digests"].get(d, 0) + 1
        b["hash_set"]["departments"].setdefault(str(self.dept), {})["creative-media/presentations/runs/supervisor-restarts.json"] = d
        Path(before).write_text(json.dumps(b))
        (pres / "runs" / "supervisor-restarts.json").unlink()
        rc, out = self.verify(before)
        self.assertNotIn("digests missing", out, out)
        (pres / "runs" / "client-notes.json").unlink()
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("digests missing", out)

    # finding 5: job owner follows the retired head
    def _jobs(self, owner):
        cfg = json.loads((self.root / "openclaw.json").read_text())
        cfg["cron"] = {"jobs": [{"name": "Proactive check (dept-anthology)", "agentId": owner}]}
        (self.root / "openclaw.json").write_text(json.dumps(cfg))

    def test_job_owner_moved_to_the_head_the_converter_retired_into_passes(self):
        self._jobs("dept-anthology"); before = self.snap("before.json"); self._jobs("dept-marketing-growth")
        rcp = self.root / "workspace" / ".core-company-convert.receipt.json"
        rc_ = json.loads(rcp.read_text()); rc_["retired"] = [{"id": "dept-anthology", "done": True, "head": "dept-marketing-growth"}]
        rcp.write_text(json.dumps(rc_))
        rc, out = self.verify(before)
        self.assertNotIn("job owner(s) changed", out, out)

    def test_job_owner_moved_elsewhere_still_fails(self):
        self._jobs("dept-anthology"); before = self.snap("before.json"); self._jobs("dept-sales-partnerships")
        rcp = self.root / "workspace" / ".core-company-convert.receipt.json"
        rc_ = json.loads(rcp.read_text()); rc_["retired"] = [{"id": "dept-anthology", "done": True, "head": "dept-marketing-growth"}]
        rcp.write_text(json.dumps(rc_))
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("job owner(s) changed", out)


class Dec20Fold(unittest.TestCase):
    """consolidate_homes on the box's shapes."""
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="dec20fold-"))
        self.root = self.tmp / "oc"; self.depts = self.root / "workspace" / "departments"
        (self.depts / "finance-legal").mkdir(parents=True)
        self.tbl = json.loads((REPO / "23-ai-workforce-blueprint" / "department-groups.json").read_text())
    def tearDown(self): shutil.rmtree(self.tmp, ignore_errors=True)
    def moves(self): return json.loads((self.root / "state" / "department-fold-moves.json").read_text())["moves"]

    def test_rename_to_the_alias_name_writes_a_move_record(self):
        src = self.depts / "finance-legal" / "billing" / "sops"; src.mkdir(parents=True)
        (src / "invoice-sop.md").write_bytes(b"placeholder sop body one\n")
        CER.consolidate_homes(self.root, self.depts, self.tbl)
        new = self.depts / "finance-legal" / "billing-finance" / "sops" / "invoice-sop.md"
        self.assertTrue(new.is_file())
        rows = self.moves()
        self.assertEqual([(r["old_path"], r["new_path"], r["sha256"]) for r in rows],
                         [(str(src / "invoice-sop.md"), str(new), sha(b"placeholder sop body one\n"))])

    def test_link_back_into_the_merged_folder_is_not_a_second_copy(self):
        # creative-media/graphics/sops/x -> ../../../quality-reliability/graphics/sops/x, then quality-reliability/graphics merges in.
        cm = self.depts / "creative-media" / "graphics" / "sops"; cm.mkdir(parents=True)
        qr = self.depts / "quality-reliability" / "graphics" / "sops"; qr.mkdir(parents=True)
        (qr / "healer-sop.md").write_bytes(b"placeholder healer body\n")
        os.symlink("../../../quality-reliability/graphics/sops/healer-sop.md", str(cm / "healer-sop.md"))
        CER.consolidate_homes(self.root, self.depts, self.tbl)
        live = cm / "healer-sop.md"
        self.assertFalse(live.is_symlink(), "still a link into the archived folder")
        self.assertEqual(live.read_bytes(), b"placeholder healer body\n")


class Dec20Keys(unittest.TestCase):
    def test_backfill_key_loader_reads_secrets_env(self):
        text = (REPO / "update-skills.sh").read_text()
        a = text.index("  for _k in GOOGLE_API_KEY GEMINI_API_KEY")
        b = text.index("  _sprc=0; _bf_extra", a)
        loop = text[a:b]
        tmp = Path(tempfile.mkdtemp(prefix="dec20keys-"))
        try:
            (tmp / "secrets").mkdir(); (tmp / "secrets" / ".env").write_text("GOOGLE_API_KEY=fixture-not-a-key\n")
            r = subprocess.run(["bash", "-c", loop + '\nprintf %s "${GOOGLE_API_KEY:-}"'], capture_output=True, text=True,
                               env={"PATH": os.environ["PATH"], "HOME": str(tmp / "nohome"), "OC_CONFIG": str(tmp)})
            self.assertEqual(r.stdout, "fixture-not-a-key", r.stderr)
        finally: shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
