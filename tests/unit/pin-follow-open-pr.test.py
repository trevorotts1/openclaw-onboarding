#!/usr/bin/env python3
"""The pin followers open a NEW pull request when none is open.

Run: python3 -I -B tests/unit/pin-follow-open-pr.test.py

scripts/pin-follow-open-pr.sh is the door the hourly follower (cc-pin-follow.yml) calls
after pushing its bump branch. A fake `gh` on PATH keeps a small pull-request
table and records every call. Claims, each proven below:

  1. no pull request ever            -> gh pr create
  2. an OPEN pull request exists     -> gh pr edit on THAT number, no create
  3. the last pull request MERGED    -> gh pr create, the merged one is never edited
  4. the last pull request CLOSED    -> gh pr create, the closed one is never edited
  5. open + older merged/closed      -> only the open one is edited
  6. the fake `gh pr view BRANCH` answers with the newest pull request whatever
     its state (like the real gh); the OLD door logic run against it edits the
     merged pull request, so scenarios 3 and 4 are not vacuous.
  7. the workflow calls the door and no longer asks `gh pr view`.
"""
import json
import os
import stat
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(ROOT)
DOOR = os.path.join(ROOT, "scripts", "pin-follow-open-pr.sh")
WORKFLOW = os.path.join(ROOT, ".github", "workflows", "cc-pin-follow.yml")
BRANCH = "cc-pin-bump"

FAKE_GH = r'''#!/usr/bin/env python3
import json, os, sys
st = os.environ["FAKE_GH_STATE"]
db = json.load(open(st))
a = sys.argv[1:]
def opt(n):
    return a[a.index(n) + 1] if n in a else None
def save():
    json.dump(db, open(st, "w"))
db["calls"].append(a)
if a[:2] == ["pr", "list"]:
    want = opt("--state")
    rows = [p for p in db["prs"] if p["head"] == opt("--head")
            and (want in (None, "all") or p["state"].lower() == want)]
    rows.sort(key=lambda p: -p["number"])
    save()
    if rows:
        print(rows[0]["number"])
elif a[:2] == ["pr", "view"]:
    rows = sorted([p for p in db["prs"] if p["head"] == a[2]], key=lambda p: -p["number"])
    save()
    if not rows:
        sys.exit(1)
    print(rows[0]["number"])
elif a[:2] == ["pr", "edit"]:
    save()
elif a[:2] == ["pr", "create"]:
    n = max([p["number"] for p in db["prs"]] + [0]) + 1
    db["prs"].append({"number": n, "state": "OPEN", "head": opt("--head")})
    db["created"] = n
    save()
    print("https://example.invalid/pull/%d" % n)
else:
    save()
    sys.exit(2)
'''


class Door(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        binDir = os.path.join(self.tmp, "bin")
        os.mkdir(binDir)
        p = os.path.join(binDir, "gh")
        with open(p, "w") as f:
            f.write(FAKE_GH)
        os.chmod(p, os.stat(p).st_mode | stat.S_IXUSR)
        self.env = {"PATH": binDir + ":/usr/bin:/bin",
                    "FAKE_GH_STATE": os.path.join(self.tmp, "state.json")}
        self.body = os.path.join(self.tmp, "body.md")
        with open(self.body, "w") as f:
            f.write("body")

    def seed(self, prs):
        with open(self.env["FAKE_GH_STATE"], "w") as f:
            json.dump({"prs": prs, "calls": []}, f)

    def db(self):
        with open(self.env["FAKE_GH_STATE"]) as f:
            return json.load(f)

    def run_door(self, prs):
        self.seed(prs)
        r = subprocess.run(["bash", DOOR, BRANCH, "the title", self.body],
                           capture_output=True, text=True, env=self.env)
        db = self.db()
        edits = [int(c[2]) for c in db["calls"] if c[:2] == ["pr", "edit"]]
        creates = [c for c in db["calls"] if c[:2] == ["pr", "create"]]
        return r, edits, creates, db

    def test_1_no_pr_ever_creates(self):
        r, edits, creates, _ = self.run_door([])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(edits, [])
        self.assertEqual(len(creates), 1)

    def test_2_open_pr_is_updated_not_duplicated(self):
        r, edits, creates, _ = self.run_door([{"number": 7, "state": "OPEN", "head": BRANCH}])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(edits, [7])
        self.assertEqual(creates, [])

    def test_3_last_pr_merged_creates_new(self):
        r, edits, creates, db = self.run_door([{"number": 4119, "state": "MERGED", "head": BRANCH}])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(edits, [], "a merged pull request must never be edited")
        self.assertEqual(len(creates), 1)
        self.assertEqual(db["created"], 4120)

    def test_4_last_pr_closed_creates_new(self):
        r, edits, creates, _ = self.run_door([{"number": 12, "state": "CLOSED", "head": BRANCH}])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(edits, [], "a closed pull request must never be edited")
        self.assertEqual(len(creates), 1)

    def test_5_open_among_older_ones_edits_only_the_open_one(self):
        r, edits, creates, _ = self.run_door([
            {"number": 5, "state": "MERGED", "head": BRANCH},
            {"number": 9, "state": "OPEN", "head": BRANCH},
            {"number": 3, "state": "CLOSED", "head": BRANCH}])
        self.assertEqual(edits, [9])
        self.assertEqual(creates, [])

    def test_5b_another_branchs_open_pr_is_not_ours(self):
        r, edits, creates, _ = self.run_door([{"number": 8, "state": "OPEN", "head": "someone-else"}])
        self.assertEqual(edits, [])
        self.assertEqual(len(creates), 1)

    def test_6_old_logic_reproduces_the_bug_on_the_fake(self):
        self.seed([{"number": 4119, "state": "MERGED", "head": BRANCH}])
        old = 'n=$(gh pr view "%s" --json number --jq .number) && gh pr edit "$n" --title t' % BRANCH
        subprocess.run(["bash", "-c", old], env=self.env, capture_output=True, text=True)
        edits = [int(c[2]) for c in self.db()["calls"] if c[:2] == ["pr", "edit"]]
        self.assertEqual(edits, [4119], "the fake must reproduce the old bug, or tests 3 and 4 prove nothing")

    def test_7_workflow_uses_the_door_not_pr_view(self):
        with open(WORKFLOW) as f:
            text = f.read()
        self.assertIn("pin-follow-open-pr.sh", text)
        self.assertNotIn("gh pr view", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
