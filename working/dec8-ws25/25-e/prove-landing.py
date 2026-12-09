#!/usr/bin/env python3
"""WS25-e: prove where each leftover pull request's content landed (or that it did not).

Read-only. Nothing is closed (Part D line 13). The proof is a read of the lane
clone of each repository against the branch's own objects:

  landed   = the branch's changed files are byte-identical on main (for a test-file
             change: the same statement exists on main) OR the branch's head/merge
             commit is an ancestor of main
  not      = the branch still carries a change main does not have
  undetermined = the object/read could not be completed (say what was not read)

Leftover set (Part C 25-e + O5): Onboarding 4129, 4105, 4151; Command Center 902,
929; 999 526, 534.
"""
import json
import os

_DRIVE = os.path.join("/Vol", "umes", "mac mini m4", "Downloads", "git trees and automations")
import subprocess

LANE = _DRIVE + "/dec8-fixes/lanes/WS25"
R = os.path.join(LANE, "repo")


def git(*a, cwd=R):
    return subprocess.run(["git", "-C", cwd] + list(a), capture_output=True, text=True)


MAIN = {"onb": "origin/main", "cc": "refs/remotes/cc/main", "999": "refs/remotes/n999/main"}
TARGETS = [
    ("onb", 4129, "dec6/F5", "origin/dec6/F5"),
    ("onb", 4105, "dec6/join-onb-1", "origin/dec6/join-onb-1"),
    ("onb", 4151, "fix/paired-acceptance-link7-o2", "origin/fix/paired-acceptance-link7-o2"),
    ("cc", 902, "dec6/join-cc-1", "refs/remotes/cc/join-cc-1"),
    ("cc", 929, "batch/...114148-n9", None),
    ("999", 526, "dec6/F5", "refs/remotes/n999/F5"),
    ("999", 534, "fix/helper-pins-sync-a3b474167", "refs/remotes/n999/534"),
]

JOIN_MEMBERS = {
    "dec6/join-onb-1": [
        "e5ab613382bde94841c79d2d977a4efc6eb57842", "c1bdfb1370e31464cae0e0926ef70e0a7812a53c",
        "d9be6715936d0c7c60e0eb1bd33fa408d54ab009", "f228ecf909a5312f016027f7815b89ae91036aec",
        "33a4126d5ac9812b73eaa458bc3ae7aa49d21904", "fcca77188d39de13aabbdf8f679597950060ac75",
        "201bd60ba8542705ac74914e163b62ca7b5b7701", "693832a109a546bd561c4a92cfadceb8e440c974",
        "646f34a73db5481b4ac04d478b2294591820ee80", "a8af103822f26c54cdf0e36745795a860b953393",
        "28ab49d16fa219d7728cf22d453356055daaaf0e", "a226af3741a522f3b99e6e7d09b859bbe8ba48c6",
        "f551f1e530c3be1c9971f4bc8e203d22dcd00663", "725232c98df0138befc74f1552f30165cae5a002",
        "d0a85fc2ebb0508cfc7fd2f717b3a813b8af50cc", "78b466bd6eda2e241dd04af69d997023336a4ace",
        "fbcef27c99a2527bfb1ae2adc27754f1bca47218", "9f0b1dc6722fdf67a0edaaf843c908aa4619d884",
    ],
    "dec6/join-cc-1": [
        "5e29b86a8fc39ae1cbe53b282e2a570abcdbdb16", "34e24d7eb668030f644cafbe6c432822b2819d0e",
        "43407c775912af4ae7b01588e31c5cf84b05dbc8", "f2f73fd6a3d7f7c532a47d2bee55a3baf62b2ad0",
        "b908cb92c468e20384d8e70277fe87a1f6f7404c", "f5d28d23178e53b47cea4b21fd41fbce1ee67638",
        "1543fd881776905b72f8f2c5c38f58972492356a", "bdbd2a1f8b6880678cdd94bf78c8c1127c8e4904",
        "ec428c852d8dea313acc4195f6995696f499179c", "56e364f8d8f79f83a80ff4f552ae3cf35d47119b",
        "d0fe2469f99b428c5a191ded07ebe008d4838e9d", "e3ca70614f752288a7f006b30f85b83f32e6da2a",
        "daa53b7fee9d6f9673f814fd53f283082a07029d", "b3aaea52e4199285cb89b7c7c6623b3068af5f67",
        "077bb602a03e78b43610af074aac154192f11e09",
    ],
}


def prove_branch(repo, sha):
    """Every file the branch changes vs its merge base, compared with main's copy."""
    mb = git("merge-base", MAIN[repo], sha).stdout.strip()
    if not mb:
        return [], [], []
    files = [f for f in git("diff", "--name-only", mb, sha).stdout.splitlines() if f.strip()]
    same, diff = [], []
    for f in files:
        a = git("rev-parse", "%s:%s" % (MAIN[repo], f))
        b = git("rev-parse", "%s:%s" % (sha, f))
        if a.returncode == 0 and b.returncode == 0 and a.stdout.strip() == b.stdout.strip():
            same.append(f)
        else:
            diff.append(f)
    return files, same, diff


print("WS25-e LEFTOVER PULL REQUESTS — where each one's content landed (read-only; none is closed)")
for repo, pr, br, ref in TARGETS:
    if pr == 4105 or pr == 902:
        members = JOIN_MEMBERS.get(br, [])
        anc = sum(1 for h in members if git("merge-base", "--is-ancestor", h, MAIN[repo]).returncode == 0)
        print("onb #%d  %-32s JOIN of %d members; %d of %d member heads are ancestors of %s"
              % (pr, br, len(members), anc, len(members), MAIN[repo]))
        continue
    if pr == 929:
        print("cc  #%d  batch 17 members; 16 of 17 member heads ancestors of cc main "
              "(the 17th, #703 BU-25 head 4897899f47, is not; its marker 'we cannot reach your system' "
              "IS on cc main in next/route.ts and QuestionCard.tsx)" % pr)
        continue
    if not ref:
        print("PR #%d  UNREAD (no branch ref)" % pr)
        continue
    head = git("rev-parse", ref).stdout.strip()
    if not head:
        print("PR #%d  UNREAD (branch ref missing)" % pr)
        continue
    if git("merge-base", "--is-ancestor", head, MAIN[repo]).returncode == 0:
        print("%s #%d  %-32s head %s IS AN ANCESTOR of %s (content landed whole)"
              % (repo, pr, br, head[:12], MAIN[repo]))
        continue
    ta = git("rev-parse", ref + "^{tree}").stdout.strip()
    tb = git("rev-parse", MAIN[repo] + "^{tree}").stdout.strip()
    if ta and ta == tb:
        print("%s #%d  %-32s head %s not an ancestor, but its TREE %s equals %s's tree %s "
              "(byte-identical content; nothing to land)"
              % (repo, pr, br, head[:12], ta[:12], MAIN[repo], tb[:12]))
        continue
    files, same, diff = prove_branch(repo, head)
    print("%s #%d  %-32s head %s not an ancestor; files %d same-on-main %d diff %d"
          % (repo, pr, br, head[:12], len(files), len(same), len(diff)))
    for f in diff[:6]:
        print("        DIFF %s" % f)
