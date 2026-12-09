#!/usr/bin/env python3
"""DEC8 FIX-L1 / WS17-a(3): a converted box stamps buildCompletedAt.

On main ``evaluate`` requires every record department done (37 of 64, parked
since August 19), so the HOP-4 writer in resume-workforce-build.sh never
stamps buildCompletedAt and run-closeout.sh exits "nothing to do" forever.
These cases count the tree the way department_layout lists it:

  1. parked record (37 of 64 done, rest pending) over a converted tree whose
     departments all map to done entries -> counts complete, finalize stamps;
  2. same tree with one mapped department not done in the record -> counts
     incomplete, no stamp (never early);
  3. a custom department folder done in the record counts; not done does not;
  4. no artifact root (legacy box) -> counts None, all-done rule unchanged.

Run: python3 -I test_fix_l1_converted_counts.py (from this directory).
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from workforce_state import atomic_write, read  # noqa: E402
from workforce_completion import (  # noqa: E402
    REQUIRED_CHECKS, converted_department_counts, evaluate, finalize)

# The fixture tree uses only real department ids and specialties from
# department-groups.json (finance-legal/billing-finance, creative-media/
# graphics, operations-delivery/operations) plus one custom folder.
TREE = {
    "finance-legal/billing-finance": "role file\n",
    "creative-media/graphics": "role file\n",
    "operations-delivery/scheduling-dispatch": "role file\n",
    "my-custom-dept": "role file\n",
}


def parked_record(tree_root):
    done = [
        {"id": "billing-finance", "status": "done"},
        {"id": "graphics", "status": "done"},
        {"id": "scheduling-dispatch", "status": "done"},
        {"id": "my-custom-dept", "status": "done"},
    ]
    parked = [{"id": "old-specialty-%02d" % i, "status": "pending"}
              for i in range(60)]
    return {
        "companyId": "fixture", "companySlug": "fixture",
        "interviewComplete": True, "interviewQc": {"status": "pass"},
        "interviewCompletedAt": "2026-08-19T00:00:00+00:00",
        "roleLibraryStatus": "done", "sopLibraryStatus": "done",
        "commsAutomationStatus": "not-applicable",
        "departments": done + parked,
        "buildArtifactVerification": {"root": str(tree_root)},
    }


class ConvertedCounts(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.tree = self.root / "departments"
        for rel, body in TREE.items():
            path = self.tree / rel
            path.mkdir(parents=True, exist_ok=True)
            (path / "how-to.md").write_text(body)
        (self.tree / "finance-legal" / ".department-container").write_text("x\n")
        self.state_path = self.root / "state.json"

    def tearDown(self):
        self.temp.cleanup()

    def test_parked_record_over_converted_tree_counts_complete_and_stamps(self):
        state = parked_record(self.tree)
        self.assertEqual(converted_department_counts(state), (4, 4))
        self.assertNotIn("departments", evaluate(state))
        atomic_write(self.state_path, state)
        self.assertTrue(finalize(self.state_path,
                                 {k: 0 for k in REQUIRED_CHECKS}, self.tree))
        self.assertTrue(read(self.state_path).get("buildCompletedAt"))

    def test_missing_mapped_department_never_stamps_early(self):
        state = parked_record(self.tree)
        state["departments"] = [
            dict(d, status="pending") if d["id"] == "graphics" else d
            for d in state["departments"]]
        counts = converted_department_counts(state)
        self.assertIsNotNone(counts)
        self.assertLess(counts[0], counts[1])
        self.assertIn("departments", evaluate(state))

    def test_custom_department_must_be_done_in_record(self):
        state = parked_record(self.tree)
        state["departments"] = [
            dict(d, status="failed") if d["id"] == "my-custom-dept" else d
            for d in state["departments"]]
        counts = converted_department_counts(state)
        self.assertIsNotNone(counts)
        self.assertEqual(counts, (3, 4))

    def test_no_artifact_root_keeps_legacy_rule(self):
        state = parked_record(self.tree)
        state["buildArtifactVerification"] = {}
        self.assertIsNone(converted_department_counts(state))
        self.assertIn("departments", evaluate(state))


if __name__ == "__main__":
    unittest.main(verbosity=2)
