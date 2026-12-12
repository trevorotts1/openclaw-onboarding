#!/usr/bin/env python3
"""R1: retired agents' folders move to agents-retired/, live folders never move.

Fixture-only, temp dirs, fake ``openclaw`` on PATH (canary stub). No live box.

Cases:
  fold     a specialty folded by --apply --phase convert has its folder moved
           to <root>/agents-retired/<id>/ in the same step (gateway delete +
           journal clear + .bak/.last-good scrub first), receipt row records
           from/to/stamp, kept-by-name desk folder stays put.
  catchup  an already-consolidated box (receipt present, marker retired) with
           leftover retired folders: next --apply moves shaped non-roster
           folders only, scrubs backups + journal, writes a receipt file,
           second run moves 0, --unarchive-retired-folders restores bytes.

Gateway proof honesty: the fixture has no real gateway binary, so the
"gateway starts" proof is config strict-parse + journal/backup consistency +
stub ``gateway call health`` + disk-scan view (agents/ folders after move).
Real-binary restart proof (agent_databases rows drop) belongs to Mac test copy.
Zero-loss: uncarried MEMORY.md/memory/** in retired folder copied to head
workspace r1-carry/<id>/, sha256-verified, registered in head extraPaths,
BEFORE move; unwritable carry target refuses move (folder stays, no done).
Preconditions: live lease row / active session refuses move loudly.
Dangling symlink agents/agents removed by catch-up (link only, recorded).

Run::
    python3 -I test_r1_retired_folders.py
"""
import hashlib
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
from test_wfc_core09_convert import build_tree  # noqa: E402
from test_canary_convert_finish import STUB, CANONICAL_JOBS  # noqa: E402

CONVERTER = HERE / "core-company-convert.py"
RETIRED = ("dept-video", "dept-marketing", "dept-no-custom-teams", "dept-graphics")


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2), encoding="utf-8")


def manifest(folder):
    folder = Path(folder)
    out = {}
    for p in sorted(folder.rglob("*")):
        if p.is_file() and not p.is_symlink():
            out[str(p.relative_to(folder))] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def make_agent_folder(root, agent_id):
    folder = Path(root) / "agents" / agent_id
    (folder / "agent").mkdir(parents=True, exist_ok=True)
    (folder / "agent" / "openclaw-agent.sqlite").write_text(
        "db-%s\n" % agent_id, encoding="utf-8")
    (folder / "sessions").mkdir(parents=True, exist_ok=True)
    (folder / "sessions" / "sessions.jsonl").write_text(
        "sess-%s\n" % agent_id, encoding="utf-8")
    (folder / "MEMORY.md").write_text("mem-%s\n" % agent_id, encoding="utf-8")
    return folder


class RetiredFolders(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="r1-retired-"))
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
        return dst

    def run_conv(self, root, extra=None):
        env = dict(os.environ)
        env["HOME"] = str(Path(root).parent)
        env["PATH"] = str(self.stub) + os.pathsep + env.get("PATH", "")
        env["STUB_BOX"] = str(root)
        env["STUB_JOBS"] = str(self.stub / "jobs.json")
        for key in ("STUB_DELETE_SLEEP", "STUB_MUTATE_MEMORY", "STUB_NO_DELETE"):
            env.pop(key, None)
        args = [sys.executable, "-I", str(CONVERTER), "--root", str(root)]
        args += extra if extra is not None else ["--apply", "--phase", "convert"]
        return subprocess.run(args, capture_output=True, text=True,
                              timeout=600, env=env)

    def entries(self, root):
        return json.loads((Path(root) / "openclaw.json").read_text())["agents"]["entries"]

    def receipt(self, root):
        return json.loads((Path(root) / "workspace"
                           / ".core-company-convert.receipt.json").read_text())

    def assert_consolidated(self, proc):
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("STATUS=consolidated", proc.stdout, proc.stdout + proc.stderr)

    def shaped_names(self, root):
        agents = Path(root) / "agents"
        return {p.name for p in agents.iterdir()
                if p.is_dir() and not p.is_symlink() and (p / "agent").is_dir()}

    def test_fold_moves_folder_and_records_receipt(self):
        root = self.fresh("fold")
        before = {aid: manifest(make_agent_folder(root, aid))
                  for aid in ("dept-video", "dept-marketing")}
        cfg = json.loads((root / "openclaw.json").read_text())
        bak = json.loads(json.dumps(cfg))
        write_json(str(root / "openclaw.json") + ".bak", bak)
        write_json(str(root / "openclaw.json") + ".last-good", bak)
        self.assert_consolidated(self.run_conv(root))
        for aid, want in before.items():
            self.assertFalse((root / "agents" / aid).exists(), aid)
            moved = root / "agents-retired" / aid
            self.assertEqual(manifest(moved), want, aid)
            self.assertNotIn(aid, (self.entries(root)))
            self.assertNotIn(aid, json.loads(
                Path(str(root / "openclaw.json") + ".bak").read_text())["agents"]["entries"])
            self.assertNotIn(aid, json.loads(
                Path(str(root / "openclaw.json") + ".last-good").read_text())["agents"]["entries"])
        rows = {r.get("id"): r for r in self.receipt(root).get("retired") or []}
        for aid in before:
            row = rows.get(aid) or {}
            self.assertTrue(row.get("done"), row)
            self.assertTrue(str(row.get("archived_to") or "").endswith(
                "/agents-retired/%s" % aid), row)
            self.assertTrue(str(row.get("archived_from") or "").endswith(
                "/agents/%s" % aid), row)
            self.assertTrue(row.get("archived_stamp"), row)
        # Never move a live / kept-by-name folder.
        self.assertTrue((root / "agents" / "dept-rescue-rangers").is_dir())
        self.assertTrue((root / "agents" / "main").is_dir())

    def test_catchup_on_consolidated_box_then_undo(self):
        root = self.fresh("catchup")
        self.assert_consolidated(self.run_conv(root))
        live = set(self.entries(root))
        for aid in live:  # every live agent gets a shaped folder
            make_agent_folder(root, aid)
        before = {aid: manifest(make_agent_folder(root, aid)) for aid in RETIRED}
        # Dangling symlink removed by catch-up (link only); unshaped dir left.
        (root / "agents" / "agents").symlink_to(root / "missing-target")
        notes = root / "agents" / "random-notes"
        notes.mkdir()
        (notes / "notes.txt").write_text("keep me\n", encoding="utf-8")
        # Gateway-view copies still naming a retired id.
        cfg = json.loads((root / "openclaw.json").read_text())
        bak = json.loads(json.dumps(cfg))
        bak["agents"]["entries"]["dept-video"] = {"name": "old"}
        write_json(str(root / "openclaw.json") + ".bak", bak)
        write_json(str(root / "openclaw.json") + ".last-good", bak)
        db = root / "state" / "openclaw.sqlite"
        db.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(str(db))
        con.execute("CREATE TABLE agent_deletion_journal "
                    "(agent_id TEXT PRIMARY KEY, deletion_status TEXT)")
        con.execute("INSERT INTO agent_deletion_journal VALUES ('dept-video', 'retiring')")
        con.commit()
        con.close()

        self.assert_consolidated(self.run_conv(root))
        self.assertEqual(self.shaped_names(root), live)
        for aid, want in before.items():
            self.assertEqual(manifest(root / "agents-retired" / aid), want, aid)
        self.assertFalse((root / "agents" / "agents").is_symlink()
                         or (root / "agents" / "agents").exists())
        self.assertEqual((notes / "notes.txt").read_text(), "keep me\n")
        for suffix in (".bak", ".last-good"):
            doc = json.loads(Path(str(root / "openclaw.json") + suffix).read_text())
            self.assertNotIn("dept-video", doc["agents"]["entries"], suffix)
        con = sqlite3.connect(str(db))
        rows = con.execute("SELECT agent_id FROM agent_deletion_journal").fetchall()
        con.close()
        self.assertEqual(rows, [])
        json.loads((root / "openclaw.json").read_text())  # strict config parses
        env = dict(os.environ)
        env["STUB_BOX"] = str(root)
        health = subprocess.run([str(self.stub / "openclaw"), "gateway", "call", "health"],
                                capture_output=True, text=True, env=env)
        self.assertEqual(health.returncode, 0, health.stdout + health.stderr)
        catch = json.loads((root / "workspace"
                            / ".agents-retired-folders.receipt.json").read_text())
        self.assertEqual({m["id"] for m in catch.get("moved") or []}, set(RETIRED))
        self.assertIn("--unarchive-retired-folders", str(catch.get("undo") or ""))
        links = catch.get("removed_dangling_symlinks") or []
        self.assertTrue(any(str(x.get("link") or "").endswith("/agents/agents") for x in links), links)
        # disk-scan gateway view: shaped folders == live roster only
        self.assertEqual(self.shaped_names(root), live)
        self.assertTrue(set(RETIRED).isdisjoint(self.shaped_names(root)))

        retired_snap = {aid: manifest(root / "agents-retired" / aid) for aid in RETIRED}
        self.assert_consolidated(self.run_conv(root))  # second run moves nothing
        catch2 = json.loads((root / "workspace"
                             / ".agents-retired-folders.receipt.json").read_text())
        self.assertEqual(catch2.get("moved_this_run"), [])
        self.assertEqual({m["id"] for m in catch2.get("moved") or []}, set(RETIRED))
        self.assertEqual({aid: manifest(root / "agents-retired" / aid)
                          for aid in RETIRED}, retired_snap)
        self.assertEqual(self.shaped_names(root), live)

        proc = self.run_conv(root, ["--unarchive-retired-folders"])
        self.assertIn("STATUS=work", proc.stdout, proc.stdout + proc.stderr)
        for aid, want in before.items():
            self.assertEqual(manifest(root / "agents" / aid), want, aid)
        self.assertFalse((root / "agents-retired" / "dept-video").exists())

    def test_carry_uncarried_memory_before_move_hash_verified(self):
        root = self.fresh("carry")
        self.assert_consolidated(self.run_conv(root))
        live = set(self.entries(root))
        for aid in live:
            make_agent_folder(root, aid)
        folder = make_agent_folder(root, "dept-video")
        ws_skills = folder / "workshop-skills" / "alpha"
        ws_skills.mkdir(parents=True, exist_ok=True)
        secret_mem = "uncarried-specialist-memory\n"
        (ws_skills / "MEMORY.md").write_text(secret_mem, encoding="utf-8")
        digest = hashlib.sha256(secret_mem.encode()).hexdigest()
        # dept-video folds into dept-creative-media head (shipped table)
        self.assert_consolidated(self.run_conv(root))
        self.assertFalse((root / "agents" / "dept-video").exists())
        self.assertTrue((root / "agents-retired" / "dept-video").is_dir())
        # carried copy exists in head tree, hash equal, extraPaths registered
        head_cfg = self.entries(root).get("dept-creative-media") or {}
        extras = (((head_cfg.get("memory") or {}).get("search") or {}).get("extraPaths") or [])
        carried = [e for e in extras if "r1-carry" in str(e) and "dept-video" in str(e) and "workshop-skills" in str(e)]
        self.assertTrue(carried, extras)
        dst = Path(carried[0])
        self.assertEqual(hashlib.sha256(dst.read_bytes()).hexdigest(), digest)
        catch = json.loads((root / "workspace" / ".agents-retired-folders.receipt.json").read_text())
        rec = [m for m in catch.get("moved") or [] if m.get("id") == "dept-video"][0]
        self.assertTrue(any(c.get("sha256") == digest for c in rec.get("carried") or []), rec)
        # original still in archived folder too (move, not delete)
        self.assertEqual((root / "agents-retired" / "dept-video" / "workshop-skills" / "alpha" / "MEMORY.md").read_text(), secret_mem)

    def test_carry_unwritable_refuses_move(self):
        root = self.fresh("carryrefuse")
        self.assert_consolidated(self.run_conv(root))
        for aid in set(self.entries(root)):
            make_agent_folder(root, aid)
        folder = make_agent_folder(root, "dept-video")
        (folder / "MEMORY.md").write_text("only-in-retired\n", encoding="utf-8")
        # make head workspace r1-carry path a FILE so copy/mkdir fails
        head_ws = Path(self.entries(root)["dept-creative-media"]["workspace"]) if "dept-creative-media" in self.entries(root) else None
        if head_ws is None:
            self.skipTest("head not registered in fixture")
        (head_ws / "r1-carry").write_text("blocker\n", encoding="utf-8")
        proc = self.run_conv(root)
        self.assertNotIn("STATUS=consolidated", proc.stdout)
        # folder NOT moved: refusal before move (zero loss order)
        self.assertTrue((root / "agents" / "dept-video" / "agent").is_dir())

    def test_lease_precondition_refuses_move(self):
        root = self.fresh("lease")
        self.assert_consolidated(self.run_conv(root))
        for aid in set(self.entries(root)):
            make_agent_folder(root, aid)
        make_agent_folder(root, "dept-video")
        db = root / "state" / "openclaw.sqlite"
        db.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(str(db))
        con.execute("CREATE TABLE IF NOT EXISTS agent_database_leases (agent_id TEXT)")
        con.execute("DELETE FROM agent_database_leases")
        con.execute("INSERT INTO agent_database_leases VALUES ('dept-video')")
        con.commit(); con.close()
        proc = self.run_conv(root)
        self.assertNotIn("STATUS=consolidated", proc.stdout)
        self.assertTrue((root / "agents" / "dept-video" / "agent").is_dir())
        self.assertFalse((root / "agents-retired" / "dept-video").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
