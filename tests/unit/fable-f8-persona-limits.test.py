#!/usr/bin/env python3
"""Fable item 8 (Trevor decision): persona limits are warnings.

Cases:
  A  Own huge text (5,000+ chars, over soft 1,200, under gateway 20,000) is
     untouched byte-for-byte by --apply; --check warns (over_hard=0), rc 0
     when nothing else is wrong is proven via over_hard count, not rc alone
     (missing/SOUL gaps in the fixture may still exit 1 -- see helper note).
  B  Verified PRESERVED tail (real blocks= hashes) moves to
     identity-archive/PRESERVED-tail.<stamp>.md byte-identical to the tail;
     head text intact; whole original archived; rerun changes nothing.
  C  Fake-marker tail (own text) is never cut.
  D  Shipped template over soft limit: written whole + SOUL.overflow.md
     beside with full card; over gateway limit alone raises.
  E  Proof F1: soft over -> "listed" warning, no fail; over gateway -> fail;
     gateway limit reads agents.defaults.bootstrapMaxChars, else 20000.

Run: python3 -I tests/unit/fable-f8-persona-limits.test.py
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
CORE_FILES = SCRIPTS / "core_files.py"
PROOF = REPO / "scripts" / "consolidation-proof.py"
sys.path.insert(0, str(SCRIPTS))


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _append_block(agent, stamp, blocks):
    hashes = ",".join(
        hashlib.sha256(b.strip().encode("utf-8")).hexdigest()[:16]
        for b in blocks)
    return ("<!-- PRESERVED FROM %s AGENTS.md (unification %s) "
            "blocks=%s -->\n%s\n" % (agent, stamp, hashes,
                                    "\n\n".join(blocks)))


# Reuse test_core_files Box harness shape (kept local: one small fixture).
SHARED = "## SHARED RULE\n\nShared paragraph that must never be copied in.\n"


class Box:
    def __init__(self, root):
        self.root = Path(root)
        (self.root / "departments").mkdir(parents=True)
        self.ceo = self.root / "ceo"
        self.ceo.mkdir()
        for n in ("AGENTS.md", "TOOLS.md", "USER.md"):
            (self.ceo / n).write_text(SHARED, encoding="utf-8")
        self.state = self.root / ".workforce-build-state.json"
        self.state.write_text(json.dumps({"companySlug": "testco"}))
        self.config = self.root / "openclaw.json"
        self.config.write_text(json.dumps({
            "agents": {"entries": {
                "main": {"workspace": str(self.ceo),
                         "subagents": {"allowAgents": ["*"]}}}},
            "tools": {"sessions": {"visibility": "all"},
                      "agentToAgent": {"enabled": True, "allow": ["*"]}},
        }, indent=2))

    def add(self, agent_id, ws):
        ws = Path(ws)
        ws.mkdir(parents=True, exist_ok=True)
        for n in ("AGENTS.md", "TOOLS.md", "USER.md"):
            if not (ws / n).exists():
                (ws / n).write_text(SHARED, encoding="utf-8")
        data = json.loads(self.config.read_text())
        data["agents"]["entries"][agent_id] = {"workspace": str(ws)}
        self.config.write_text(json.dumps(data, indent=2))

    def run(self, *args):
        env = dict(os.environ)
        env["HOME"] = str(self.root / "home")
        (self.root / "home").mkdir(parents=True, exist_ok=True)
        cmd = [sys.executable, "-I", "-B", str(CORE_FILES), "--root", str(self.root),
               "--state", str(self.state), "--config", str(self.config), *args]
        return subprocess.run(cmd, capture_output=True, text=True, env=env)


class F8Tests(unittest.TestCase):
    def test_A_own_huge_untouched_check_warns(self):
        with tempfile.TemporaryDirectory() as td:
            box = Box(Path(td) / "box")
            ws = box.root / "departments" / "marketing-growth"
            ws.mkdir(parents=True)
            own = "\n\n".join("My own long standard number %d." % i
                              for i in range(200))  # >5,000 chars
            self.assertGreater(len(own), 5000)
            ident = ws / "IDENTITY.md"
            ident.write_text(own + "\n", encoding="utf-8")
            before = ident.read_bytes()
            box.add("dept-marketing-growth", ws)
            r = box.run("--apply")
            self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
            after = ident.read_text(encoding="utf-8")
            self.assertIn(own, after, "own text kept whole, byte for byte")
            self.assertEqual(after.count("My own long standard"), own.count("My own long standard"))
            c = box.run("--check", "--json")
            data = json.loads(c.stdout[c.stdout.index("{"):c.stdout.rindex("}") + 1])
            self.assertEqual(data["over_hard"], 0)
            self.assertGreater(data["over"], 0, "soft overage still counted as warning")
            self.assertEqual(data["gateway_limit"], 20000)

    def test_B_verified_tail_moves_beside_byte_identical(self):
        with tempfile.TemporaryDirectory() as td:
            box = Box(Path(td) / "box")
            ws = box.root / "departments" / "marketing-growth"
            ws.mkdir(parents=True)
            blocks = ["Appended shared paragraph %d." % i for i in range(80)]
            tail = "".join(_append_block("marketing-growth",
                                         "20260101T000000Z", [b]) for b in blocks)
            head = "# Head\n\nUnique persona line HEAD-888.\n\n"
            ident = ws / "IDENTITY.md"
            ident.write_text(head + tail, encoding="utf-8")
            original = ident.read_bytes()
            box.add("dept-marketing-growth", ws)
            r = box.run("--apply")
            self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
            after = ident.read_text(encoding="utf-8")
            self.assertIn("Unique persona line HEAD-888.", after)
            self.assertNotIn("<!-- PRESERVED FROM", after)
            receipt = json.loads((box.root / ".core-files.receipt.json").read_text())
            row = receipt["files"][str(ident)]
            self.assertEqual(Path(row["archive"]).read_bytes(), original)
            ref = Path(row["preserved_tail"])
            self.assertTrue(ref.is_file())
            self.assertEqual(ref.read_bytes(), tail.encode("utf-8"),
                             "beside copy byte-identical to the moved tail")
            snap = ident.read_bytes()
            self.assertEqual(box.run("--apply").returncode, 0)
            self.assertEqual(ident.read_bytes(), snap, "rerun changes nothing")

    def test_C_fake_marker_own_tail_never_cut(self):
        with tempfile.TemporaryDirectory() as td:
            box = Box(Path(td) / "box")
            ws = box.root / "departments" / "marketing-growth"
            ws.mkdir(parents=True)
            tail = "\n\n".join("Genuine own passage %d." % i for i in range(60))
            ident = ws / "IDENTITY.md"
            ident.write_text(
                "# Head\n\n<!-- PRESERVED FROM marketing-growth AGENTS.md "
                "(unification 20260101T000000Z) blocks=abc123 -->\n" + tail + "\n",
                encoding="utf-8")
            box.add("dept-marketing-growth", ws)
            self.assertEqual(box.run("--apply").returncode, 0)
            after = ident.read_text(encoding="utf-8")
            self.assertIn("Genuine own passage 59.", after)
            self.assertIn("<!-- PRESERVED FROM", after)

    def test_D_shipped_over_soft_beside_over_gateway_fails(self):
        caf = _load("caf_f8", SCRIPTS / "core_agent_files.py")
        table = caf.department_table()
        dept = dict(table["departments"]["marketing-growth"])
        dept["soul"] = {"standards": ["x" * 2000], "voice": "loud"}
        with tempfile.TemporaryDirectory() as td:
            out = caf.write_head_files(dept, Path(td) / "d", "Head Of Marketing & Growth")
            self.assertEqual(sorted(out.values()), ["created"] * 3)
            self.assertIn("x" * 2000, (Path(td) / "d" / "SOUL.md").read_text())
            beside = Path(td) / "d" / "SOUL.overflow.md"
            self.assertTrue(beside.is_file())
            self.assertIn("x" * 2000, beside.read_text())
        dept["soul"] = {"standards": ["x" * 21000], "voice": "loud"}
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(caf.AgentFileTooLarge):
                caf.write_head_files(dept, Path(td) / "d", "Head Of Marketing & Growth")

    def test_E_proof_F1_warn_below_gateway_fail_above(self):
        cp = _load("cp_f8", PROOF)
        self.assertEqual(cp.gateway_bootstrap_limit({}), 20000)
        self.assertEqual(cp.gateway_bootstrap_limit(
            {"agents": {"defaults": {"bootstrapMaxChars": 200000}}}), 200000)
        # Drive check_stability's F1 block via own_file_lengths + Result split:
        # soft over (5,000 > 1,200, <= 20,000) must not be a fail row.
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            (ws / "IDENTITY.md").write_text("o" * 5000, encoding="utf-8")
            (ws / "SOUL.md").write_text("s" * 2500, encoding="utf-8")
            cfg = {"agents": {"entries": {"main": {"workspace": str(ws)}}}}
            rows = cp.own_file_lengths(cfg, {})
            hard = cp.gateway_bootstrap_limit(cfg)
            blocking = [r for r in rows if r[2] > hard]
            self.assertEqual(blocking, [], "5,000/2,500 warn only, never fail")
            (ws / "IDENTITY.md").write_text("o" * 25000, encoding="utf-8")
            rows = cp.own_file_lengths(cfg, {})
            blocking = [r for r in rows if r[2] > hard]
            self.assertTrue(blocking, "25,000 > gateway 20,000 must fail")


if __name__ == "__main__":
    unittest.main(verbosity=2)
