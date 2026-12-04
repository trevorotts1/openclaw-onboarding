#!/usr/bin/env python3
"""WF-05: the completion digest is invariant under the ten-department regroup."""
import importlib.util
import pathlib
import shlex
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import workforce_completion as wc  # noqa: E402


def _load_migrate():
    spec = importlib.util.spec_from_file_location(
        "migrate_departments_to_ten", HERE / "migrate-departments-to-ten.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["migrate_departments_to_ten"] = module
    spec.loader.exec_module(module)
    return module


migrate = _load_migrate()

BUILD_ID = "b-wf05"


def _write(path, text="body\n"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _state(root, version):
    evidence = {
        "root": str(root),
        "digest": wc.artifact_digest(root, version),
        "digestVersion": version,
        "inputDigest": None,  # filled below
        "inputDigestVersion": 1,
    }
    state = {
        "companyId": "c-wf05",
        "companySlug": "acme",
        "buildId": BUILD_ID,
        "interviewComplete": True,
        "interviewQc": {"status": "pass"},
        "roleLibraryStatus": "done",
        "sopLibraryStatus": "done",
        "commsAutomationStatus": "done",
        "departments": [{"status": "done"}],
        "buildChecks": {name: {"status": "pass", "buildId": BUILD_ID}
                        for name in wc.REQUIRED_CHECKS},
        "buildArtifactVerification": evidence,
    }
    evidence["inputDigest"] = wc.input_digest(state, 1)
    return state


class TestDigestInvariantUnderRegroup(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = pathlib.Path(self.tmp.name)
        self.root = base / "departments"
        # old layout, with a v2 runtime dir and a v3 runtime file to prove every
        # version is normalised, not just the current one.
        _write(self.root / "marketing" / "roles" / "cmo.md", "cmo\n")
        _write(self.root / "marketing" / "memory" / "note.md", "runtime\n")
        _write(self.root / "marketing" / "MEMORY.md", "runtime name\n")
        _write(self.root / "video" / "sops" / "editor.json", '{"a":1}\n')
        _write(self.root / "billing" / "roles" / "controller.md", "cf\n")
        self.reindex = base / "fake_reindex.sh"
        self.reindex.write_text('#!/bin/sh\nprintf "%s\\n" "$1" >> "$2"\n',
                                encoding="utf-8")
        self.health = base / "fake_health.sh"
        self.health.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        self.reindex_cmd = "sh %s {path} %s" % (shlex.quote(str(self.reindex)),
                                                shlex.quote(str(base / "reindexed.log")))
        self.health_cmd = "sh %s" % shlex.quote(str(self.health))
        self.receipt = base / "receipt.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_digest_equal_for_all_versions_and_evaluate_stays_verified(self):
        before = {v: wc.artifact_digest(self.root, v) for v in (1, 2, 3)}
        states = {v: _state(self.root, v) for v in (1, 2, 3)}
        for v in (1, 2, 3):
            self.assertEqual(wc.evaluate(states[v]), [], "fixture must start verified v%d" % v)

        rc = migrate.migrate(self.root, apply=True, reindex_cmd=self.reindex_cmd,
                             health_cmd=self.health_cmd, receipt_path=self.receipt)
        self.assertEqual(rc, 0)

        after = {v: wc.artifact_digest(self.root, v) for v in (1, 2, 3)}
        self.assertEqual(after, before, "digest must not change when departments regroup")
        for v in (1, 2, 3):
            self.assertEqual(wc.evaluate(states[v]), [], "evaluate must stay verified v%d" % v)

        # every old path still opens and returns the same bytes
        self.assertEqual((self.root / "marketing" / "roles" / "cmo.md").read_text(),
                         "cmo\n")
        self.assertEqual((self.root / "video" / "sops" / "editor.json").read_text(),
                         '{"a":1}\n')
        self.assertTrue((self.root / "marketing").is_symlink())

    def test_second_run_changes_nothing(self):
        self.assertEqual(migrate.migrate(self.root, apply=True, reindex_cmd=self.reindex_cmd,
                                         health_cmd=self.health_cmd,
                                         receipt_path=self.receipt), 0)
        snapshot = sorted(str(p.relative_to(self.root)) for p in self.root.rglob("*"))
        rc = migrate.migrate(self.root, apply=False, reindex_cmd=self.reindex_cmd,
                             health_cmd=self.health_cmd, receipt_path=self.receipt)
        self.assertEqual(rc, 0, "check mode must be clean after a successful apply")
        self.assertEqual(sorted(str(p.relative_to(self.root)) for p in self.root.rglob("*")),
                         snapshot)

    def test_check_mode_reports_pending_without_touching_the_tree(self):
        snapshot = sorted(str(p.relative_to(self.root)) for p in self.root.rglob("*"))
        rc = migrate.migrate(self.root, apply=False, reindex_cmd=self.reindex_cmd,
                             health_cmd=self.health_cmd, receipt_path=self.receipt)
        self.assertEqual(rc, 1, "pending moves must fail check mode")
        self.assertEqual(sorted(str(p.relative_to(self.root)) for p in self.root.rglob("*")),
                         snapshot)


if __name__ == "__main__":
    unittest.main()
