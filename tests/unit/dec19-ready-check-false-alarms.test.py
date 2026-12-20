#!/usr/bin/env python3
"""Dec 19 ready-check false alarms: each fix passes its case and the real failure still FAILs.
Run: python3 -I tests/unit/dec19-ready-check-false-alarms.test.py
"""
import importlib.util, json, shutil, sqlite3, sys, unittest
from pathlib import Path

_spec = importlib.util.spec_from_file_location("f4", Path(__file__).with_name("fable-f4-ready-check.test.py"))
F4 = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(F4)

class Dec19(unittest.TestCase):
    setUp, tearDown, run_tool, snap, verify = (F4.ReadyCheck.setUp, F4.ReadyCheck.tearDown, F4.ReadyCheck.run_tool,
                                             F4.ReadyCheck.snap, F4.ReadyCheck.verify)

    def _agent_file(self, name="AGENTS.md"):
        return self.root / "agents" / "dept-marketing-growth" / "workspace" / name

    # (a) marker-less core copies
    def test_a_shipped_core_copy_rewritten_is_not_client_text_loss(self):
        (self.root / "AGENTS.md").write_text("core v1\n")
        self._agent_file().write_text("core v1\n")
        before = self.snap("before.json")
        self._agent_file().write_text("core v2 regenerated\n")
        rc, out = self.verify(before)
        self.assertNotIn("client content tail", out, out)
        self.assertIn("SAFE-SHIPPED-REGENERATED: 1", out)

    def test_a_client_text_added_to_core_copy_still_caught(self):
        (self.root / "AGENTS.md").write_text("core v1\n")
        self._agent_file().write_text("core v1\nclient note: call Dana on Fridays\n")
        before = self.snap("before.json")
        self._agent_file().write_text("core v2 regenerated\n")
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("client content tail", out)

    # (b) fold move record
    def _fold_setup(self):
        src = self.root / "agents" / "dept-marketing-growth" / "workspace" / "memory"; src.mkdir(parents=True)
        f = src / "client-notes.md"; f.write_text("unique client memory body\n")
        before = self.snap("before.json")
        new = self.root / "folded" / "client-notes.md"; new.parent.mkdir()
        shutil.move(str(f), str(new))
        return before, f, new
    def _record(self, f, new, sha):
        (self.root / "state").mkdir(exist_ok=True)
        (self.root / "state" / "department-fold-moves.json").write_text(json.dumps(
            {"moves": [{"old_path": str(f), "new_path": str(new), "sha256": sha}]}))

    def test_b_moved_with_identical_bytes_and_record_passes(self):
        import hashlib
        before, f, new = self._fold_setup()
        self._record(f, new, hashlib.sha256(new.read_bytes()).hexdigest())
        rc, out = self.verify(before)
        self.assertNotIn("digests missing", out, out); self.assertIn("SAFE-MOVED: 1", out)

    def test_b_moved_without_record_fails(self):
        before, f, new = self._fold_setup()
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("digests missing", out)

    def test_b_record_but_file_deleted_still_fails(self):
        import hashlib
        before, f, new = self._fold_setup()
        sha = hashlib.sha256(new.read_bytes()).hexdigest(); new.unlink()
        self._record(f, new, sha)
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("digests missing", out)

    # (c) shipped old department names
    def test_c_shipped_old_name_folder_is_not_custom_but_client_one_is(self):
        dept = self.root / "workspace" / "departments"
        for n in ("billing", "legal-compliance", "acme-custom"):
            (dept / n).mkdir(); (dept / n / "x.md").write_text("x %s\n" % n)
        before = self.snap("before.json")
        self.assertEqual(sorted(json.loads(before.read_text())["custom_folders"]), ["acme-custom", "daily-briefing-dept"])
        # a snapshot taken by the older tool recorded them as custom
        snap = json.loads(before.read_text()); snap["custom_folders"].update({"billing": 1, "legal-compliance": 1})
        old = self.tmp / "old.json"; old.write_text(json.dumps(snap))
        shutil.rmtree(dept / "billing"); shutil.rmtree(dept / "legal-compliance")
        rc, out = self.verify(old)
        self.assertNotIn("custom department folder gone: billing", out, out)
        self.assertNotIn("custom department folder gone: legal-compliance", out, out)
        shutil.rmtree(dept / "acme-custom")
        rc, out = self.verify(old)
        self.assertIn("custom department folder gone: acme-custom", out)

    # (d) no Google key
    def _unindexed_sop(self):
        db = self.tmp / "ccfixture" / "mission-control.db"; db.unlink()
        c = sqlite3.connect(str(db)); c.execute("create table sops (id text, name text, home_department text, specialty text)")
        c.execute("insert into sops values ('s1','a','finance-legal','billing-finance')"); c.commit(); c.close()
        for k in ("GOOGLE_API_KEY", "GEMINI_API_KEY"): self.env.pop(k, None)
        return self.snap("before.json")
    def test_d_no_google_key_warns_never_fails(self):
        before = self._unindexed_sop()
        rc, out = self.verify(before)
        self.assertNotIn("neither indexed", out, out); self.assertEqual(out.count("NO GOOGLE KEY"), 1)
    def test_d_with_key_unindexed_still_fails(self):
        before = self._unindexed_sop()
        self.env["GEMINI_API_KEY"] = "test-not-a-real-key"
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("neither indexed nor text-searchable", out)

if __name__ == "__main__":
    unittest.main()
