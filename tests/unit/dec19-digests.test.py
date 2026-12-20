#!/usr/bin/env python3
"""Dec 19 ready-check data-safe digests (cause A and cause B).

A: core_files rewrites IDENTITY/SOUL inside machine blocks and leaves a
   transformation record (path, old/new sha, outside-text sha before/after);
   the ready check accepts the rewrite only when the outside text is unchanged.
   Text outside machine blocks is carried over by the step.
B: the updater's own dot receipts are never counted as client SOP/memory.

Run: python3 -I tests/unit/dec19-digests.test.py
"""
import importlib.util, json, sys, unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "23-ai-workforce-blueprint" / "scripts"
sys.path.insert(0, str(SCRIPTS))


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod); return mod


_f4 = load("_f4_ready", REPO / "tests/unit/fable-f4-ready-check.test.py")
core_files = load("core_files_dec19d", SCRIPTS / "core_files.py")
agent_files = load("core_agent_files_dec19d", SCRIPTS / "core_agent_files.py")
ceo_repair = load("core_ceo_repair_dec19d", SCRIPTS / "core_ceo_repair.py")
import test_wfc_c3_identity_digest as _c3  # noqa: E402

OPS = "workspace/departments/operations-delivery/IDENTITY.md"
BLOCK = "<!-- CORE-FILES:BEGIN ROLE-CARD -->\n%s\n<!-- CORE-FILES:END ROLE-CARD -->\n"
MISSING = "SOP/memory digests missing"


class ReadyDigests(_f4.ReadyCheck):
    def rewrite(self, new_text, record=True):
        f = self.root / OPS
        old = f.read_bytes(); f.write_text(new_text)
        if record:
            core_files.record_rewrite(self.root / "openclaw.json", "stamp", f, old, new_text)

    def prep(self, text):
        (self.root / OPS).write_text(text)
        return self.snap("before.json")

    def test_machine_block_rewrite_with_record_passes(self):
        before = self.prep("client note\n" + BLOCK % "v1")
        self.rewrite("client note\n" + BLOCK % "v2")
        rc, out = self.verify(before)
        self.assertNotIn(MISSING, out); self.assertEqual(rc, 0, out)

    def test_machine_block_rewrite_without_record_fails(self):
        before = self.prep("client note\n" + BLOCK % "v1")
        self.rewrite("client note\n" + BLOCK % "v2", record=False)
        rc, out = self.verify(before)
        self.assertIn(MISSING, out); self.assertEqual(rc, 1, out)

    def test_dropped_outside_text_with_record_fails(self):
        before = self.prep("client note\n" + BLOCK % "v1")
        self.rewrite(BLOCK % "v2")  # client note dropped; record is truthful about it
        rc, out = self.verify(before)
        self.assertIn(MISSING, out); self.assertEqual(rc, 1, out)

    def test_forged_record_fails(self):
        before = self.prep("client note\n" + BLOCK % "v1")
        old = (self.root / OPS).read_bytes()
        self.rewrite("client note\n" + BLOCK % "v2", record=False)
        f = self.root / OPS
        good = "client note\n" + BLOCK % "v2"
        core_files.record_rewrite(self.root / "openclaw.json", "stamp", f, old, good)
        f.write_text(BLOCK % "v2")  # outside text vanishes after the record was written
        rc, out = self.verify(before)
        self.assertIn(MISSING, out); self.assertEqual(rc, 1, out)

    def test_updater_receipt_rewrite_is_not_loss(self):
        d = self.root / "workspace/departments/operations-delivery"
        r = d / ".sop-files-move.receipt.json"
        r.write_text('{"moved": 1}\n')
        before = self.snap("before.json")
        r.write_text('{"moved": 2}\n')
        rc, out = self.verify(before)
        self.assertNotIn(MISSING, out); self.assertEqual(rc, 0, out)
        r.unlink()
        self.assertEqual(self.verify(self.snap("b2.json"))[0], 0)

    def test_receipt_never_in_snapshot_digests(self):
        d = self.root / "workspace/departments/operations-delivery"
        (d / ".sop-files-move.receipt.json").write_text('{"moved": 1}\n')
        a = json.loads(self.snap("a.json").read_text())["digests"]
        (d / ".sop-files-move.receipt.json").unlink()
        b = json.loads(self.snap("b.json").read_text())["digests"]
        self.assertEqual(a, b)

    def test_real_client_sop_still_counts(self):
        before = self.snap("before.json")
        (self.root / "workspace/departments/operations-delivery/how-to.md").unlink()
        rc, out = self.verify(before)
        self.assertIn(MISSING, out); self.assertEqual(rc, 1, out)


    # --- checker break-it pass ---------------------------------------------
    def test_record_for_other_path_cannot_hide_deleted_sop(self):
        # a truthful-looking row naming an intact file must not cover a real deleted SOP
        (self.root / OPS).write_text("client note\n" + BLOCK % "v1")
        sop = self.root / "workspace/departments/operations-delivery/how-to.md"
        lost = sop.read_bytes()
        before = self.snap("before.json")
        sop.unlink()
        ident = (self.root / OPS).read_text()
        core_files.record_rewrite(self.root / "openclaw.json", "stamp", self.root / OPS, lost, ident)
        rows = json.loads((self.root / "state/sop-transformations.json").read_text())["transformations"]
        rows[-1]["old_outside_sha256"] = rows[-1]["new_outside_sha256"] = core_files.outside_sha(ident)
        (self.root / "state/sop-transformations.json").write_text(json.dumps({"transformations": rows}))
        rc, out = self.verify(before)
        self.assertIn(MISSING, out); self.assertEqual(rc, 1, out)

    def test_client_file_named_like_receipt_still_counts(self):
        d = self.root / "workspace/departments/operations-delivery"
        (d / ".client-notes.receipt.json").write_text('{"client": "mine"}\n')
        before = self.snap("before.json")
        (d / ".client-notes.receipt.json").unlink()
        rc, out = self.verify(before)
        self.assertIn(MISSING, out); self.assertEqual(rc, 1, out)

    def test_core05_identity_rewrite_and_rename_pass_with_record(self):
        # the real 7:36 PM writer: CORE-05 apply + scope _put_block, heading renamed
        f = self.root / OPS
        f.write_text("# Old Name\n" + agent_files.BLOCK % "IDENTITY" + "\nv1\n"
                     + agent_files.END % "IDENTITY" + "\n\nclient line\n")
        before = self.snap("before.json")
        new = "# New Name\n" + agent_files.BLOCK % "IDENTITY" + "\nv2\n" + agent_files.END % "IDENTITY"
        self.assertEqual(agent_files.apply(f, agent_files.IDENTITY_BLOCK, new, 1200), "updated")
        b, e = "<!-- CORE-05:BEGIN SCOPE-IDENTITY -->", "<!-- CORE-05:END SCOPE-IDENTITY -->"
        self.assertEqual(ceo_repair._put_block(f, b, e, b + "\nscope\n" + e + "\n"), "appended")
        self.assertIn("client line", f.read_text())
        rc, out = self.verify(before)
        self.assertNotIn(MISSING, out); self.assertEqual(rc, 0, out)


class Core05CarryOver(unittest.TestCase):
    def test_text_between_heading_and_identity_block_is_carried(self):
        import tempfile
        d = Path(tempfile.mkdtemp(prefix="dec19c05-"))
        (d / "openclaw.json").write_text("{}")
        f = d / "IDENTITY.md"
        f.write_text("# Name\nCLIENT-OWNED-LINE keep me\n" + agent_files.BLOCK % "IDENTITY"
                     + "\nv1\n" + agent_files.END % "IDENTITY" + "\n")
        new = "# Name\n" + agent_files.BLOCK % "IDENTITY" + "\nv2\n" + agent_files.END % "IDENTITY"
        self.assertEqual(agent_files.apply(f, agent_files.IDENTITY_BLOCK, new, 1200), "updated")
        self.assertIn("CLIENT-OWNED-LINE keep me", f.read_text())
        row = json.loads((d / "state/sop-transformations.json").read_text())["transformations"][-1]
        self.assertEqual(row["old_outside_sha256"], row["new_outside_sha256"])


class CoreFilesCarryOver(_c3.IdentityDigestSync):
    def test_apply_keeps_outside_text_and_records_rewrite(self):
        root = self.fresh("carry")
        self.assert_consolidated(self.run_conv(root))
        ident = self.identity(root)
        ident.write_text(ident.read_text() + "\nCLIENT-OWNED-LINE keep me\n")
        proc = self.run_core_files(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        text = ident.read_text()
        self.assertIn("CLIENT-OWNED-LINE keep me", text)
        rows = json.loads((Path(root) / "state" / "sop-transformations.json").read_text())["transformations"]
        row = [r for r in rows if r["path"] == str(ident) and r["authority"] == "core-files"][-1]
        self.assertEqual(row["old_outside_sha256"], row["new_outside_sha256"])
        self.assertEqual(row["new_outside_sha256"], core_files.outside_sha(text))
        self.assertNotEqual(row["old_file_sha256"], row["new_file_sha256"])



for _cls, _base in ((ReadyDigests, _f4.ReadyCheck), (CoreFilesCarryOver, _c3.IdentityDigestSync)):
    for _n in dir(_base):  # run only this file's tests, not the inherited ones
        if _n.startswith("test_") and _n not in _cls.__dict__: setattr(_cls, _n, None)

if __name__ == "__main__":
    unittest.main()
