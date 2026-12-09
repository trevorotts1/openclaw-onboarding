#!/usr/bin/env python3
"""H10: every dec6 / link_ / closeout / receipt test file is run by something.

The December 6 job wrote ten tests that run in no GitHub check. The runner that
exists (wfc-consolidation-guard.yml) only takes `23-ai-workforce-blueprint/
scripts/test_wfc_*.py` and `tests/unit/wfc-*.test.sh`, so a file named
`test_link_f_public_link.py` is invisible to CI and rots silently.

This guard lists EVERY test file in the family (dec6, link, closeout, receipt —
by path, name, or a `dec6` marker in its first bytes) and decides whether some
runner actually reaches it:

  * a workflow `run:` block names the path or the file name (comments ignored);
  * it matches a test glob a `run:` block uses (`tests/unit/wfc-*.test.sh`);
  * it lives under a directory a runner sweeps (`unittest discover -s <dir>`,
    `pytest <dir>`, `node --test <dir>`, `find <dir> -name 'test_*.py'`), with
    the step's `working-directory` honoured;
  * a folded fast guard (`scripts/ci/fast-guards.d/*.sh`) names it.

Unwired files are listed. The guard FAILS when an unwired file is not recorded
in the baseline, when the baseline names a file that is now wired or gone (the
list must shrink, never rot), and when the baseline names one of the ten
December 6 tests this guard was built for — those can never be silenced.

  python3 scripts/ci/dec6-tests-wired.py [--root DIR] [--quiet]

Exit 0 wired (or only baselined files unwired), 1 otherwise.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys

BASELINE = ".github/dec6-tests-unwired-baseline.txt"

# The ten December 6 tests (ADDENDUM Part C, unit 21-a). Never baselinable:
# this guard exists because they ran in no check.
TEN = (
    "tests/unit/test_link_f_public_link.py",
    "tests/unit/test_link_g_interview_launch.py",
    "tests/unit/dec6-done-d-receipt-skips-rejudge.test.sh",
    "tests/unit/dec6-done-e-never-erase-completion.test.sh",
    "tests/unit/send-dashboard-link.test.sh",
    "scripts/test_interview_receipt.py",
    "23-ai-workforce-blueprint/scripts/test_backfill_interview_receipt.py",
    "37-zhc-closeout/scripts/test-celebration-video-minimax-h3.sh",
    "37-zhc-closeout/scripts/test-closeout-status.sh",
    "77-council-of-wise-elders/scripts/tests/ensure-cc-access-bypass.test.sh",
)

FAMILY = re.compile(r"(^|[-_.])(dec6|link|links|closeout|receipt|receipts)([-_.]|$)", re.I)
EXT = re.compile(r"\.(py|sh|bash|mjs|cjs|js|ts)$")


def is_test_file(path: str) -> bool:
    base = path.rsplit("/", 1)[-1]
    if not EXT.search(base):
        return False          # a fixture named test-only-links.json is data
    return bool(
        base.startswith("test_")
        or base.startswith("test-")
        or base.endswith("_test.py")
        or re.search(r"\.test\.(py|sh|bash|mjs|cjs|js|ts)$", base)
    )


def in_family(root: str, path: str) -> bool:
    if FAMILY.search(path):
        return True
    try:
        with open(os.path.join(root, path), "rb") as fh:
            head = fh.read(2048).decode("utf-8", "replace").lower()
    except OSError:
        return False
    return "dec6" in head


def git_files(root: str):
    out = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True, text=True)
    if out.returncode != 0:
        raise SystemExit(f"dec6-tests-wired: cannot list files under {root}: {out.stderr.strip()}")
    return [p for p in out.stdout.split("\0") if p]


def yaml_steps(text: str):
    """(run_text, working_directory_or_None) per step that has a `run:` block.

    Hand-parsed on purpose: the guard runs before any pip install, so it may not
    import yaml. A step starts at a `- ` item; `working-directory:` inside that
    item wins over the job-level `defaults.run.working-directory`, which applies
    until the next job (`  <name>:` at two spaces).
    """
    steps = []
    lines = text.split("\n")
    job_wd = None
    step_wd = None
    step_start = None      # indent of the `- ` that opened the current step
    pending = []           # (kind, body, wd) for the current step
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        indent = len(line) - len(line.lstrip())

        if re.match(r"^  \S", line) and not stripped.startswith("-") and indent == 2:
            job_wd = None      # a new job resets the default

        m_item = re.match(r"^(\s*)-\s", line)
        if m_item:
            step_start = indent
            step_wd = None

        m_def = re.match(r"^(\s*)defaults:\s*$", line)
        if m_def:
            pending.append(("defaults", m_def.group(1), None))

        m_wd = re.match(r"^(\s*)working-directory:\s*(\S.*?)\s*$", line)
        if m_wd:
            value = m_wd.group(2).strip("'\"")
            in_defaults = False
            for kind, body, _ in pending:
                if kind == "defaults" and len(body) < indent:
                    in_defaults = True
            if in_defaults:
                job_wd = value
            else:
                step_wd = value

        m = re.match(r"^(\s*)(?:-\s+)?run:\s*(.*)$", line)
        if m:
            rest = m.group(2).strip()
            run_indent = len(m.group(1))
            if rest in ("|", ">", "|-", ">-", "|+", ">+"):
                j = i + 1
                block = []
                while j < len(lines):
                    s = lines[j]
                    if s.strip() and not s.startswith(" " * (run_indent + 1)):
                        break
                    block.append(s)
                    j += 1
                body = "\n".join(block)
                i = j
            else:
                body = rest
                i += 1
            steps.append((body, step_wd or job_wd))
            continue
        i += 1
    return steps


def strip_comments(body: str) -> str:
    return "\n".join(l for l in body.split("\n") if not l.strip().startswith("#"))


def glob_rx(pattern: str):
    out, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out += "(?:.*/)?"; i += 3
        elif pattern.startswith("**", i):
            out += ".*"; i += 2
        elif pattern[i] == "*":
            out += "[^/]*"; i += 1
        elif pattern[i] == "?":
            out += "[^/]"; i += 1
        else:
            out += re.escape(pattern[i]); i += 1
    return re.compile("^" + out + "$")


def collect(root: str):
    """named files, test globs, and swept directories from every runner."""
    named, globs, dirs = set(), set(), set()
    wf_dir = os.path.join(root, ".github", "workflows")
    texts = []
    if os.path.isdir(wf_dir):
        for name in sorted(os.listdir(wf_dir)):
            if name.endswith((".yml", ".yaml")):
                texts.append(open(os.path.join(wf_dir, name), encoding="utf-8", errors="replace").read())
    guard_dir = os.path.join(root, "scripts", "ci", "fast-guards.d")
    guard_texts = []
    if os.path.isdir(guard_dir):
        for name in sorted(os.listdir(guard_dir)):
            if name.endswith(".sh"):
                guard_texts.append(open(os.path.join(guard_dir, name), encoding="utf-8", errors="replace").read())

    for text in texts:
        runs = yaml_steps(text)
        for body, wd in runs:
            body = strip_comments(body)
            for tok in re.split(r"[\s;|&()\[\]{}<>=,\"']+", body):
                tok = tok.strip()
                if not tok:
                    continue
                if "*" in tok or "?" in tok:
                    if EXT.search(tok) and "test" in tok.lower():
                        globs.add(tok)
                elif EXT.search(tok) or "/test/" in tok:
                    named.add(tok)
            for m in re.finditer(r"unittest\s+discover\s+(?:-s|-t)\s+(\S+)", body):
                dirs.add(join_target(wd, m.group(1)))
            for m in re.finditer(r"node\s+--test\s+(\S+)", body):
                if not EXT.search(m.group(1)):
                    dirs.add(join_target(wd, m.group(1)))
            for m in re.finditer(r"\bpytest\b([^\n;&|]*)", body):
                for tok in m.group(1).split():
                    tok = tok.strip("'\"")
                    if not tok or tok.startswith("-"):
                        continue
                    if tok.endswith("/") or os.path.isdir(os.path.join(root, tok)):
                        dirs.add(join_target(wd, tok.rstrip("/")) + "/")
            for m in re.finditer(r"find\s+(\S+)[^\n]*-name\s+'?(test_\*\.py|\*_test\.py)", body):
                dirs.add(join_target(wd, m.group(1).rstrip("/")) + "/")

    for text in guard_texts:
        body = strip_comments(text)
        for tok in re.split(r"[\s;|&()\[\]{}<>=,\"']+", body):
            tok = tok.strip()
            if tok and EXT.search(tok):
                named.add(tok)
        for m in re.finditer(r"unittest\s+discover\s+(?:-s|-t)\s+(\S+)", body):
            dirs.add(m.group(1))
        for m in re.finditer(r"node\s+--test\s+(\S+)", body):
            if not EXT.search(m.group(1)):
                dirs.add(m.group(1))
        for m in re.finditer(r"\bpytest\b([^\n;&|]*)", body):
            for tok in m.group(1).split():
                tok = tok.strip("'\"")
                if not tok or tok.startswith("-"):
                    continue
                if tok.endswith("/") or os.path.isdir(os.path.join(root, tok)):
                    dirs.add(tok.rstrip("/") + "/")
    return named, globs, dirs


def join_target(wd, target: str) -> str:
    if not wd or wd.startswith("${{"):
        return target
    if target.startswith("/"):
        return target
    return os.path.normpath(os.path.join(wd, target))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=None)
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()
    root = args.root or subprocess.run(
        ["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True
    ).stdout.strip()
    if not root or not os.path.isdir(root):
        print("dec6-tests-wired: UNREAD no repository root", file=sys.stderr)
        return 1

    files = git_files(root)
    named, globs, dirs = collect(root)
    rxs = {g: glob_rx(g) for g in globs}

    baseline = set()
    bpath = os.path.join(root, BASELINE)
    if os.path.isfile(bpath):
        for line in open(bpath, encoding="utf-8"):
            line = line.strip()
            if line and not line.startswith("#"):
                baseline.add(line)

    family = sorted(p for p in files if is_test_file(p) and in_family(root, p))
    unwired, wired = [], []
    for path in family:
        base = path.rsplit("/", 1)[-1]
        if path in named or base in named:
            wired.append(path)
            continue
        if any(rx.match(path) for rx in rxs.values()):
            wired.append(path)
            continue
        if any((path + "/").startswith(d) for d in dirs):
            wired.append(path)
            continue
        unwired.append(path)

    if not args.quiet:
        for path in family:
            print(("WIRED   " if path in wired else "UNWIRED ") + path)
        print(f"\nfamily test files: {len(family)}  wired: {len(wired)}  unwired: {len(unwired)}")

    failures = []
    for path in unwired:
        if path in TEN:
            failures.append(f"UNWIRED (December 6 test, never baselinable): {path}")
        elif path not in baseline:
            failures.append(f"UNWIRED (not in {BASELINE}): {path}")
    for path in sorted(baseline):
        if path in TEN:
            failures.append(f"BASELINE NAMES A DECEMBER 6 TEST: {path}")
        elif path not in unwired:
            failures.append(f"BASELINE STALE (now wired or gone): {path}")

    ten_unwired = [p for p in TEN if p in unwired]
    ten_missing = [p for p in TEN if p not in files]
    if not args.quiet:
        print(f"the ten: {len(TEN) - len(ten_unwired) - len(ten_missing)} wired, "
              f"{len(ten_unwired)} unwired, {len(ten_missing)} absent")
        for p in ten_unwired:
            print("  ten-unwired " + p)
        for p in ten_missing:
            print("  ten-absent  " + p)

    if failures:
        # An absent ten file is not wired; it is a missing test.
        for p in ten_missing:
            failures.append(f"THE TEN: file is not in the repository: {p}")
        print("\nFAIL dec6-tests-wired:", file=sys.stderr)
        for f in failures:
            print("  " + f, file=sys.stderr)
        return 1
    print("PASS dec6-tests-wired: every family test is run, or baselined with a shrink-only list")
    return 0


if __name__ == "__main__":
    sys.exit(main())
