#!/usr/bin/env python3
"""F-02: a client folder named like one of the ten is not a container (I-04).

Prove line (FABLE-FIX-PLAN-20261205.md)::

    HOME=$(mktemp -d) python3 test_wfc_ten_named_client_folder.py

Expected: an old-layout tree with a client ``customer-success/01-lead`` folder
-> the digest computed by the start-pin code (``git show
1fdaa68d:23-ai-workforce-blueprint/scripts/workforce_completion.py`` loaded as
a module) equals the digest computed by the new code, versions 1, 2, 3;
``finalize()`` keeps ``buildCompletedAt`` and ``closeoutStatus: done``.
"""
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(HERE))

PIN = "1fdaa68d"
PIN_PATH = "23-ai-workforce-blueprint/scripts/workforce_completion.py"


def _write(path, text="body\n"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _pin_module(base):
    """The start-pin workforce_completion, loaded as a module with its siblings."""
    src = subprocess.run(["git", "-C", str(REPO), "show", "%s:%s" % (PIN, PIN_PATH)],
                         capture_output=True, text=True, check=True).stdout
    target = base / "pin" / "workforce_completion.py"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(src, encoding="utf-8")
    for sibling in ("workforce_state.py", "interview_eligibility.py"):
        (target.parent / sibling).write_text(
            (HERE / sibling).read_text(encoding="utf-8"), encoding="utf-8")
    sys.path.insert(0, str(target.parent))
    try:
        return _load(target, "pin_workforce_completion")
    finally:
        # Never leave the pin copy ahead of the real modules on sys.path.
        sys.path.pop(0)


class TestTenNamedClientFolder(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self.tmp.name)
        self.root = self.base / "departments"
        # An old-layout tree whose client folder collides with a department id.
        _write(self.root / "customer-success" / "01-lead" / "SOP.md", "lead\n")
        _write(self.root / "customer-success" / "01-lead" / "role.json", '{"role":1}\n')
        _write(self.root / "marketing" / "01-role" / "SOP.md", "marketing\n")
        _write(self.root / "video" / "01-role" / "SOP.md", "video\n")
        # The REAL module first, so the pin copy can never shadow it.
        import workforce_completion as wc
        self.new = wc
        self.pin = _pin_module(self.base)

    def tearDown(self):
        self.tmp.cleanup()
        sys.modules.pop("pin_workforce_completion", None)

    def test_digest_matches_start_pin_on_a_client_named_folder(self):
        for version in (1, 2, 3):
            pin_digest = self.pin.artifact_digest(self.root, version)
            new_digest = self.new.artifact_digest(self.root, version)
            self.assertEqual(pin_digest, new_digest,
                             "v%d digest changed: pin=%s new=%s" % (version, pin_digest, new_digest))

    def test_client_folder_is_not_a_container(self):
        client = self.root / "customer-success"
        self.assertFalse(self.new.is_department_container(client),
                         "a client customer-success/01-lead folder was read as a container")
        self.assertFalse((client / ".department-container").exists())
        # the specialty reader must not read 01-lead as a specialty of the dept
        import department_layout
        rows = list(department_layout.iter_specialties(self.root))
        self.assertNotIn(("customer-success", "01-lead"), [(d, s) for d, s, _ in rows])
        self.assertIn(("custom", "customer-success"), [(d, s) for d, s, _ in rows])

    def test_real_container_is_a_container(self):
        container = self.root / "sales-partnerships"
        _write(container / "sales" / "01-role" / "SOP.md", "sales\n")
        self.assertTrue(self.new.is_department_container(container))
        # and the marker alone is enough
        marked = self.root / "finance-legal"
        marked.mkdir(parents=True)
        (marked / ".department-container").write_text("x\n")
        self.assertTrue(self.new.is_department_container(marked))

    def test_migration_refuses_only_the_colliding_department(self):
        sys.path.insert(0, str(HERE))
        spec = importlib.util.spec_from_file_location(
            "migrate_f02", HERE / "migrate-departments-to-ten.py")
        migrate = importlib.util.module_from_spec(spec)
        sys.modules["migrate_f02"] = migrate
        spec.loader.exec_module(migrate)

        refused = []
        preserved = []
        moves = migrate.plan_moves(self.root, preserved, refused)

        self.assertEqual([r["name"] for r in refused], ["customer-success"])
        self.assertEqual(sorted(m["specialty"] for m in moves), ["marketing", "video"])
        # the client folder is untouched, still holding its own file
        self.assertTrue((self.root / "customer-success" / "01-lead" / "SOP.md").is_file())
        self.assertFalse((self.root / "customer-success" / "customer-success").exists())

    def test_finalize_keeps_completion_stamps(self):
        reindex = self.base / "r.sh"
        reindex.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        health = self.base / "h.sh"
        health.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        state = self.base / "build-state.json"
        receipt = self.base / "receipt.json"

        spec = importlib.util.spec_from_file_location(
            "migrate_f02b", HERE / "migrate-departments-to-ten.py")
        migrate = importlib.util.module_from_spec(spec)
        sys.modules["migrate_f02b"] = migrate
        spec.loader.exec_module(migrate)

        # A freshly VERIFIED build (finalize() on the untouched tree), exactly as
        # a client box holds it before the update roll reaches it.
        state.write_text(json.dumps({
            "companyId": "f02", "companySlug": "f02",
            "buildId": "00000000-0000-0000-0000-000000000002",
            "buildChecks": {name: {"status": "pass",
                                   "buildId": "00000000-0000-0000-0000-000000000002"}
                            for name in self.new.REQUIRED_CHECKS},
            "roleLibraryStatus": "done", "sopLibraryStatus": "done",
            "commsAutomationStatus": "done",
            "departments": [{"status": "done"}],
            "interviewComplete": True, "interviewQc": {"status": "pass"},
        }), encoding="utf-8")
        self.assertTrue(self.new.finalize(state, check_results={name: 0 for name in self.new.REQUIRED_CHECKS},
                                          artifact_root=self.root),
                        "the fixture build did not verify: %s"
                        % (json.loads(state.read_text()).get("completionVerification"),))
        verified = json.loads(state.read_text(encoding="utf-8"))
        before_stamps = {"buildCompletedAt": verified.get("buildCompletedAt"),
                         "closeoutStatus": verified.get("closeoutStatus")}
        self.assertIsNotNone(before_stamps["buildCompletedAt"])

        rc = migrate.migrate(self.root, apply=True,
                             reindex_cmd="sh %s" % reindex,
                             health_cmd="sh %s" % health,
                             receipt_path=receipt)
        self.assertEqual(rc, 0, "migration with a client-named folder failed")

        after = json.loads(state.read_text(encoding="utf-8"))
        self.assertEqual(after.get("buildCompletedAt"), before_stamps["buildCompletedAt"],
                         "buildCompletedAt was lost")
        self.assertEqual(after.get("closeoutStatus"), before_stamps["closeoutStatus"],
                         "closeoutStatus was lost")

        # re-finalize: the migrated tree must still verify, stamps unchanged
        self.assertTrue(self.new.finalize(state, check_results={name: 0 for name in self.new.REQUIRED_CHECKS},
                                          artifact_root=self.root),
                        "the migrated tree no longer verifies")
        refinal = json.loads(state.read_text(encoding="utf-8"))
        self.assertEqual(refinal.get("buildCompletedAt"), before_stamps["buildCompletedAt"])

        done = json.loads(receipt.read_text(encoding="utf-8"))
        self.assertEqual([r["name"] for r in done["refusedDepartments"]], ["customer-success"])
        self.assertTrue((self.root / "customer-success" / "01-lead" / "SOP.md").is_file())


if __name__ == "__main__":
    unittest.main(verbosity=2)
