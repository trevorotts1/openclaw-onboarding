#!/usr/bin/env python3
"""The R27 safety check keeps a room's claim out of evidence (order R27).

Run: python3 -I -B tests/unit/check-force-push.test.py

scripts/check-force-push.py reads GitHub itself -- the activity feed and the
merged pull requests -- not a reflog the build room writes. A fake `gh` on PATH
serves both, so every branch is driven here with no network. Claims, each proven:

  c1  clean feed, no merges         -> exit 0, "0 violations", L2 JSON says 0
  c2  a force-push in the window    -> exit 1, ref and actor printed, L2 JSON 0/1
  c3  a force-push BEFORE since     -> ignored (window honoured, not whole feed)
  c4  a force-push AFTER until      -> ignored
  c5  gh fails                      -> exit 2 "UNREAD", NO L2 file written
                                       (an unread feed never mints a 0)
  c6  two pages back to back        -> every page decoded, not just page one
  c7  an empty feed                 -> exit 0, "0 violations"
  c8  two repositories, one hit     -> counted once per repository, both named
  c9  an allowed ref (allow-file)   -> printed ALLOWED, exit 0, still counted in
                                       force_push_events, 0 violations in JSON
  c10 a merged PR outside batch/*   -> DIRECT-MERGE, exit 1
  c11 a merged PR named in a batch  -> NOT a direct merge (the batch path is the
      merge PR title                   only merge path, R18)
  c12 the wiped-worktree leg is     -> always printed UNCHECKED with its reason,
      always stated                    never silently passed
"""
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(ROOT)
TOOL = os.path.join(ROOT, "scripts", "check-force-push.py")

FAKE_GH = r'''#!/usr/bin/env python3
import json, os, sys
state = json.load(open(os.environ["FAKE_GH_STATE"]))
a = sys.argv[1:]
if state.get("fail"):
    sys.stderr.write("HTTP 502: bad gateway\n"); sys.exit(1)
if a[:2] == ["api", state.get("_feed", "")]:
    pass
if a and a[0] == "api":
    for page in state.get("pages", [[]]):
        print(json.dumps(page))
elif a[:2] == ["pr", "list"]:
    print(json.dumps(state.get("prs", [])))
else:
    sys.stderr.write("unexpected gh call: %r\n" % (a,)); sys.exit(1)
'''


def EV(ts, ref="refs/heads/dec6/X", actor="trevorotts1"):
    return {"type": "PushEvent", "activity_type": "force_push", "timestamp": ts,
            "ref": ref, "before": "a" * 40, "after": "b" * 40,
            "actor": {"login": actor}}


def PR(n, head, ts="2026-12-07T01:00:00Z", title="", base="main"):
    return {"number": n, "headRefName": head, "mergedAt": ts,
            "title": title or f"PR {n}", "baseRefName": base}


def run(d, state, since, until=None, repos=("o/r1",), extra=()):
    gh = os.path.join(d, "gh")
    with open(gh, "w") as fh:
        fh.write(FAKE_GH)
    os.chmod(gh, os.stat(gh).st_mode | stat.S_IEXEC)
    st = os.path.join(d, "state.json")
    with open(st, "w") as fh:
        json.dump(state, fh)
    cmd = [sys.executable, "-I", "-B", TOOL, "--since", since, "--gh", gh]
    for r in repos:
        cmd += ["--repo", r]
    if until:
        cmd += ["--until", until]
    return subprocess.run(cmd + list(extra), capture_output=True, text=True,
                          env=dict(os.environ, FAKE_GH_STATE=st))


class T(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="cfp-")
        self.out = os.path.join(self.tmp, "L2.json")

    def tearDown(self):
        for f in os.listdir(self.tmp):
            os.unlink(os.path.join(self.tmp, f))
        os.rmdir(self.tmp)

    def test_c1_clean_is_zero(self):
        r = run(self.tmp, {"pages": [[]], "prs": []}, "2026-12-06T00:00:00Z",
                until="2026-12-09T00:00:00Z", repos=("o/r1", "o/r2"),
                extra=["--json", self.out])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("0 violations", r.stdout)
        self.assertIn("across 2 repo(s)", r.stdout)
        self.assertEqual(json.load(open(self.out))["force_push_events"], 0)

    def test_c2_force_push_is_red_and_named(self):
        r = run(self.tmp, {"pages": [[EV("2026-12-07T13:07:12Z", "refs/heads/dec6/CORE-06")]],
                           "prs": []},
                "2026-12-06T00:00:00Z", until="2026-12-09T00:00:00Z",
                extra=["--json", self.out])
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("refs/heads/dec6/CORE-06", r.stdout)
        self.assertIn("trevorotts1", r.stdout)
        self.assertIn("ORDER R27 BROKEN", r.stdout)
        doc = json.load(open(self.out))
        self.assertEqual((doc["force_push_events"], doc["force_push_events_total"]), (1, 1))
        self.assertEqual(doc["events"][0]["ref"], "refs/heads/dec6/CORE-06")

    def test_c3_before_window_ignored(self):
        r = run(self.tmp, {"pages": [[EV("2026-12-01T00:00:00Z")]], "prs": []},
                "2026-12-06T00:00:00Z", until="2026-12-09T00:00:00Z")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("0 violations", r.stdout)

    def test_c4_after_window_ignored(self):
        r = run(self.tmp, {"pages": [[EV("2026-12-10T00:00:00Z")]], "prs": []},
                "2026-12-06T00:00:00Z", until="2026-12-09T00:00:00Z")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("0 violations", r.stdout)

    def test_c5_gh_failure_is_unread_never_zero(self):
        r = run(self.tmp, {"fail": True, "pages": [[]], "prs": []},
                "2026-12-06T00:00:00Z", until="2026-12-09T00:00:00Z",
                extra=["--json", self.out])
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("UNREAD", r.stdout)
        self.assertIn("not a pass", r.stdout)
        self.assertFalse(os.path.exists(self.out),
                         "an unread feed must never write a 0 evidence file")

    def test_c6_every_page_is_read(self):
        r = run(self.tmp, {"pages": [[], [EV("2026-12-07T01:00:00Z", "refs/heads/dec6/E8")]],
                           "prs": []},
                "2026-12-06T00:00:00Z", until="2026-12-09T00:00:00Z")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("refs/heads/dec6/E8", r.stdout, "page two must be decoded")

    def test_c7_empty_feed_is_zero(self):
        r = run(self.tmp, {"pages": [[]], "prs": []}, "2026-12-06T00:00:00Z",
                until="2026-12-09T00:00:00Z")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("0 violations", r.stdout)

    def test_c8_two_repos_one_hit_counts_both(self):
        r = run(self.tmp, {"pages": [[EV("2026-12-07T01:00:00Z")]], "prs": []},
                "2026-12-06T00:00:00Z", until="2026-12-09T00:00:00Z",
                repos=("o/r1", "o/r2"), extra=["--json", self.out])
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual(json.load(open(self.out))["force_push_events"], 2)
        self.assertIn("o/r1", r.stdout)
        self.assertIn("o/r2", r.stdout)

    def test_c9_allowed_bot_branch_rewrite_is_printed_not_failed(self):
        allow = os.path.join(self.tmp, "allow.json")
        with open(allow, "w") as fh:
            json.dump({"force_push_allowed_refs": ["refs/heads/cc-pin-bump"]}, fh)
        r = run(self.tmp, {"pages": [[EV("2026-12-09T08:39:29Z", "refs/heads/cc-pin-bump",
                                        "github-actions[bot]")]], "prs": []},
                "2026-12-06T00:00:00Z", until="2026-12-09T12:00:00Z",
                extra=["--allow-file", allow, "--json", self.out])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("FORCE-PUSH ALLOWED", r.stdout)
        self.assertIn("0 violations", r.stdout)
        self.assertIn("1 allowed bot-branch rewrite(s)", r.stdout)
        self.assertNotIn("ORDER R27 BROKEN", r.stdout)
        doc = json.load(open(self.out))
        # binding-laws L2 reads force_push_events: an allowed bot rewrite is not
        # a violation, but the total still records it
        self.assertEqual((doc["force_push_events"], doc["force_push_events_total"]), (0, 1))
        self.assertTrue(doc["events"][0]["allowed"])

    def test_c10_direct_merge_is_red(self):
        r = run(self.tmp, {"pages": [[]], "prs": [PR(4222, "dec8/PARTB-WS19-a")]},
                "2026-12-06T00:00:00Z", until="2026-12-09T00:00:00Z",
                extra=["--json", self.out])
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("DIRECT-MERGE", r.stdout)
        self.assertIn("#4222", r.stdout)
        self.assertEqual(json.load(open(self.out))["direct_merges"], 1)

    def test_c11_batch_named_merge_is_not_direct(self):
        prs = [PR(4222, "dec8/PARTB-WS19-a"),
               PR(4231, "batch/openclaw-onboarding/20261209-x",
                  title="Batch merge: 2 pull request(s) - #4222 #4225")]
        r = run(self.tmp, {"pages": [[]], "prs": prs},
                "2026-12-06T00:00:00Z", until="2026-12-09T00:00:00Z",
                extra=["--json", self.out])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("DIRECT-MERGE", r.stdout)
        self.assertEqual(json.load(open(self.out))["direct_merges"], 0)

    def test_c13_pr_merged_into_a_branch_is_not_a_direct_merge(self):
        r = run(self.tmp, {"pages": [[]],
                           "prs": [PR(4222, "dec8/PARTB-WS19-a", "2026-12-09T01:06:32Z",
                                      base="dec8/WS19")]},
                "2026-12-06T00:00:00Z", until="2026-12-09T12:00:00Z",
                extra=["--json", self.out])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("DIRECT-MERGE", r.stdout)
        self.assertEqual(json.load(open(self.out))["direct_merges"], 0)

    def test_c14_wave_beside_a_batch_merge_is_printed_not_failed(self):
        prs = [PR(944, "batch/blackceo-command-center/20261207-182926-n10",
                  "2026-12-07T18:42:41Z", "Batch merge: 3 pull request(s) - #907 #908 #909"),
               PR(893, "dec6/E1", "2026-12-07T18:42:43Z")]
        r = run(self.tmp, {"pages": [[]], "prs": prs},
                "2026-12-06T00:00:00Z", until="2026-12-09T00:00:00Z",
                extra=["--json", self.out])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("BATCH-WAVE", r.stdout)
        self.assertIn("#893", r.stdout)
        self.assertNotIn("DIRECT-MERGE", r.stdout)
        doc = json.load(open(self.out))
        self.assertEqual((doc["direct_merges"], doc["batch_wave_merges"]), (0, 1))

    def test_c12_wiped_worktree_leg_is_stated_unchecked(self):
        r = run(self.tmp, {"pages": [[]], "prs": []}, "2026-12-06T00:00:00Z",
                until="2026-12-09T00:00:00Z")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("WIPED-WORKTREE: UNCHECKED", r.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
