#!/usr/bin/env python3
"""N3 (Monique B2): consolidated box stuck completed=false forever.

Receipt completed=false refused="memory hash changed during convert";
_moved_digests_ok failed 11/55 moved files, all AGENTS.md restamped to
canonical workspace bytes by link-shared (old bytes in .bak-unify beside).
Fix: shared-core basename passes when digest == canonical workspace copy;
F1 consolidated branches in do_convert/do_add clear completed/refused when
proof passes; non-shared tamper and non-canonical shared tamper still fail.

Run: python3 -I test_n3_moved_digests.py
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
from test_canary_convert_finish import CANONICAL_JOBS, STUB  # noqa: E402
from test_wfc_core09_convert import build_tree  # noqa: E402

CONVERTER = HERE / "core-company-convert.py"
SHARED = ("AGENTS.md", "TOOLS.md", "USER.md", "ROSTER.md")


def load_conv():
    spec = importlib.util.spec_from_file_location("conv_n3", str(CONVERTER))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def wj(p, v):
    p = Path(p); p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(v, indent=2), encoding="utf-8")


class N3MovedDigestsUnit(unittest.TestCase):
    """Direct _moved_digests_ok proof (no full convert needed)."""

    def setUp(self):
        self.cc = load_conv()
        self.tmp = Path(tempfile.mkdtemp(prefix="n3-unit-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.ws = self.tmp / "workspace"
        self.depts = self.ws / "departments"
        self.agents = self.tmp / "agents"
        for d in (self.ws, self.depts, self.agents):
            d.mkdir(parents=True, exist_ok=True)
        # canonical workspace copies
        self.canon = {}
        for name in SHARED:
            p = self.ws / name
            p.write_text("canonical %s\n" % name)
            self.canon[name] = sha(p)
        self.box = self.cc.Box(self.tmp)
        # Box() puts receipt under workspace/; CEO workspace defaults there.

    def receipt_for(self, rows):
        """rows: list of (path, recorded_bytes_text). Returns receipt dict."""
        files, hashes = [], {}
        for path, recorded in rows:
            files.append(str(path))
            hashes[str(path)] = sha_text(recorded)
            for k in self.cc._rel_keys(str(path), self.depts, self.agents):
                hashes[k] = sha_text(recorded)
        return {"files_moved": files, "moved_hashes": hashes}

    def check(self, receipt):
        return self.cc._moved_digests_ok(receipt, self.depts, self.agents, box=self.box)

    def test_shared_restamped_to_canonical_passes(self):
        rows = []
        for i in range(3):
            for name in ("AGENTS.md", "TOOLS.md"):
                folder = self.depts / ("dept-%d" % i)
                folder.mkdir(parents=True, exist_ok=True)
                p = folder / name
                p.write_text("canonical %s\n" % name)  # restamped
                (folder / (name + ".bak-unify-20260101-000000")).write_text("old %s\n" % name)
                rows.append((p, "old %s\n" % name))
        ok, why = self.check(self.receipt_for(rows))
        self.assertTrue(ok, why)

    def test_shared_noncanonical_still_fails(self):
        folder = self.depts / "dept-x"; folder.mkdir(parents=True, exist_ok=True)
        p = folder / "AGENTS.md"; p.write_text("tampered\n")
        ok, why = self.check(self.receipt_for([(p, "old AGENTS.md\n")]))
        self.assertFalse(ok, why)
        self.assertIn("digest mismatch", why)

    def test_nonshared_tamper_still_fails(self):
        folder = self.depts / "dept-x"; folder.mkdir(parents=True, exist_ok=True)
        p = folder / "MEMORY.md"; p.write_text("tampered\n")
        ok, why = self.check(self.receipt_for([(p, "old memory\n")]))
        self.assertFalse(ok, why)

    def test_nonshared_unchanged_passes(self):
        folder = self.depts / "dept-x"; folder.mkdir(parents=True, exist_ok=True)
        p = folder / "MEMORY.md"; p.write_text("old memory\n")
        ok, why = self.check(self.receipt_for([(p, "old memory\n")]))
        self.assertTrue(ok, why)

    def test_shared_missing_still_fails(self):
        p = self.depts / "dept-x" / "AGENTS.md"
        ok, why = self.check(self.receipt_for([(p, "old\n")]))
        self.assertFalse(ok, why)

    def test_no_box_keeps_strict(self):
        # Legacy callers without box: restamped shared must still fail (teeth).
        folder = self.depts / "dept-x"; folder.mkdir(parents=True, exist_ok=True)
        p = folder / "AGENTS.md"; p.write_text("canonical AGENTS.md\n")
        r = self.receipt_for([(p, "old AGENTS.md\n")])
        ok, _ = self.cc._moved_digests_ok(r, self.depts, self.agents)
        self.assertFalse(ok)


def sha_text(s):
    return hashlib.sha256(s.encode()).hexdigest()


class N3ConsolidatedE2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="n3-e2e-"))
        cls.stub = cls.tmp / "bin"; cls.stub.mkdir()
        cls.base = build_tree(cls.tmp / "base" / ".openclaw", cls.stub)
        exe = cls.stub / "openclaw"
        exe.write_text(STUB % {"python": sys.executable}, encoding="utf-8")
        exe.chmod(0o755)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def fresh_consolidated(self, name):
        wj(self.stub / "jobs.json", CANONICAL_JOBS)
        dst = self.tmp / name / ".openclaw"
        shutil.copytree(self.base, dst)
        proc = self.run_conv(dst)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("STATUS=consolidated", proc.stdout, proc.stdout + proc.stderr)
        return dst

    def run_conv(self, root, phase="convert"):
        env = dict(os.environ)
        env["HOME"] = str(Path(root).parent)
        env["PATH"] = str(self.stub) + os.pathsep + env.get("PATH", "")
        env["STUB_BOX"] = str(root)
        env["STUB_JOBS"] = str(self.stub / "jobs.json")
        return subprocess.run([sys.executable, "-I", str(CONVERTER), "--root", str(root),
                               "--apply", "--phase", phase],
                              capture_output=True, text=True, timeout=600, env=env)

    def restamp(self, root):
        """Simulate Monique: stale receipt + 11 shared moved files restamped."""
        rp = root / "workspace" / ".core-company-convert.receipt.json"
        receipt = json.loads(rp.read_text())
        receipt["completed"] = False
        receipt["refused"] = "memory hash changed during convert"
        # canonical = workspace root copies written by converter/link-shared;
        # fixture CEO workspace resolves to <root>/workspace.
        ws = root / "workspace"
        for n in SHARED[:3]:
            if not (ws / n).is_file():
                (ws / n).write_text("canonical %s\n" % n)
        moved = list(receipt.get("files_moved") or [])
        hashes = dict(receipt.get("moved_hashes") or {})
        targets = []
        for raw in moved:
            if Path(raw).name in SHARED[:3]:
                targets.append(Path(raw))
        # also craft 11 moved AGENTS.md entries if fixture recorded fewer
        depts = ws / "departments"
        i = 0
        while len(targets) < 11:
            folder = depts / ("n3-dept-%d" % i); folder.mkdir(parents=True, exist_ok=True)
            p = folder / "AGENTS.md"
            if not p.is_file():
                p.write_text("old AGENTS.md %d\n" % i)
            targets.append(p); i += 1
            if i > 30: break
        for p in targets[:11]:
            old = p.read_bytes()
            bak = p.with_name(p.name + ".bak-unify-20260101-000000")
            if not bak.exists():
                bak.write_bytes(old)
            # recorded digest stays old bytes; live file becomes canonical
            canon = ws / p.name
            p.write_bytes(canon.read_bytes())
            if str(p) not in moved:
                moved.append(str(p))
            hashes[str(p)] = sha_text(old.decode())
        receipt["files_moved"] = moved
        receipt["moved_hashes"] = hashes
        wj(rp, receipt)
        return rp, targets[:11]

    def test_consolidated_apply_clears_stale_receipt(self):
        root = self.fresh_consolidated("clear")
        rp, _ = self.restamp(root)
        proc = self.run_conv(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("STATUS=consolidated", proc.stdout, proc.stdout + proc.stderr)
        r = json.loads(rp.read_text())
        self.assertTrue(r.get("completed") is True, r.get("refused"))
        self.assertNotIn("refused", r)

    def test_tampered_nonshared_keeps_failed(self):
        root = self.fresh_consolidated("tamper-nonshared")
        rp, _ = self.restamp(root)
        r = json.loads(rp.read_text())
        files = list(r.get("files_moved") or [])
        nonshared = [Path(f) for f in files if Path(f).name not in SHARED]
        self.assertTrue(nonshared, "no non-shared moved file in fixture receipt")
        nonshared[0].write_text("tampered non-shared\n")
        proc = self.run_conv(root)
        self.assertNotIn("STATUS=consolidated", proc.stdout)
        r2 = json.loads(rp.read_text())
        self.assertFalse(r2.get("completed") is True)

    def test_tampered_shared_noncanonical_keeps_failed(self):
        root = self.fresh_consolidated("tamper-shared")
        rp, targets = self.restamp(root)
        targets[0].write_text("not canonical tamper\n")
        proc = self.run_conv(root)
        self.assertNotIn("STATUS=consolidated", proc.stdout)
        r2 = json.loads(rp.read_text())
        self.assertFalse(r2.get("completed") is True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
