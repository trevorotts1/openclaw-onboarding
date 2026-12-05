#!/usr/bin/env python3
"""F-03: real re-index command, run once, retried when pending (I-05).

Prove line (FABLE-FIX-PLAN-20261205.md)::

    HOME=$(mktemp -d) python3 test_wfc_reindex.py

Expected: with a fake ``openclaw`` on PATH that accepts only ``--agent``,
``--force``, ``--verbose`` and exits 2 on anything else, and **no**
``--reindex-cmd`` override: exit 0, fake called exactly once. With a fake that
always fails: exit 4, ``reindexPending: true``; a second ``--apply`` with a
working fake clears it and exits 0.
"""
import json
import os
import pathlib
import stat
import subprocess
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent
SCRIPT = str(HERE / "migrate-departments-to-ten.py")

FAKE_OPENCLAW = r'''#!/usr/bin/env python3
"""A fake `openclaw` that accepts only --agent, --force, --verbose."""
import json, os, sys
args = sys.argv[1:]
log = os.environ["FAKE_OPENCLAW_LOG"]
with open(log, "a", encoding="utf-8") as fh:
    fh.write(json.dumps(args) + "\n")

if args[:3] != ["memory", "index", "--help"] and args[:2] != ["memory", "index"]:
    sys.stderr.write("unknown command: %s\n" % " ".join(args))
    sys.exit(2)
rest = args[2:]
allowed = {"--agent", "--force", "--verbose"}
for token in rest:
    if token == "--help":
        continue
    if token not in allowed:
        sys.stderr.write("unknown flag: %s\n" % token)
        sys.exit(2)
if "--help" in rest:
    for flag in sorted(allowed):
        print(flag)
    sys.exit(0)

# the real run: honour FAKE_OPENCLAW_FAIL
if os.environ.get("FAKE_OPENCLAW_FAIL"):
    sys.stderr.write("index failed\n")
    sys.exit(1)
sys.exit(0)
'''


def _write(path, text="body\n"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class TestReindex(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self.tmp.name)
        self.root = self.base / "departments"
        for specialty in ("marketing", "video", "billing"):
            _write(self.root / specialty / "01-role" / "SOP.md", "sop %s\n" % specialty)
        self.bin = self.base / "bin"
        self.bin.mkdir()
        fake = self.bin / "openclaw"
        fake.write_text(FAKE_OPENCLAW, encoding="utf-8")
        fake.chmod(fake.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        self.log = self.base / "openclaw.log"
        self.home = self.base / "home"
        self.home.mkdir()
        self.receipt = self.base / "receipt.json"
        self.health = self.base / "health.sh"
        self.health.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        self.health.chmod(0o755)

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, *args, fail=False, path_prefix=None):
        env = dict(os.environ,
                   HOME=str(self.home),
                   PATH=(str(path_prefix or self.bin) + os.pathsep + os.environ.get("PATH", "")),
                   FAKE_OPENCLAW_LOG=str(self.log))
        env.pop("FAKE_OPENCLAW_FAIL", None)
        if fail:
            env["FAKE_OPENCLAW_FAIL"] = "1"
        cmd = [sys.executable, SCRIPT, "--departments", str(self.root),
               "--embedding-health-cmd", "sh %s" % self.health,
               "--receipt", str(self.receipt)] + list(args)
        return subprocess.run(cmd, capture_output=True, text=True, env=env)

    def _calls(self):
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines() if line.strip()]

    def test_default_command_runs_exactly_once(self):
        result = self._run("--apply")
        self.assertEqual(result.returncode, 0,
                         "rc=%s\n%s\n%s" % (result.returncode, result.stdout, result.stderr))

        calls = self._calls()
        real = [c for c in calls if c[:3] != ["memory", "index", "--help"]]
        self.assertEqual(len(real), 1, "re-index ran %d times, expected once: %s" % (len(real), calls))
        self.assertEqual(real[0], ["memory", "index", "--force"],
                         "the default command was not run verbatim: %s" % real[0])

        receipt = json.loads(self.receipt.read_text(encoding="utf-8"))
        self.assertFalse(receipt["reindexPending"])
        self.assertTrue(receipt["ok"])
        self.assertEqual(receipt["reindex"]["returnCode"], 0)
        self.assertEqual(receipt["reindex"]["runs"], 1)
        # no per-folder loops and no {path}
        self.assertNotIn("{path}", receipt["reindex"]["command"])

    def test_failing_reindex_is_pending_then_cleared(self):
        first = self._run("--apply", fail=True)
        self.assertEqual(first.returncode, 4,
                         "expected exit 4 for a pending re-index, got %s\n%s\n%s"
                         % (first.returncode, first.stdout, first.stderr))
        receipt = json.loads(self.receipt.read_text(encoding="utf-8"))
        self.assertTrue(receipt["reindexPending"])
        self.assertFalse(receipt["ok"])

        # --check says so too, and returns 4 while nothing is left to move
        check = self._run("--check")
        self.assertEqual(check.returncode, 4, check.stdout + check.stderr)
        self.assertIn("reindex pending", check.stdout)

        # a second --apply with a working fake clears the pending re-index
        self.log.unlink()
        second = self._run("--apply")
        self.assertEqual(second.returncode, 0,
                         "rc=%s\n%s\n%s" % (second.returncode, second.stdout, second.stderr))
        cleared = json.loads(self.receipt.read_text(encoding="utf-8"))
        self.assertFalse(cleared["reindexPending"])
        self.assertTrue(cleared["ok"])
        # the retry re-indexes; it does not move anything again
        self.assertEqual(cleared["moves"], [])

    def test_unknown_flag_is_not_attempted(self):
        """The old default sent --path, which this fake rejects with exit 2."""
        result = self._run("--apply")
        self.assertEqual(result.returncode, 0)
        for call in self._calls():
            self.assertNotIn("--path", call,
                             "the migration sent the retired --path flag: %s" % call)

    def test_embedding_health_failure_has_its_own_code(self):
        broken = self.base / "broken_health.sh"
        broken.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        broken.chmod(0o755)
        env = dict(os.environ, HOME=str(self.home),
                   PATH=str(self.bin) + os.pathsep + os.environ.get("PATH", ""),
                   FAKE_OPENCLAW_LOG=str(self.log))
        result = subprocess.run(
            [sys.executable, SCRIPT, "--departments", str(self.root),
             "--embedding-health-cmd", "sh %s" % broken,
             "--receipt", str(self.receipt), "--apply"],
            capture_output=True, text=True, env=env)
        self.assertEqual(result.returncode, 5,
                         "expected exit 5 for a failed health probe, got %s\n%s"
                         % (result.returncode, result.stderr))
        receipt = json.loads(self.receipt.read_text(encoding="utf-8"))
        self.assertFalse(receipt["reindexPending"], "re-index succeeded, it is not pending")
        self.assertEqual(receipt["embeddingHealth"]["returnCode"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
