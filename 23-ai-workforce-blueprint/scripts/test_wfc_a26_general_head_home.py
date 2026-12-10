#!/usr/bin/env python3
"""ROW-A26 / CORE-07 gap: General's head files never flip a finished client.

Prove line::

    HOME=$(mktemp -d) python3 test_wfc_a26_general_head_home.py

CORE-07 skips the seven head files at the top of a department CONTAINER. General
is the one department with no container: its head's workspace is
``general-task`` under its PHYSICAL_HOME department
(``department_groups.PHYSICAL_HOME`` -> ``operations-delivery``), two levels
down. A head writing its own files there changed the completion digest at
v1-v3, so a finished client flipped to "partial" (proved against the released
``main`` copy of this module, below).

v4 skips exactly those files, and only when the folder above them is a REAL
department container. Every v1-v3 rule is byte-for-byte unchanged, so evidence
recorded at an older version is re-checked exactly as before, and a tree with no
head files hashes identically to the released code at every version. v4 also
skips SOUL.md/IDENTITY.md in the OLD flat general-task folder, so the v4 digest
is identical before and after the ten-department regroup (WF-05 invariant).

Standard library only; writes only under TMPDIR.
"""
import importlib.util
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(HERE))

import department_groups  # noqa: E402
import workforce_completion as wc  # noqa: E402

VERSIONS = (1, 2, 3, 4)
HEAD_FILES = ("AGENTS.md", "TOOLS.md", "USER.md", "MEMORY.md", "HEARTBEAT.md",
              "SOUL.md", "IDENTITY.md")
GENERAL_HOME = ("operations-delivery", "general-task")

# One real specialty per physical department home, read from the committed map.
GROUPS = json.loads(department_groups.OUTPUT.read_text(encoding="utf-8"))["departments"]
SPECIALTY_OF = {}
for _dept, _card in sorted(GROUPS.items()):
    for _specialty in _card.get("specialties", []):
        if department_groups.department_of(_specialty) == _dept:
            SPECIALTY_OF[_dept] = _specialty
            break

def _write(path, text="body\n"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")

def _digests(root, module=wc):
    return {v: module.artifact_digest(root, v) for v in VERSIONS}

def _released_module(base):
    """workforce_completion.py exactly as it is on origin/main today."""
    src = subprocess.run(["git", "-C", str(REPO), "show", "origin/main:"
                          "23-ai-workforce-blueprint/scripts/workforce_completion.py"],
                         capture_output=True, text=True, check=True).stdout
    target = base / "released" / "workforce_completion.py"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(src, encoding="utf-8")
    (base / "department-groups.json").write_bytes(department_groups.OUTPUT.read_bytes())
    for sibling in ("workforce_state.py", "interview_eligibility.py"):
        (target.parent / sibling).write_text((HERE / sibling).read_text(encoding="utf-8"),
                                             encoding="utf-8")
    (target.parent / "department_layout.py").write_text(
        (HERE / "department_layout.py").read_text(encoding="utf-8"), encoding="utf-8")
    (target.parent / "department_groups.py").write_text(
        (HERE / "department_groups.py").read_text(encoding="utf-8"), encoding="utf-8")
    spec = importlib.util.spec_from_file_location("released_workforce_completion", target)
    module = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(target.parent))
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path.pop(0)
    return module

class TestGeneralHeadHomeNeverFlips(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self.tmp.name)
        self.root = self.base / "departments"
        for dept, specialty in SPECIALTY_OF.items():
            _write(self.root / dept / specialty / "01-role" / "SOP.md", "sop %s\n" % specialty)
            _write(self.root / dept / specialty / "SOUL.md", "soul %s\n" % specialty)
            _write(self.root / dept / specialty / "IDENTITY.md", "identity %s\n" % specialty)

    def tearDown(self):
        self.tmp.cleanup()
        sys.modules.pop("released_workforce_completion", None)

    def _general_workspace(self):
        return self.root / GENERAL_HOME[0] / GENERAL_HOME[1]

    def _write_general_head_files(self):
        for filename in HEAD_FILES:
            _write(self._general_workspace() / filename, "%s for General\n" % filename)

    # 0. the map really homes General outside a department folder --------------
    def test_general_is_the_one_head_home_outside_a_container(self):
        self.assertIn(GENERAL_HOME, wc.head_homes())
        self.assertNotIn("general", [dept for dept, _ in wc.head_homes()])

    # 1. the released code DID flip (the gap this unit closes) -----------------
    def test_the_released_main_code_flips_a_finished_client(self):
        released = _released_module(self.base)
        self.assertNotIn("general_head_homes", dir(released))
        before = _digests(self.root, released)
        self._write_general_head_files()
        after = _digests(self.root, released)
        for version in (1, 2, 3):
            self.assertNotEqual(before[version], after[version],
                                "the released code no longer flips at v%d; this unit's fixture no "
                                "longer proves the gap" % version)

    # 2. the fix: v4 is identical before and after; v1-v3 keep their released
    #    behaviour byte for byte (old evidence re-checks exactly as before).
    def test_general_head_files_do_not_change_the_v4_digest(self):
        before = _digests(self.root)
        self.assertTrue(all(before.values()), "fixture digest is empty")
        self._write_general_head_files()
        self.assertEqual(before[4], _digests(self.root)[4],
                         "a General head file flipped the v4 completion digest")

    def test_v1_to_v3_default_is_now_v4(self):
        self.assertEqual(wc.DIGEST_VERSION, 4,
                         "finalize must stamp the version whose rule closes the gap")

    # 3. and a finished client stays verified --------------------------------
    def test_evaluate_stays_verified_after_general_head_files_are_written(self):
        state = self._state(4)
        self.assertEqual(wc.evaluate(state), [], "fixture must start verified at v4")
        self._write_general_head_files()
        moved = dict(state)
        moved["buildArtifactVerification"] = self._state(4)["buildArtifactVerification"]
        self.assertEqual(wc.evaluate(moved), [],
                         "v4 un-verified a finished client when General wrote its own files")

    def _state(self, version, root=None):
        root = root or self.root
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

    def test_finalize_keeps_the_stamp_after_general_head_files_are_written(self):
        state_path = self.base / "build-state.json"
        state_path.write_text(json.dumps(self._state(wc.DIGEST_VERSION)), encoding="utf-8")
        self.assertTrue(wc.finalize(state_path, {name: 0 for name in wc.REQUIRED_CHECKS},
                                    artifact_root=self.root))
        stamp = json.loads(state_path.read_text(encoding="utf-8")).get("buildCompletedAt")
        self.assertIsNotNone(stamp)
        self._write_general_head_files()
        self.assertTrue(wc.finalize(state_path),
                        "re-check after General's head files appeared failed: %s"
                        % json.loads(state_path.read_text(encoding="utf-8"))
                        .get("completionVerification"))
        again = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertEqual(again.get("buildCompletedAt"), stamp)
        self.assertEqual((again.get("completionVerification") or {}).get("status"), "verified")

    # 4. nothing else is skipped: mutation proofs ----------------------------
    def test_a_non_head_file_in_the_head_home_still_counts(self):
        before = wc.artifact_digest(self.root, 4)
        _write(self._general_workspace() / "notes.md", "a real note, not a head file\n")
        self.assertNotEqual(before, wc.artifact_digest(self.root, 4),
                            "v4 dropped a non-head file from General's workspace")

    def test_a_specialty_soul_still_counts(self):
        before = wc.artifact_digest(self.root, 4)
        _write(self._general_workspace() / "SOUL.md", "placeholder\n")
        before = wc.artifact_digest(self.root, 4)
        dept, specialty = sorted(SPECIALTY_OF.items())[0]
        _write(self.root / dept / specialty / "SOUL.md", "a different soul\n")
        self.assertNotEqual(before, wc.artifact_digest(self.root, 4),
                            "v4 stopped hashing a specialty SOUL.md")

    # 5. an old flat box: v1-v3 untouched; v4 skips the head home's SOUL/IDENTITY
    #    too, so v4 is invariant across the ten-department regroup (WF-05). The
    #    old flat-layout SOUL/IDENTITY counted at v1-v3 in the released code;
    #    v4 defines them away in BOTH layouts, never mid-migration.
    def test_a_flat_layout_general_task_keeps_every_file(self):
        flat = self.base / "flat" / "departments"
        _write(flat / "general-task" / "01-role" / "SOP.md", "sop\n")
        _write(flat / "general-task" / "SOUL.md", "general task soul\n")
        _write(flat / "general-task" / "IDENTITY.md", "general task identity\n")
        released = _released_module(self.base)
        for version in (1, 2, 3):
            self.assertEqual(wc.artifact_digest(flat, version),
                             released.artifact_digest(flat, version),
                             "v%d changed the hash of an old flat-layout box" % version)
        # v4: flat general-task SOUL/IDENTITY skipped, matching the regrouped
        # operations-delivery/general-task skip -- migrate's dry copy passes.
        before = wc.artifact_digest(flat, 4)
        _write(flat / "general-task" / "SOUL.md", "different soul\n")
        self.assertEqual(before, wc.artifact_digest(flat, 4),
                         "v4 flat-layout general-task SOUL.md still counts; regroup would flip it")
        _write(flat / "general-task" / "notes.md", "a real note\n")
        self.assertNotEqual(before, wc.artifact_digest(flat, 4),
                            "v4 dropped a non-head file from flat general-task")

    def test_only_the_exact_head_home_is_skipped(self):
        # Every other folder two levels under a department id keeps its head-named
        # files, so a client's own folder never silently drops out of the digest.
        for folder in ("marketing/custom-team", "marketing/general-task-backup"):
            path = self.root / "marketing-growth" / folder
            _write(path / "SOP.md", "x\n")
        before = wc.artifact_digest(self.root, 4)
        _write(self.root / "marketing-growth" / "marketing" / "custom-team" / "SOUL.md", "a\n")
        self.assertNotEqual(before, wc.artifact_digest(self.root, 4),
                            "v4 dropped a head-named file from a client's own folder")
        before = wc.artifact_digest(self.root, 4)
        _write(self.root / "marketing-growth" / "marketing" / "general-task-backup" / "IDENTITY.md", "b\n")
        self.assertNotEqual(before, wc.artifact_digest(self.root, 4),
                            "v4 dropped a head-named file from a near-name folder")

    # 6. every older version re-checks exactly as the released code ----------
    def test_no_head_files_hashes_exactly_as_the_released_code(self):
        released = _released_module(self.base)
        for version in VERSIONS:
            self.assertEqual(wc.artifact_digest(self.root, version),
                             released.artifact_digest(self.root, version),
                             "v%d changed the hash of a tree with no head files" % version)

    def test_v1_to_v3_are_unchanged_even_with_general_head_files(self):
        released = _released_module(self.base)
        self._write_general_head_files()
        for version in (1, 2, 3):
            self.assertEqual(wc.artifact_digest(self.root, version),
                             released.artifact_digest(self.root, version),
                             "v%d changed behaviour; old evidence would re-check differently" % version)

if __name__ == "__main__":
    unittest.main(verbosity=2)
