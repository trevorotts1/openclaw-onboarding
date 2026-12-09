#!/usr/bin/env python3
"""dec8-completion.test.py — the O5 "is it really done?" gate discriminates.

Order O5 says: "Complete only when everything is merged and pinned."

A gate for that is worthless unless it can say NO. Each case below feeds the
gate one concrete shape and asserts the answer it must give:

  c1  every leftover merged, pin contains every unit             -> COMPLETE (0)
  c2  one leftover still OPEN                                    -> NOT COMPLETE (1)
  c3  a leftover cannot be read (gh failed)                      -> NOT COMPLETE (1), UNREAD
  c4  a leftover is UNREAD but every other answer says done      -> NOT COMPLETE (1)
  c5  the pin tag does not exist in the CC repo                  -> NOT COMPLETE (1)
  c6  the pin pair disagrees (cc-compat vs release-cohort)       -> NOT COMPLETE (1)
  c6b/c6c cohort file missing, or cc_version key missing           -> NOT COMPLETE (1), UNREAD
  c7  one Command Center unit's merge commit is NOT in the tag   -> NOT COMPLETE (1)
  c8  one Command Center unit has no merge commit (UNREAD)       -> NOT COMPLETE (1)
  c9  no --cc-repo given: the tag cannot be read                 -> NOT COMPLETE (1), UNREAD
  c10 all eight leftover PRs are in LEFTOVERS and named          -> complete set

Every case is pure: gh and git are stand-ins, so no network and no repo state.
Runs on main too: it only imports the script, so the failure on main is "file
not found", which is exactly the red this branch turns green.
"""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def load():
    spec = importlib.util.spec_from_file_location("dec8_completion", ROOT / "scripts" / "dec8-completion.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


dc = load()


def fake_git(calls: dict):
    """Return a git() stand-in answering from a {pattern_tuple: (rc, out)} table.

    A pattern matches when every fragment is a SUBSTRING of the joined command,
    so ("--merges", "#964") cannot be satisfied by a #961 query.
    """
    def git(args):
        key = " ".join(args[3:]) if len(args) > 2 and args[0] == "git" else " ".join(args)
        for pat, answer in calls.items():
            if all(p in key for p in pat):
                return answer
        return (128, "unmatched fake call: " + key)
    return git


class MergedCheck(unittest.TestCase):
    def rows(self, states):
        return [{"repo": "r", "number": n, "state": s} for n, s in enumerate(states, 1)]

    def test_c1_all_merged_is_ok(self):
        v = dc.merged_verdict(self.rows(["MERGED"] * 8))
        self.assertTrue(v["ok"])
        self.assertEqual(v["merged"], 8)

    def test_c2_one_open_blocks(self):
        v = dc.merged_verdict(self.rows(["MERGED"] * 7 + ["OPEN"]))
        self.assertFalse(v["ok"])
        self.assertEqual([b["number"] for b in v["blockers"]], [8])

    def test_c3_unread_blocks_and_is_named(self):
        v = dc.merged_verdict([{"repo": "r", "number": 1, "state": "UNREAD", "detail": "gh exit 1"}])
        self.assertFalse(v["ok"])
        self.assertEqual(v["unread"], 1)
        self.assertEqual(v["blockers"][0]["state"], "UNREAD")

    def test_c4_closed_is_still_not_merged(self):
        v = dc.merged_verdict(self.rows(["MERGED"] * 7 + ["CLOSED"]))
        self.assertFalse(v["ok"])

    def test_c10_the_eight_leftovers_are_the_orders_own(self):
        pairs = sorted(dc.LEFTOVERS)
        self.assertEqual(pairs, sorted([
            ("trevorotts1/openclaw-onboarding", 4129),
            ("trevorotts1/openclaw-onboarding", 4105),
            ("trevorotts1/openclaw-onboarding", 4151),
            ("trevorotts1/blackceo-command-center", 905),
            ("trevorotts1/blackceo-command-center", 902),
            ("trevorotts1/blackceo-command-center", 929),
            ("trevorotts1/999-setup", 526),
            ("trevorotts1/999-setup", 534),
        ]))


class PinCheck(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.write_compat("v8.0.18")
        self.write_cohort("v8.0.18")
        self.cc = self.root / "cc"
        self.cc.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def write_compat(self, tag):
        (self.root / "cc-compat.json").write_text(
            json.dumps({"commandCenter": {"pinnedTag": tag, "minVersion": "v7.4.0"}}), encoding="utf-8")

    def write_cohort(self, tag):
        (self.root / "release-cohort.json").write_text(json.dumps({"cc_version": tag}), encoding="utf-8")

    def merges(self, table):
        """gh stand-in: {pr: (state, oid)}."""
        return lambda repo, number: table.get(number, ("UNREAD", ""))

    def test_c1_pin_contains_every_unit(self):
        git = fake_git({
            ("rev-parse", "v8.0.18^{commit}"): (0, "aaaa111\n"),
            ("--is-ancestor", "bbbb222", "aaaa111"): (0, ""),
            ("--is-ancestor", "cccc333", "aaaa111"): (0, ""),
        })
        r = dc.pin_report(self.root, self.cc, [961, 964], git=git,
                          merge_of=self.merges({961: ("MERGED", "bbbb222"), 964: ("MERGED", "cccc333")}))
        self.assertTrue(r["ok"], r)
        self.assertEqual({u["state"] for u in r["unit"]}, {"IN"})

    def test_c5_tag_missing_blocks(self):
        git = fake_git({("rev-parse", "v8.0.18^{commit}"): (1, "")})
        r = dc.pin_report(self.root, self.cc, [961], git=git,
                          merge_of=self.merges({961: ("MERGED", "bbbb222")}))
        self.assertFalse(r["ok"])
        self.assertEqual(r["unread"], 1)

    def test_c6_pair_disagrees_blocks(self):
        self.write_cohort("v8.0.17")
        git = fake_git({
            ("rev-parse", "v8.0.18^{commit}"): (0, "aaaa111\n"),
            ("--is-ancestor", "bbbb222", "aaaa111"): (0, ""),
        })
        r = dc.pin_report(self.root, self.cc, [961], git=git,
                          merge_of=self.merges({961: ("MERGED", "bbbb222")}))
        self.assertFalse(r["ok"])
        self.assertTrue(any("disagrees" in b["what"] for b in r["blockers"]))

    def test_c7_unit_not_in_tag_blocks(self):
        git = fake_git({
            ("rev-parse", "v8.0.18^{commit}"): (0, "aaaa111\n"),
            ("--is-ancestor", "bbbb222", "aaaa111"): (0, ""),
            ("--is-ancestor", "cccc333", "aaaa111"): (1, ""),
        })
        r = dc.pin_report(self.root, self.cc, [961, 964], git=git,
                          merge_of=self.merges({961: ("MERGED", "bbbb222"), 964: ("MERGED", "cccc333")}))
        self.assertFalse(r["ok"])
        self.assertEqual([b["what"] for b in r["blockers"]], ["Command Center #964"])

    def test_c8_unit_not_merged_is_a_named_blocker(self):
        git = fake_git({
            ("rev-parse", "v8.0.18^{commit}"): (0, "aaaa111\n"),
            ("--is-ancestor", "bbbb222", "aaaa111"): (0, ""),
        })
        r = dc.pin_report(self.root, self.cc, [961, 999], git=git,
                          merge_of=self.merges({961: ("MERGED", "bbbb222"), 999: ("OPEN", "")}))
        self.assertFalse(r["ok"])
        self.assertEqual([b["what"] for b in r["blockers"]], ["Command Center #999"])

    def test_c8b_unit_gh_cannot_read_is_unread(self):
        git = fake_git({
            ("rev-parse", "v8.0.18^{commit}"): (0, "aaaa111\n"),
            ("--is-ancestor", "bbbb222", "aaaa111"): (0, ""),
        })
        r = dc.pin_report(self.root, self.cc, [961, 999], git=git,
                          merge_of=self.merges({961: ("MERGED", "bbbb222"), 999: ("UNREAD", "")}))
        self.assertFalse(r["ok"])
        self.assertEqual(r["unread"], 1)
        self.assertEqual(r["unit"][-1]["state"], "UNREAD")

    def test_c6b_cohort_missing_is_unread_never_pass(self):
        (self.root / "release-cohort.json").unlink()
        git = fake_git({
            ("rev-parse", "v8.0.18^{commit}"): (0, "aaaa111\n"),
            ("--is-ancestor", "bbbb222", "aaaa111"): (0, ""),
        })
        r = dc.pin_report(self.root, self.cc, [961], git=git,
                          merge_of=self.merges({961: ("MERGED", "bbbb222")}))
        self.assertFalse(r["ok"])
        self.assertEqual(r["unread"], 1)

    def test_c6c_cohort_without_cc_version_is_unread(self):
        (self.root / "release-cohort.json").write_text(
            json.dumps({"onb_version": "v28.0.1"}), encoding="utf-8")
        git = fake_git({
            ("rev-parse", "v8.0.18^{commit}"): (0, "aaaa111\n"),
            ("--is-ancestor", "bbbb222", "aaaa111"): (0, ""),
        })
        r = dc.pin_report(self.root, self.cc, [961], git=git,
                          merge_of=self.merges({961: ("MERGED", "bbbb222")}))
        self.assertFalse(r["ok"])
        self.assertEqual(r["unread"], 1)

    def test_c9_no_cc_repo_is_unread_never_pass(self):
        r = dc.pin_report(self.root, None, [961])
        self.assertFalse(r["ok"])
        self.assertGreaterEqual(r["unread"], 1)


class Overall(unittest.TestCase):
    def test_any_failing_check_means_not_complete(self):
        self.assertTrue(dc.overall([{"check": "a", "ok": True}, {"check": "b", "ok": True}])["complete"])
        self.assertFalse(dc.overall([{"check": "a", "ok": True}, {"check": "b", "ok": False}])["complete"])
        self.assertFalse(dc.overall([])["complete"])

    def test_unread_counts_through(self):
        t = dc.overall([{"check": "a", "ok": True, "unread": 2}])
        self.assertEqual(t["unread"], 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
