#!/usr/bin/env python3
"""Dec 19 QC: the two ready-check false alarms on the shapes a real roll has.

(a) The roll runs ready-check as a lone downloaded file (fleet-refresh/bfr/ready-check.<sha>.py),
    so the repo's own AGENTS.md is not beside it, and the department copies are copies of the box's
    canonical workspace (link_shared_core_files), not of <root>/AGENTS.md.
(b) The department fold that moves billing into finance-legal/billing-finance is
    migrate-departments-to-ten's merge (and core_ceo_repair.consolidate_homes): an identical duplicate
    is deduped, so its digest count drops unless the fold writes a move record.
Run: python3 -I tests/unit/dec19-qc-copy-and-fold.test.py
"""
import hashlib, importlib.util, json, os, shutil, subprocess, sys, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
_spec = importlib.util.spec_from_file_location("f4", HERE / "fable-f4-ready-check.test.py")
F4 = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(F4)
_mspec = importlib.util.spec_from_file_location(
    "mig10", REPO / "23-ai-workforce-blueprint" / "scripts" / "migrate-departments-to-ten.py")
MIG = importlib.util.module_from_spec(_mspec); _mspec.loader.exec_module(MIG)


class Dec19QC(unittest.TestCase):
    setUp, tearDown, snap, verify = F4.ReadyCheck.setUp, F4.ReadyCheck.tearDown, F4.ReadyCheck.snap, F4.ReadyCheck.verify

    def run_tool(self, *a):
        # The roll's shape: the tool alone in fleet-refresh/bfr, no repo files beside it.
        tool = self.tmp / "fleet-refresh" / "bfr" / "ready-check.pin.py"
        if not tool.is_file():
            tool.parent.mkdir(parents=True, exist_ok=True); shutil.copy2(F4.TOOL, tool)
        r = subprocess.run([sys.executable, "-I", str(tool), *a], capture_output=True, text=True, env=self.env, timeout=120)
        return r.returncode, r.stdout + r.stderr

    def _canonical(self, body):
        # VPS layout: main's workspace is <root>/workspace (the canonical the updater copies from).
        cfg = json.loads((self.root / "openclaw.json").read_text())
        cfg["agents"]["entries"]["main"]["workspace"] = str(self.root / "workspace")
        (self.root / "openclaw.json").write_text(json.dumps(cfg))
        (self.root / "workspace" / "AGENTS.md").write_bytes(body)

    def _copy(self):
        return self.root / "agents" / "dept-marketing-growth" / "AGENTS.md"

    # (a)
    def test_a_copy_of_canonical_rewritten_by_updater_is_not_client_loss(self):
        self._canonical(b"# core v1\nCEO rules\n")
        self._copy().write_bytes(b"# core v1\nCEO rules\n")
        before = self.snap("before.json")
        self._canonical(b"# core v2\nCEO rules, newer\n"); self._copy().write_bytes(b"# core v2\nCEO rules, newer\n")
        rc, out = self.verify(before)
        self.assertNotIn("client content tail", out, out)
        self.assertIn("SAFE-SHIPPED-REGENERATED", out)

    def test_a_lagging_copy_is_shipped(self):
        self._canonical(b"# core v1\nCEO rules\nmore shipped rules\n")
        self._copy().write_bytes(b"# core v1\nCEO rules\n")  # an older, shorter revision
        before = self.snap("before.json")
        self._copy().write_bytes(b"# core v2\n")
        rc, out = self.verify(before)
        self.assertNotIn("client content tail", out, out)

    def test_a_client_text_in_copy_still_fails(self):
        self._canonical(b"# core v1\nCEO rules\n")
        self._copy().write_bytes(b"# core v1\nCEO rules\nclient: never call before 9\n")
        before = self.snap("before.json")
        self._copy().write_bytes(b"# core v2\n")
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("client content tail", out)

    def test_a_canonical_file_itself_is_never_marked_shipped(self):
        cfg = json.loads((self.root / "openclaw.json").read_text())
        ws = Path(cfg["agents"]["entries"]["main"]["workspace"])  # <root>/agents/main/workspace, a walked path
        (ws / "AGENTS.md").write_bytes(b"CEO core plus client text\n")
        before = json.loads(self.snap("before.json").read_text())
        rec = before["client_files"]["agents/main/workspace/AGENTS.md"]
        self.assertFalse(rec.get("shipped"), rec)

    # (b)
    def _fold_tree(self):
        (self.root / "state").mkdir(exist_ok=True); (self.root / "state" / "openclaw.sqlite").write_bytes(b"")
        d = self.root / "workspace" / "departments"
        old, new = d / "billing", d / "finance-legal" / "billing-finance"
        old.mkdir(); new.mkdir(parents=True)
        (old / "invoice-sop.md").write_text("same invoice sop\n"); (new / "invoice-sop.md").write_text("same invoice sop\n")
        (old / "client-only.md").write_text("client billing note\n")
        return d, old, new

    def _fold(self, d, old, new):
        plan, why = MIG.plan_merge(old, new)
        self.assertEqual(why, [])
        MIG._apply_merge_one({"from": str(old), "to": str(new), "relative_target": os.path.relpath(new, d)}, plan)

    def test_b_merge_dedupe_writes_record_and_is_not_loss(self):
        d, old, new = self._fold_tree()
        before = self.snap("before.json")
        self._fold(d, old, new)
        rows = json.loads((self.root / "state" / "department-fold-moves.json").read_text())["moves"]
        self.assertIn({"old_path": str(old / "invoice-sop.md"), "new_path": str(new / "invoice-sop.md"),
                       "sha256": hashlib.sha256(b"same invoice sop\n").hexdigest()}, rows)
        rc, out = self.verify(before)
        self.assertNotIn("digests missing", out, out); self.assertIn("SAFE-MOVED", out)

    def test_b_real_deletion_after_fold_still_fails(self):
        d, old, new = self._fold_tree()
        before = self.snap("before.json")
        self._fold(d, old, new)
        (new / "invoice-sop.md").unlink()
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("digests missing", out)

    def test_b_consolidate_homes_writes_record(self):
        sys.path.insert(0, str(REPO / "23-ai-workforce-blueprint" / "scripts"))
        rspec = importlib.util.spec_from_file_location("cer", REPO / "23-ai-workforce-blueprint" / "scripts" / "core_ceo_repair.py")
        rep = importlib.util.module_from_spec(rspec); rspec.loader.exec_module(rep)
        d = self.root / "workspace" / "departments"
        (d / "finance-legal" / "billing").mkdir(parents=True); (d / "finance-legal" / "billing-finance").mkdir()
        (d / "finance-legal" / "billing" / "x.md").write_text("dup\n"); (d / "finance-legal" / "billing-finance" / "x.md").write_text("dup\n")
        rep.consolidate_homes(self.root, d)
        rows = json.loads((self.root / "state" / "department-fold-moves.json").read_text())["moves"]
        self.assertEqual([(r["new_path"], r["sha256"]) for r in rows],
                         [(str(d / "finance-legal" / "billing-finance" / "x.md"), hashlib.sha256(b"dup\n").hexdigest())])


if __name__ == "__main__":
    unittest.main()
