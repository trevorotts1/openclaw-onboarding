#!/usr/bin/env python3
"""cc-pin-follow.py — keep the Command Center pin current when CC cuts a newer tag.

WHY THIS EXISTS
---------------
The CC pin is not one number. It is seven checked places, every one a hard CI gate:

  1. cc-compat.json commandCenter.pinnedTag        (fleet-refresh + Skill 32 deploy target)
  2. release-cohort.json cc_version                 (the tested pair; == pinnedTag)
  3. release-cohort.json cc_sha + sources.command_center.{sha,tag_object_sha}
                                                    (must be the PEELED commit of #2)
  4. README.md "Paired Command Center: **vX.Y.Z**"  (check-readme-current-release.sh)
  5. DIRECT-TO-AGENT-UPDATE-MESSAGE.md "pairs with Command Center vX.Y.Z"
                                                    (check-doc-currency-guards.sh)
  6. docs/interview-launch-recovery.md "Paired releases: ... Command Center vX.Y.Z"
                                                    (check-doc-currency-guards.sh)
  7. tests/unit/cc-runtime-preflight.test.py CC_PIN  (deliberately NOT derived from
     cc-compat.json — it must stay a hand-visible literal, so it is rolled here)

Nothing followed a new CC release, so the pin moved only when a human noticed, and
then only after the four guards above went red on the follow-up PR. This script is
that follow-up, made deterministic: all seven move in one run, so a pin bump cannot
land half-done.

It reuses the repo's own writers instead of re-implementing them:
  scripts/pin-cc-tag.py            cc-compat.json + release-cohort.json cc_version (atomic pair)
  scripts/roll-release-cohort.py   cc_sha + the sources.command_center block
then rolls the four remaining companion tokens.

WHAT IT NEVER DOES
------------------
* never self-merges, never pushes, never tags (the workflow opens a PR; the operator merges)
* never moves minVersion (a separate reviewed decision: only a skill needing a brand-new
  endpoint forces the floor up, because an older CC answers that endpoint with 404)
* never touches cc-compat.json decisionEngine SHAs (no guard in this repo reads them,
  so a pin bump has no reason to rewrite them)
* never bumps /version (a pin bump is not a release)

Usage:
  cc-pin-follow.py --repo-root DIR --check [--newest TAG]   # decide only; writes nothing
  cc-pin-follow.py --repo-root DIR --apply [--newest TAG]   # move pin + companions

--newest overrides the remote lookup so the SAME compare path can be driven by a
fake tag (the workflow proves it that way). --apply against a tag the remote does
not carry is refused: cc_sha is never recorded as a guess.

Exit codes:
  0  decision made (current, or newer and applied under --apply)
  2  usage error, unreachable remote, no such tag on apply, or a companion pattern
     that no longer matches — fail closed, so a silently skipped pin goes red here
     instead of leaving a stale value behind a green build
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys

_TAG_RE = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
DEFAULT_REPO = "trevorotts1/blackceo-command-center"

# Companion pins: (path, regex, replacement). Group 1 is the prefix that must be
# preserved. Each pattern is quoted from the guard that checks it, so an edit to a
# guard's wording breaks this loudly instead of silently skipping its file.
COMPANIONS = (
    ("README.md",
     re.compile(r"(Paired Command Center: \*\*)v\d+\.\d+\.\d+(\*\*)"),
     lambda m, tag: m.group(1) + tag + m.group(2)),
    ("DIRECT-TO-AGENT-UPDATE-MESSAGE.md",
     re.compile(r"(pairs with Command Center )v\d+\.\d+\.\d+"),
     lambda m, tag: m.group(1) + tag),
    ("docs/interview-launch-recovery.md",
     re.compile(r"(^Paired releases: onboarding v\d+\.\d+\.\d+ / Command Center )v\d+\.\d+\.\d+",
                re.MULTILINE),
     lambda m, tag: m.group(1) + tag),
    ("tests/unit/cc-runtime-preflight.test.py",
     re.compile(r"(^CC_PIN = ')v\d+\.\d+\.\d+(')", re.MULTILINE),
     lambda m, tag: m.group(1) + tag + m.group(2)),
)


def _die(msg: str) -> "NoReturn":
    print(f"cc-pin-follow: {msg}", file=sys.stderr)
    sys.exit(2)


def _semver(tag: str):
    m = _TAG_RE.match(tag.strip())
    if not m:
        raise ValueError(f"not vMAJOR.MINOR.PATCH: {tag!r}")
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def _remote_tags(repo: str, timeout: int = 120):
    """(newest_tag, {tag: (tag_object_sha, peeled_sha)}) read from the live remote.

    ls-remote needs no clone and no credentials for a public repo. An annotated
    tag reports two lines (the object, then `^{}` = the peeled commit); a
    lightweight tag reports only itself and peels to itself.
    """
    url = f"https://github.com/{repo}.git"
    try:
        proc = subprocess.run(["git", "ls-remote", "--tags", url],
                              capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        _die(f"cannot query {url}: {exc}")
    if proc.returncode != 0:
        _die(f"git ls-remote {url} failed: {proc.stderr.strip()}")

    objs, peeled = {}, {}
    for line in proc.stdout.splitlines():
        parts = line.split()
        if len(parts) != 2 or not parts[1].startswith("refs/tags/"):
            continue
        sha, name = parts[0], parts[1][len("refs/tags/"):]
        if name.endswith("^{}"):
            peeled[name[:-3]] = sha
        else:
            objs[name] = sha

    tags = {}
    for name, sha in objs.items():
        try:
            _semver(name)
        except ValueError:
            continue  # v1.2 / v1.2.3-rc1 style refs are not release tags
        tags[name] = (sha, peeled.get(name, sha))
    if not tags:
        _die(f"{repo} reports no vX.Y.Z tags")
    return max(tags, key=_semver), tags


def _write(path: str, text: str) -> None:
    tmp = path + ".cc-pin-follow.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def _roll_companions(repo_root: str, tag: str) -> list:
    """Rewrite the first occurrence of every companion token. Fail closed."""
    rolled, missing = [], []
    for rel, rx, repl in COMPANIONS:
        path = os.path.join(repo_root, rel)
        if not os.path.isfile(path):
            missing.append(f"{rel} (file absent)")
            continue
        with open(path, encoding="utf-8") as f:
            original = f.read()
        new, n = rx.subn(lambda m: repl(m, tag), original, count=1)
        if n == 0:
            missing.append(f"{rel} (pattern no longer matches: {rx.pattern})")
            continue
        if new != original:
            _write(path, new)
            rolled.append(rel)
    if missing:
        _die("companion pin missing — refusing a half-moved pin: " + "; ".join(missing))
    return rolled


def _run(*cmd, cwd):
    proc = subprocess.run(list(cmd), cwd=cwd, capture_output=True, text=True)
    sys.stdout.write(proc.stdout)
    if proc.returncode != 0:
        sys.stderr.write(proc.stderr)
        _die(f"helper failed ({proc.returncode}): {' '.join(cmd[1:3])}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repo-root", required=True)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--apply", action="store_true")
    ap.add_argument("--newest", help="override the remote lookup with this tag (dry run / test)")
    args = ap.parse_args(argv)

    root = os.path.abspath(args.repo_root)
    compat_path = os.path.join(root, "cc-compat.json")
    if not os.path.isfile(compat_path):
        _die(f"{compat_path} not found")

    with open(compat_path, encoding="utf-8") as f:
        compat = json.load(f)
    cc = compat.get("commandCenter") or {}
    pinned = cc.get("pinnedTag")
    if not isinstance(pinned, str) or not _TAG_RE.match(pinned):
        _die(f"cc-compat.json commandCenter.pinnedTag is not vX.Y.Z: {pinned!r}")
    min_ver = cc.get("minVersion")
    repo = cc.get("repo") or DEFAULT_REPO

    if args.newest:
        newest, tags = args.newest.strip(), None
        if not _TAG_RE.match(newest):
            _die(f"--newest must be vX.Y.Z, got {newest!r}")
        print(f"newest tag : {newest} (caller-supplied; remote not consulted for the decision)")
    else:
        newest, tags = _remote_tags(repo)
        print(f"newest tag : {newest} (from {repo})")

    print(f"pinnedTag  : {pinned}")
    newer = _semver(newest) > _semver(pinned)
    if not newer:
        print(f"decision=current (newest {newest} is not newer than pinnedTag {pinned}); nothing to do")
        return 0

    pin_major, new_major = _semver(pinned)[0], _semver(newest)[0]
    print(f"decision=newer (newest {newest} > pinnedTag {pinned})")
    print(f"minVersion : {min_ver} (unchanged — a pin bump never moves the floor)")
    print("major bump : " + ("YES v%d -> v%d" % (pin_major, new_major) if new_major > pin_major
                             else "no"))

    if args.check:
        print("planned writes: cc-compat.json commandCenter.pinnedTag; "
              "release-cohort.json cc_version+cc_sha+sources.command_center; "
              + ", ".join(rel for rel, _, _ in COMPANIONS))
        print("(dry run — nothing written)")
        return 0

    # 3 BEFORE 1/2: prove the tag exists and get its peel FIRST. cc_sha must be
    # the tag's own commit, never a guess — and if the peel cannot be proven,
    # nothing may be written, or the pin files are left naming a tag that does
    # not exist (tests/unit/cc-pin-follow.test.py proves this ordering).
    if tags is None:
        _, tags = _remote_tags(repo)
    if newest not in tags:
        _die(f"{repo} has no tag {newest}; cc_sha cannot be proven, refusing to record a lie")
    tag_object, peeled = tags[newest]

    # 1+2. The pin pair, through the repo's own atomic writer (refuses tag < minVersion).
    _run(sys.executable, os.path.join(root, "scripts", "pin-cc-tag.py"),
         "--repo-root", root, newest, cwd=root)

    # 3. cc_sha + the sources.command_center block.
    _run(sys.executable, os.path.join(root, "scripts", "roll-release-cohort.py"),
         "--repo-root", root, "--cc-sha", peeled,
         "--cc-tag-object-sha", tag_object, cwd=root)

    # 4-7. The companion tokens every CI gate compares against pinnedTag.
    rolled = _roll_companions(root, newest)
    print(f"companions : {', '.join(rolled) if rolled else 'none'}")
    print(f"done       : pinnedTag {pinned} -> {newest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
