#!/usr/bin/env python3
"""CORE-07: head files never flip a finished client.

Prove line (section 7D.3)::

    HOME=$(mktemp -d) python3 test_wfc_head_files_never_flip.py

The seven agent files (AGENTS, TOOLS, USER, MEMORY, HEARTBEAT, SOUL, IDENTITY)
sitting DIRECTLY in a department folder are the department head's own workspace,
never build artifacts. Writing them must leave the completion hash untouched for
recorded digest versions 1, 2 and 3, and a specialty folder's own SOUL.md must
still change the hash (mutation proof). A tree that has no head files hashes
exactly as the released (start-pin) code does, so no existing box changes.

Standard library only; writes only under TMPDIR.
"""
import importlib.util
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(HERE))

import department_groups  # noqa: E402
import workforce_completion as wc  # noqa: E402

PIN = "f9a0a8147"
PIN_PATH = "23-ai-workforce-blueprint/scripts/workforce_completion.py"
VERSIONS = (1, 2, 3)
HEAD_FILES = ("AGENTS.md", "TOOLS.md", "USER.md", "MEMORY.md", "HEARTBEAT.md",
              "SOUL.md", "IDENTITY.md")

# One real specialty per PHYSICAL department folder, read from the committed
# naming map so the fixture can never drift from the layout it proves. The map
# has eleven departments but only ten folders: CORE-02's `general` owns
# general-task's WORK while its FOLDER stays under operations-delivery
# (department_groups.PHYSICAL_HOME), so a box has no departments/general/. A
# fixture that invented one would build a tree no box ever has, and
# is_department_container rightly refuses it.
GROUPS = json.loads(department_groups.OUTPUT.read_text(encoding="utf-8"))["departments"]
SPECIALTY_OF = {}
for _dept, _card in sorted(GROUPS.items()):
    for _specialty in _card.get("specialties") or []:
        SPECIALTY_OF.setdefault(department_groups.department_of(_specialty), _specialty)


def _write(path, text="body\n"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _pin_module(base):
    """The released (start-pin) workforce_completion, loaded as a module.

    The pin copy is placed at ``<base>/pin/`` and its naming map at ``<base>/``,
    which is exactly where the module looks (``__file__`` parent's parent), so
    both modules read the same department ids.
    """
    src = subprocess.run(["git", "-C", str(REPO), "show", "%s:%s" % (PIN, PIN_PATH)],
                         capture_output=True, text=True, check=True).stdout
    target = base / "pin" / "workforce_completion.py"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(src, encoding="utf-8")
    (base / "department-groups.json").write_bytes(department_groups.OUTPUT.read_bytes())
    for sibling in ("workforce_state.py", "interview_eligibility.py"):
        (target.parent / sibling).write_text(
            (HERE / sibling).read_text(encoding="utf-8"), encoding="utf-8")
    sys.path.insert(0, str(target.parent))
    try:
        return _load(target, "pin_workforce_completion")
    finally:
        sys.path.pop(0)


def _digests(root):
    return {v: wc.artifact_digest(root, v) for v in VERSIONS}


def _state(root, version):
    """A build whose recorded evidence was written with ``version``."""
    state = {
        "companyId": "fixture-company",
        "companySlug": "fixture-company",
        "buildId": "fixture-build",
        "interviewComplete": True,
        "interviewCompletedAt": "2026-12-06T00:00:00Z",
        "interviewQc": {"status": "pass"},
        "roleLibraryStatus": "done",
        "sopLibraryStatus": "done",
        "commsAutomationStatus": "not-applicable",
        "departments": [{"slug": dept, "status": "done"} for dept in SPECIALTY_OF],
        "buildChecks": {name: {"status": "pass", "buildId": "fixture-build"}
                        for name in wc.REQUIRED_CHECKS},
    }
    state["buildArtifactVerification"] = {
        "root": str(root),
        "digest": wc.artifact_digest(root, version),
        "digestVersion": version,
        "inputDigest": None,
        "inputDigestVersion": 1,
    }
    state["buildArtifactVerification"]["inputDigest"] = wc.input_digest(state, 1)
    return state


class TestHeadFilesNeverFlip(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self.tmp.name)
        self.root = self.base / "departments"
        # Ten real department containers, each holding one specialty folder.
        for dept, specialty in SPECIALTY_OF.items():
            _write(self.root / dept / specialty / "01-role" / "SOP.md", "sop %s\n" % specialty)
            _write(self.root / dept / specialty / "01-role" / "how-to.md", "how %s\n" % specialty)
            _write(self.root / dept / specialty / "SOUL.md", "soul %s\n" % specialty)
            _write(self.root / dept / specialty / "IDENTITY.md", "identity %s\n" % specialty)

    def tearDown(self):
        self.tmp.cleanup()
        sys.modules.pop("pin_workforce_completion", None)

    def _write_head_files(self):
        for dept in SPECIALTY_OF:
            for filename in HEAD_FILES:
                _write(self.root / dept / filename, "%s for %s\n" % (filename, dept))

    # 1. the proof: identical hash before and after, every version -------------
    def test_head_files_do_not_change_the_digest_at_any_version(self):
        before = _digests(self.root)
        self.assertTrue(all(before.values()), "fixture digest is empty")
        self._write_head_files()
        after = _digests(self.root)
        self.assertEqual(before, after,
                         "a head file in a department folder changed the hash: %s -> %s"
                         % (before, after))

    # 2. rewrite of an existing head file is state, not an artifact -----------
    def test_rewriting_a_head_file_does_not_change_the_digest(self):
        self._write_head_files()
        before = _digests(self.root)
        for dept in SPECIALTY_OF:
            _write(self.root / dept / "SOUL.md", "rewritten by the head: %s\n" % dept)
            _write(self.root / dept / "MEMORY.md", "day 2\n")
        self.assertEqual(before, _digests(self.root),
                         "the head rewriting its own workspace un-finished the client")

    # 3. mutation proof: a specialty folder's SOUL.md still counts -------------
    def test_changing_a_specialty_soul_still_changes_the_digest(self):
        self._write_head_files()
        before = _digests(self.root)
        dept, specialty = sorted(SPECIALTY_OF.items())[0]
        _write(self.root / dept / specialty / "SOUL.md", "a different soul\n")
        after = _digests(self.root)
        for version in VERSIONS:
            self.assertNotEqual(before[version], after[version],
                                "v%d stopped hashing a specialty SOUL.md" % version)

    def test_changing_a_specialty_identity_still_changes_the_digest(self):
        self._write_head_files()
        before = _digests(self.root)
        dept, specialty = sorted(SPECIALTY_OF.items())[-1]
        _write(self.root / dept / specialty / "IDENTITY.md", "a different identity\n")
        after = _digests(self.root)
        for version in VERSIONS:
            self.assertNotEqual(before[version], after[version],
                                "v%d stopped hashing a specialty IDENTITY.md" % version)

    # 4. a finished client stays finished --------------------------------------
    def test_evaluate_stays_verified_after_head_files_are_written(self):
        for version in VERSIONS:
            state = _state(self.root, version)
            self.assertEqual(wc.evaluate(state), [],
                             "fixture must start verified at v%d" % version)
            self._write_head_files()
            moved = dict(state)
            moved["buildArtifactVerification"] = _state(self.root, version)["buildArtifactVerification"]
            self.assertEqual(wc.evaluate(moved), [],
                             "v%d un-verified a finished client when head files appeared" % version)

    def test_finalize_keeps_the_stamp_after_head_files_are_written(self):
        state_path = self.base / "build-state.json"
        state_path.write_text(json.dumps(_state(self.root, wc.DIGEST_VERSION)), encoding="utf-8")
        self.assertTrue(wc.finalize(state_path, {name: 0 for name in wc.REQUIRED_CHECKS},
                                    artifact_root=self.root))
        verified = json.loads(state_path.read_text(encoding="utf-8"))
        stamp = verified.get("buildCompletedAt")
        self.assertIsNotNone(stamp)

        self._write_head_files()
        self.assertTrue(wc.finalize(state_path),
                        "re-check after the head files appeared failed: %s"
                        % (json.loads(state_path.read_text(encoding="utf-8"))
                           .get("completionVerification"),))
        again = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertEqual(again.get("buildCompletedAt"), stamp)
        self.assertEqual((again.get("completionVerification") or {}).get("status"), "verified")

    # 5. nothing else changes: a tree without head files hashes as before -----
    def test_a_tree_without_head_files_hashes_exactly_as_the_released_code(self):
        pin = _pin_module(self.base)
        for version in VERSIONS:
            self.assertEqual(pin.artifact_digest(self.root, version),
                             wc.artifact_digest(self.root, version),
                             "v%d changed the hash of a tree with no head files" % version)

    # 5b. an OLD FLAT-LAYOUT box keeps every file in its hash ------------------
    def test_an_old_flat_layout_box_hashes_exactly_as_the_released_code(self):
        flat = self.base / "flat" / "departments"
        for dept, specialty in SPECIALTY_OF.items():
            _write(flat / specialty / "01-role" / "SOP.md", "sop %s\n" % specialty)
            _write(flat / specialty / "SOUL.md", "soul %s\n" % specialty)
            _write(flat / specialty / "IDENTITY.md", "identity %s\n" % specialty)
            _write(flat / specialty / "AGENTS.md", "agents %s\n" % specialty)
        pin = _pin_module(self.base)
        for version in VERSIONS:
            self.assertEqual(pin.artifact_digest(flat, version), wc.artifact_digest(flat, version),
                             "v%d changed the hash of an old flat-layout box" % version)

    # 6. F-02 boundary: a client folder named like a department is NOT one -----
    def test_a_client_folder_named_like_a_department_keeps_its_head_files(self):
        client = self.root / "customer-success"
        # turn the container into a client's own folder (F-02 fixture shape)
        shutil.rmtree(client)
        _write(client / "01-lead" / "SOP.md", "lead\n")
        before = _digests(self.root)
        self.assertFalse(wc.is_department_container(client))
        _write(client / "SOUL.md", "the client's own folder, not a department\n")
        after = _digests(self.root)
        for version in VERSIONS:
            self.assertNotEqual(before[version], after[version],
                                "v%d dropped a head-named file from a client folder" % version)


if __name__ == "__main__":
    unittest.main(verbosity=2)
