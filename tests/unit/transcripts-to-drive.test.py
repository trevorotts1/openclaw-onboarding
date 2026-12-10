#!/usr/bin/env python3
"""scripts/transcripts-to-drive.py + .sh against fixtures, and the cron wiring that runs them (order R23).

R23: "Transcripts copied to the drive every 30 minutes". This proves:
  1. the copy is INCREMENTAL (first run copies, second run copies nothing, a changed file recopies),
  2. the copy is SAFE (symlinks skipped, a file already inside the dest is never copied over itself,
     nothing is ever deleted in the source or the dest),
  3. the report carries the local folder's size and the age of the newest copy against the
     30-minute contract,
  4. a destination that cannot be used refuses with exit 2 and writes nothing,
  5. the wiring is in lockstep: ensure-pipeline-crons.sh registers it every 30 minutes, manages it,
     audits it, and install.sh copies both files; the wrapper exits 0 on every skip path and copies
     end to end with a fixture drive folder.

Hermetic: private temp dirs for source and dest (TMPDIR is the lane's), never the real ~/.claude and
never the real drive. Run: python3 -I tests/unit/transcripts-to-drive.test.py
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PY = os.path.join(REPO, "scripts", "transcripts-to-drive.py")
SH = os.path.join(REPO, "scripts", "transcripts-to-drive.sh")
ENSURE = os.path.join(REPO, "scripts", "ensure-pipeline-crons.sh")
INSTALL = os.path.join(REPO, "install.sh")


def run(*args, env=None):
    e = dict(os.environ)
    e.pop("TRANSCRIPTS_DRIVE_DIR", None)
    e.pop("PORTABLE_GIT_ROOT", None)
    if env:
        e.update(env)
    return subprocess.run([sys.executable, "-I", PY] + list(args), capture_output=True, text=True, env=e)


class Fixture(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="t2d-")
        self.root = self._td.name
        self.src_a = os.path.join(self.root, ".claude", "projects")
        self.src_b = os.path.join(self.root, ".claude-nine", "projects")
        self.dest = os.path.join(self.root, "drive", "claude-transcripts")
        os.makedirs(self.src_a)
        os.makedirs(self.src_b)
        self.write(os.path.join(self.src_a, "-Users-x", "s1.jsonl"), "one\n" * 10)
        self.write(os.path.join(self.src_a, "-Users-x", "nested", "s2.jsonl"), "two\n" * 20)
        self.write(os.path.join(self.src_b, "-Users-x", "n1.jsonl"), "nine\n" * 5)

    def tearDown(self):
        self._td.cleanup()

    def write(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)

    def read(self, path):
        with open(path) as f:
            return f.read()

    def args(self, *extra):
        return ["--source", self.src_a, "--source", self.src_b, "--dest", self.dest] + list(extra)

    def dest_path(self, label, rel):
        return os.path.join(self.dest, label, rel)

    def report(self):
        with open(os.path.join(self.dest, "transcripts-report.json")) as f:
            return json.load(f)

    # 1 -------------------------------------------------------------------
    def test_first_run_copies_everything_and_second_run_copies_nothing(self):
        r = run(*self.args())
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.read(os.path.join(self.dest, "claude", "-Users-x", "s1.jsonl")), "one\n" * 10)
        self.assertEqual(self.read(os.path.join(self.dest, "claude", "-Users-x", "nested", "s2.jsonl")), "two\n" * 20)
        self.assertEqual(self.read(os.path.join(self.dest, "claude-nine", "-Users-x", "n1.jsonl")), "nine\n" * 5)
        first = self.report()
        self.assertEqual(first["files_copied"], 3)
        self.assertGreater(first["dest_bytes"], 0)
        self.assertTrue(first["fresh"])
        self.assertLessEqual(first["newest_copy_age_seconds"], 30)

        r = run(*self.args())
        self.assertEqual(r.returncode, 0, r.stderr)
        second = self.report()
        self.assertEqual(second["files_copied"], 0)
        self.assertEqual(second["files_unchanged"], 3)

    def test_changed_file_is_recopied(self):
        self.assertEqual(run(*self.args()).returncode, 0)
        time.sleep(0.02)
        self.write(os.path.join(self.src_a, "-Users-x", "s1.jsonl"), "grown\n" * 11)
        self.assertEqual(run(*self.args()).returncode, 0)
        self.assertEqual(self.report()["files_copied"], 1)
        self.assertEqual(self.read(os.path.join(self.dest, "claude", "-Users-x", "s1.jsonl")), "grown\n" * 11)

    # 2 -------------------------------------------------------------------
    def test_symlinks_are_skipped(self):
        os.symlink(os.path.join(self.src_a, "-Users-x", "s1.jsonl"), os.path.join(self.src_a, "-Users-x", "link.jsonl"))
        self.assertEqual(run(*self.args()).returncode, 0)
        self.assertFalse(os.path.exists(os.path.join(self.dest, "claude", "-Users-x", "link.jsonl")))

    def test_a_source_inside_the_dest_is_never_copied_over_itself(self):
        # The earlier one-off move left ~/.claude/projects links pointing at the drive copy. Model the
        # real-path case directly: a file that lives (by real path) under the dest must be skipped.
        inner = os.path.join(self.dest, "claude", "already-there.jsonl")
        self.write(inner, "keep me\n")
        os.symlink(inner, os.path.join(self.src_a, "-Users-x", "points-into-dest.jsonl"))
        before = self.read(inner)
        r = run(*self.args())
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.read(inner), before)
        self.assertEqual(self.report()["files_copied"], 3)

    def test_nothing_is_ever_deleted(self):
        self.assertEqual(run(*self.args()).returncode, 0)
        extra = os.path.join(self.dest, "claude", "-Users-x", "old-kept.jsonl")
        self.write(extra, "old but kept\n")
        os.remove(os.path.join(self.src_a, "-Users-x", "s1.jsonl"))
        self.assertEqual(run(*self.args()).returncode, 0)
        self.assertTrue(os.path.exists(extra), "dest file must survive a run")
        self.assertTrue(os.path.exists(os.path.join(self.dest, "claude", "-Users-x", "s1.jsonl")),
                        "a transcript removed from the source must still exist on the drive")

    def test_no_delete_call_exists_in_the_script(self):
        body = open(PY).read()
        for forbidden in ("os.remove(", "os.unlink(", "shutil.rmtree(", "os.rmdir("):
            self.assertNotIn(forbidden, body, "transcripts-to-drive must never delete: found " + forbidden)

    # 3 -------------------------------------------------------------------
    def test_report_names_the_folder_size_and_freshness_contract(self):
        self.assertEqual(run(*self.args(), "--max-age-seconds", "60").returncode, 0)
        rep = self.report()
        self.assertEqual(rep["max_age_seconds"], 60)
        self.assertEqual(rep["dest"], self.dest)
        self.assertEqual([s["label"] for s in rep["sources"]], ["claude", "claude-nine"])
        self.assertIn("dest_bytes", rep)
        self.assertIn("newest_copy_age_seconds", rep)

    # 4 -------------------------------------------------------------------
    def test_unusable_destination_refuses_with_exit_2(self):
        as_file = os.path.join(self.root, "not-a-folder")
        self.write(as_file, "x")
        r = run("--source", self.src_a, "--dest", as_file)
        self.assertEqual(r.returncode, 2)
        self.assertIn("REFUSED", r.stderr)

    def test_missing_destination_argument_refuses(self):
        env = dict(os.environ)
        r = run("--source", self.src_a)
        self.assertEqual(r.returncode, 2)
        self.assertIn("REFUSED", r.stderr)

    # 5 -------------------------------------------------------------------
    def test_wiring_is_in_lockstep(self):
        ens = open(ENSURE).read()
        ins = open(INSTALL).read()
        self.assertIn('_ensure_health_cron "transcripts-to-drive" "*/30 * * * *" "transcripts-to-drive.sh"', ens)
        managed = ens.split("MANAGED_RECONCILE_CRONS=(", 1)[1].split("\n)", 1)[0]
        self.assertIn('"transcripts-to-drive"', managed)
        audit = ens.split("for _n in ", 1)[1].split("; do", 1)[0]
        self.assertIn('"transcripts-to-drive"', audit)
        loop = ins.split("agent-transcript-cleanup.py", 1)[1].split("; do", 1)[0]
        self.assertIn("transcripts-to-drive.sh", loop)
        self.assertIn("transcripts-to-drive.py", loop)

    def test_wrapper_skips_cleanly_without_a_drive_and_copies_with_one(self):
        e = dict(os.environ)
        e.pop("TRANSCRIPTS_DRIVE_DIR", None)
        e["PORTABLE_GIT_ROOT"] = os.path.join(self.root, "no-such-drive")
        r = subprocess.run(["bash", SH], capture_output=True, text=True, env=e)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("SKIPPED", r.stdout)

        e = dict(os.environ, TRANSCRIPTS_DRIVE_DIR=self.dest, HOME=self.root, PORTABLE_GIT_ROOT=self.root)
        r = subprocess.run(["bash", SH], capture_output=True, text=True, env=e)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(os.path.exists(os.path.join(self.dest, "claude", "-Users-x", "s1.jsonl")))
        self.assertTrue(os.path.exists(os.path.join(self.dest, "transcripts-report.json")))


if __name__ == "__main__":
    unittest.main(verbosity=2)
