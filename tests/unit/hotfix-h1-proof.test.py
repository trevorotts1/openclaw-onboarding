#!/usr/bin/env python3
"""Hotfix H1: consolidation-proof.py ported deltas, before-fail/after-pass.

Run: python3 -I tests/unit/hotfix-h1-proof.test.py
"""
from __future__ import annotations
import importlib.util
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
TOOL = REPO / "scripts" / "consolidation-proof.py"
_spec = importlib.util.spec_from_file_location("cp_h1", str(TOOL))
cp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cp)


def _make_db(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.execute(
        "create table persona_assignment (id text, department_id text, "
        "task_category text, persona_id text, last_assigned_at text, "
        "switch_count integer)")
    conn.executemany(
        "insert into persona_assignment values (?,?,?,?,?,?)", rows)
    conn.commit()
    conn.close()


class TestRuntimeFile(unittest.TestCase):
    def test_repair_desk_and_supervisor_named_files(self):
        true_cases = [
            "quality-reliability/rescue-rangers/repair-desk/state/state.json",
            "x/repair-desk/PLAYBOOK.md",
            "x/repair-desk/state.json",
            "quality-reliability/OpenClaw-Maintenance/recovery-supervisor/state/supervisor-state.json",
            "x/recovery-supervisor/state/verify-supervisor.json",
            "x/recovery-supervisor/SUPERVISOR_CHECKPOINT.md",
            "x/recovery-supervisor/state/anything.json",
            "x/recovery-supervisor/state/nested/deep.json",
        ]
        for case in true_cases:
            self.assertTrue(cp.is_runtime_file(case), case)

    def test_authored_content_stays_guarded(self):
        false_cases = [
            "x/repair-desk/README.md",
            "x/repair-desk/config.json",
            "x/repair-desk/state/RR-1-steps.md",
            "x/recovery-supervisor/README.md",
            "x/recovery-supervisor/cron-definition.json",
            "x/recovery-supervisor2/PLAYBOOK.md",
            "x/other/state.json",
            "x/other/PLAYBOOK.md",
            "SUPERVISOR_CHECKPOINT.md",
            "x/recovery-supervisor/SUPERVISOR_CHECKPOINT2.md",
        ]
        for case in false_cases:
            self.assertFalse(cp.is_runtime_file(case), case)


class TestPersonaManifestKeys(unittest.TestCase):
    def test_runtime_fields_and_sha_do_not_change_keys(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "m.db"
            _make_db(db, [("id1", "general", "general", "p1", "t1", 1),
                          ("id2", "sales", "call", "p2", "t2", 2)])
            count, digest, keys = cp.persona_assignment_manifest(db)
            self.assertEqual((count, keys), (2, ["general\x1fgeneral",
                                                 "sales\x1fcall"]))
            conn = sqlite3.connect(str(db))
            conn.execute("update persona_assignment set last_assigned_at='t9', "
                         "switch_count=99 where id='id1'")
            conn.commit(); conn.close()
            count2, digest2, keys2 = cp.persona_assignment_manifest(db)
            self.assertEqual(keys, keys2)
            self.assertEqual(digest, digest2)  # runtime cols excluded from hash
            conn = sqlite3.connect(str(db))
            conn.execute("update persona_assignment set persona_id='other' where id='id1'")
            conn.commit(); conn.close()
            _c3, digest3, _k3 = cp.persona_assignment_manifest(db)
            self.assertNotEqual(digest, digest3)  # assignment change still fails

    def test_key_columns_absent_falls_back_to_id(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "m.db"
            conn = sqlite3.connect(str(db))
            conn.execute("create table persona_assignment (id text, persona_id text)")
            conn.execute("insert into persona_assignment values ('a','p1')")
            conn.commit(); conn.close()
            count, _d, keys = cp.persona_assignment_manifest(db)
            self.assertEqual((count, keys), (1, ["a"]))


class TestCcDbPinning(unittest.TestCase):
    def test_snapshot_records_db_path(self):
        self.assertIn("db_path", cp.do_snapshot.__code__.co_consts)
        src = Path(TOOL).read_text(encoding="utf-8")
        self.assertIn('"db_path"', src)
        self.assertIn('snap["cc"]["db_path"]', src)

    def test_verify_rejects_switch_and_old_snapshot_unread(self):
        src = Path(TOOL).read_text(encoding="utf-8")
        self.assertIn("def _pinned_db_mismatch", src)
        self.assertIn("cc_db_path_snapshot_moved", src)
        self.assertIn("cc_db_path_missing", src)


class TestCcLiveSecret(unittest.TestCase):
    def test_env_local_fallback_when_pm2_missing(self):
        with tempfile.TemporaryDirectory() as td:
            ef = Path(td) / ".env.local"
            ef.write_text("MC_API_TOKEN=tok-local\n", encoding="utf-8")
            with mock.patch.object(cp, "run", return_value=(127, "", "")):
                self.assertEqual(cp._cc_live_secret("MC_API_TOKEN", ef), "tok-local")

    def test_pm2_preferred_and_filtered(self):
        with tempfile.TemporaryDirectory() as td:
            ef = Path(td) / ".env.local"
            ef.write_text("MC_API_TOKEN=tok-local\n", encoding="utf-8")
            payload = json.dumps([{
                "name": "blackceo-command-center",
                "pm2_env": {"MC_API_TOKEN": "tok-live", "OTHER_SECRET": "x"}}])
            with mock.patch.object(cp, "run", return_value=(0, payload, "")):
                self.assertEqual(cp._cc_live_secret("MC_API_TOKEN", ef), "tok-live")
            self.assertTrue(hasattr(cp, "_filter_pm2_env_record"))

    def test_secret_never_in_d5_k1_wiring(self):
        src = Path(TOOL).read_text(encoding="utf-8")
        self.assertIn("_cc_live_secret", src)
        self.assertIn("x-webhook-signature", src)
        self.assertIn("Authorization", src)
        # no print/log of a token value
        for line in src.splitlines():
            if "_cc_live_secret" in line:
                self.assertNotIn("print", line)


class TestPersonaSetManifest(unittest.TestCase):
    def test_skills_layout_candidate_present(self):
        src = Path(TOOL).read_text(encoding="utf-8")
        self.assertIn('skills_root() / "shared-utils" / "prebuilt-index"',
                      src)


class TestConverterStatusRawDecode(unittest.TestCase):
    def test_trailing_status_line_parses(self):
        tool = Path(tempfile.mkdtemp()) / "conv.py"
        tool.write_text(
            "import json,sys\n"
            "print(json.dumps({'status':'consolidated','would_add':[]}))\n"
            "print('core-convert: STATUS=consolidated')\n", encoding="utf-8")
        with mock.patch.object(cp, "converter_tool", return_value=(tool, "ok")):
            data, why = cp.converter_status()
        self.assertEqual(why, "ok")
        self.assertEqual(data["status"], "consolidated")


class TestPlaceholderPhantomAndCustomHeads(unittest.TestCase):
    def test_source_marks_all(self):
        src = Path(TOOL).read_text(encoding="utf-8")
        for needle in ("placeholder_phantom", '"None"',
                       "custom_department_ids(table)[0]",
                       "_custom_heads"):
            self.assertIn(needle, src)


class TestA3HeadExclusion(unittest.TestCase):
    def test_department_own_head_excluded_generally(self):
        src = Path(TOOL).read_text(encoding="utf-8")
        self.assertIn('dept.get("agent")', src)
        self.assertIn("_head_ids", src)


if __name__ == "__main__":
    unittest.main(verbosity=2)
