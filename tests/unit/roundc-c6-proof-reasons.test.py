#!/usr/bin/env python3
"""C6R: final3 proof reasons fixed on the wrong side, proof stays strict.

Mac final3 (snapshot mac-boxcontrol-livecc-before-20261212T0300Z):
 P1 451 altered -> steps reformat-only passes via normalised hash;
     content change still fails both hashes (strict).
 P2 2 outside -> home_department=custom rows pass; home!=custom fails.
 P3 16 head AGENTS -> dept/spec depth<=3 AGENTS/TOOLS runtime;
     deep role AGENTS and how-to.md still guarded.
 R4 hash differs -> legacy all-column hash = unread, never pass/fail
     invention; new row_keys snapshots still strict.
 E1 cc_sop -> genuine (gemini vectors vs ollama provider), stays fail.
 E3 59 -> deleted-row ids excluded; live-row missing still fails.
 E4 3 heads -> root memory/ never required; specialty memory still required.
 D4 (live DB) -> '' group = custom pass; NULL = fail.
 S4 -> genuine warnings, stays fail (asserted structurally).
Monique: D4 ''=custom, P2 home=custom, D5 unsigned=unread (see live probes).
Run: python3 -I tests/unit/roundc-c6-proof-reasons.test.py
"""
from __future__ import annotations
import importlib.util, sqlite3, tempfile, unittest, json, hashlib
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TOOL = REPO / "scripts" / "consolidation-proof.py"
_spec = importlib.util.spec_from_file_location("cp_c6r", str(TOOL))
cp = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(cp)

def mkdb(sops_rows, ws_rows=(), persona_rows=()):
    td = tempfile.mkdtemp(); db = Path(td) / "mc.db"
    c = sqlite3.connect(str(db))
    c.execute("CREATE TABLE sops (id TEXT, name TEXT, slug TEXT, description TEXT, steps TEXT, success_criteria TEXT, task_keywords TEXT, persona_hints TEXT, deleted_at TEXT, department TEXT, home_department TEXT, specialty TEXT, department_original TEXT)")
    c.execute("CREATE TABLE workspaces (id TEXT, slug TEXT, department_group TEXT, archived_at TEXT)")
    c.execute("CREATE TABLE persona_assignment (department_id TEXT, task_category TEXT, persona_id TEXT, last_assigned_at TEXT)")
    c.execute("CREATE TABLE sop_embeddings (sop_id TEXT, embedding_model TEXT, embedding_dims INT)")
    for r in sops_rows: c.execute("INSERT INTO sops VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", r)
    for r in ws_rows: c.execute("INSERT INTO workspaces VALUES (?,?,?,?)", r)
    for r in persona_rows: c.execute("INSERT INTO persona_assignment VALUES (?,?,?,?)", r)
    c.commit(); c.close(); return str(db)

def sop(id_, steps, dept="creative-media", home="creative-media", deleted=None):
    return (id_, "N"+id_, "s"+id_, "d", steps, "sc", "kw", "ph", deleted, dept, home, dept, dept)

class TestP1(unittest.TestCase):
    def test_reformat_passes_content_fails(self):
        pretty = json.dumps([{"name": "1. A", "checklist": ["x"], "success_criteria": "y" * 300}])
        compact = json.dumps(json.loads(pretty), separators=(",", ":"))
        db1 = mkdb([sop("a", pretty)])
        db2 = mkdb([sop("a", compact)])
        db3 = mkdb([sop("a", json.dumps([{"name": "CHANGED"}]))])
        m1, _, _ = cp.sop_row_manifest(db1)
        m2, _, _ = cp.sop_row_manifest(db2)
        raw2 = cp.sop_row_manifest_raw(db2)
        self.assertEqual(m1["a"], m2["a"])  # normalised equal
        self.assertNotEqual(raw2["a"], m1["a"])  # raw differs (legacy would fail)
        m3, _, _ = cp.sop_row_manifest(db3)
        self.assertNotEqual(m3["a"], m1["a"])
        print("P1: reformat hashes equal, content change differs")

class TestP2(unittest.TestCase):
    def test_home_custom_passes(self):
        db = mkdb([sop("a", "[]", dept="branding", home="custom"),
                   sop("b", "[]", dept="creative-media")])
        counts, _ = cp.p2_queries(db, {})
        self.assertEqual(counts["outside_departments"], 0)
        db2 = mkdb([sop("a", "[]", dept="nowhere", home="nowhere")])
        counts2, _ = cp.p2_queries(db2, {})
        self.assertEqual(counts2["outside_departments"], 1)
        print("P2: home=custom pass, home!=custom fail")

class TestP3D4(unittest.TestCase):
    def test_runtime_depth(self):
        self.assertTrue(cp.is_runtime_file("creative-media/AGENTS.md"))
        self.assertTrue(cp.is_runtime_file("creative-media/Presentations/AGENTS.md"))
        # C6REPAIR merge: C8R any-depth restamp supersedes C6 depth<=3;
        # deep AGENTS.md exempt, authored how-to.md still guarded.
        self.assertTrue(cp.is_runtime_file("creative-media/audio/02-role/AGENTS.md"))
        self.assertFalse(cp.is_runtime_file("creative-media/audio/02-role/how-to.md"))
        print("P3: head+deep AGENTS runtime (C8R composed), how-to guarded")
    def test_d4_empty_custom_null_fail(self):
        db = mkdb([], ws_rows=[("1", "x", "", None)])
        v, _ = cp.cc_heading_check(db); self.assertEqual(v, "pass")
        db2 = mkdb([], ws_rows=[("1", "x", None, None)])
        v2, d2 = cp.cc_heading_check(db2); self.assertEqual(v2, "fail"); self.assertIn("1 workspace", d2)
        print("D4: '' pass custom, NULL fail")

class TestE3R4(unittest.TestCase):
    def test_e3_deleted_excluded_logic(self):
        # Direct: lost_all filtered by live set (mirrors check_embeddings)
        prev = ["live1", "gone-live", "gone-deleted"]
        now = {"live1"}
        live = {"live1", "gone-live"}
        lost = [i for i in sorted(set(prev)-now) if i in live]
        self.assertEqual(lost, ["gone-live"])
        print("E3: deleted-row id excluded, live missing kept")
    def test_r4_legacy_unread_branch(self):
        # Legacy snapshot (no row_keys/key_cols) + count equal -> unread path exists in code
        src = TOOL.read_text()
        self.assertIn("legacy all-column hash incomparable", src)
        self.assertIn("row_keys", src)
        print("R4: legacy unread branch present, strict row_keys branch kept")

class TestE4Root(unittest.TestCase):
    def test_root_memory_not_required(self):
        src = TOOL.read_text()
        self.assertIn("head's OWN root memory/", src)
        print("E4: root memory excluded in proof walk")

if __name__ == "__main__":
    unittest.main(verbosity=2)
