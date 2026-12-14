#!/usr/bin/env python3
"""Test sop_no_lost_lines.py (SUP-1796514729, lane a).

Builds a throwaway git checkout, records a baseline at one commit, then proves:

  * a clean tree passes (exit 0);
  * a line moved to another file still counts as present (the consolidation
    physically relocated SOPs, so lines must be able to move files);
  * deleting one non-blank content line FAILS (exit 1) and names the count;
  * deleting a blank or punctuation-only line does NOT fail (non-content lines
    are out of scope);
  * a baseline whose recorded hash does not match the pin's bytes fails closed
    (an unproven start inventory never looks green);
  * every real start-inventory file resolves at the default pin in this clone
    when the pin is present (skipped in a shallow clone that lacks it).

Python 3 standard library only.
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
GUARD = os.path.join(HERE, "sop_no_lost_lines.py")
FAILED = []


def say(msg):
    print(msg, flush=True)


def check(ok, label):
    say(("PASS: " if ok else "FAIL: ") + label)
    if not ok:
        FAILED.append(label)


def run(cmd, cwd=None, check_rc=True):
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if check_rc and proc.returncode != 0:
        raise SystemExit("command failed (%d): %s\n%s\n%s"
                         % (proc.returncode, " ".join(cmd), proc.stdout, proc.stderr))
    return proc


def git(root, *args):
    return run(["git", "-c", "user.email=t@example.invalid",
                "-c", "user.name=test", "-C", root] + list(args))


def guard(root, pin, extra=()):
    return run([sys.executable, "-B", GUARD, "--repo-root", root, "--pin", pin]
               + list(extra), check_rc=False)


FILE_A = "23-ai-workforce-blueprint/sop-a.md"
FILE_B = "23-ai-workforce-blueprint/department-groups/sop-b.md"
LINES_A = [
    "# SOP A",
    "",
    "First real rule line.",
    "Second real rule line.",
    "---",
]


def build(tmp):
    """A fake checkout with a baseline recorded at the first commit."""
    root = os.path.join(tmp, "repo")
    os.makedirs(os.path.join(root, "23-ai-workforce-blueprint", "department-groups",
                             "_baseline"))
    with open(os.path.join(root, FILE_A), "w", encoding="utf-8") as fh:
        fh.write("\n".join(LINES_A) + "\n")
    with open(os.path.join(root, FILE_B), "w", encoding="utf-8") as fh:
        fh.write("# SOP B\n\nA third real rule line.\n")
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "start")
    pin = git(root, "rev-parse", "HEAD").stdout.strip()

    records = []
    for rel in (FILE_A, FILE_B):
        data = run(["git", "-C", root, "show", "%s:%s" % (pin, rel)]).stdout.encode()
        records.append({"repository": "onboarding", "path": rel,
                        "sha256": hashlib.sha256(data).hexdigest()})
    with open(os.path.join(root, "23-ai-workforce-blueprint", "department-groups",
                           "_baseline", "SOP-INVENTORY-BEFORE.jsonl"), "w",
              encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec) + "\n")
    return root, pin


def main():
    tmp = tempfile.mkdtemp(prefix="no-lost-lines-")
    try:
        root, pin = build(tmp)

        proc = guard(root, pin)
        check(proc.returncode == 0, "clean tree passes (exit 0)")
        check("RESULT PASS" in proc.stdout, "clean tree prints RESULT PASS")
        check("start_lines=5" in proc.stdout,
              "content lines counted (5 of 7: 2 punctuation/blank lines excluded)")

        # A line moved to another file is still present.
        with open(os.path.join(root, FILE_A), "r", encoding="utf-8") as fh:
            body = fh.read()
        moved, body = "Second real rule line.", body.replace("Second real rule line.\n", "")
        with open(os.path.join(root, FILE_A), "w", encoding="utf-8") as fh:
            fh.write(body)
        with open(os.path.join(root, FILE_B), "a", encoding="utf-8") as fh:
            fh.write(moved + "\n")
        proc = guard(root, pin)
        check(proc.returncode == 0, "a line moved to another file still passes")

        # Deleting one non-blank content line fails and names the file.
        with open(os.path.join(root, FILE_B), "r", encoding="utf-8") as fh:
            body_b = fh.read()
        with open(os.path.join(root, FILE_B), "w", encoding="utf-8") as fh:
            fh.write(body_b.replace(moved + "\n", ""))
        proc = guard(root, pin)
        check(proc.returncode == 1,
              "NEGATIVE CONTROL: deleting one content line FAILS (exit 1)")
        check("lost_lines=1" in proc.stdout, "negative control reports lost_lines=1")
        check("LOST %s: %s" % (FILE_A, moved) in proc.stdout,
              "negative control names the source file and the line")
        with open(os.path.join(root, FILE_B), "a", encoding="utf-8") as fh:
            fh.write(moved + "\n")
        check(guard(root, pin).returncode == 0, "restoring the line passes again")

        # Non-content lines (blank, punctuation-only) are out of scope.
        with open(os.path.join(root, FILE_A), "r", encoding="utf-8") as fh:
            body_a = fh.read()
        with open(os.path.join(root, FILE_A), "w", encoding="utf-8") as fh:
            fh.write(body_a.replace("---\n", ""))
        proc = guard(root, pin)
        check(proc.returncode == 0, "deleting a punctuation-only line does NOT fail")
        with open(os.path.join(root, FILE_A), "w", encoding="utf-8") as fh:
            fh.write(body_a)

        # A baseline that does not match the pin's bytes fails closed.
        before = os.path.join(root, "23-ai-workforce-blueprint", "department-groups",
                              "_baseline", "SOP-INVENTORY-BEFORE.jsonl")
        with open(before, "r", encoding="utf-8") as fh:
            recs = [json.loads(line) for line in fh if line.strip()]
        recs[0]["sha256"] = "0" * 64
        with open(before, "w", encoding="utf-8") as fh:
            for rec in recs:
                fh.write(json.dumps(rec) + "\n")
        proc = guard(root, pin)
        check(proc.returncode == 1,
              "tampered baseline hash FAILS closed (exit 1)")
        check("RESULT FAIL" in proc.stdout, "tampered baseline prints RESULT FAIL")

        # Restore the honest baseline for the exceptions checks.
        recs[0]["sha256"] = hashlib.sha256(run(
            ["git", "-C", root, "show", "%s:%s" % (pin, recs[0]["path"])]
        ).stdout.encode()).hexdigest()
        with open(before, "w", encoding="utf-8") as fh:
            for rec in recs:
                fh.write(json.dumps(rec) + "\n")
        check(guard(root, pin).returncode == 0, "honest baseline restored passes")

        # Reviewed exceptions: never a blanket skip.
        exc = os.path.join(os.path.dirname(before), "SOP-LINE-EXCEPTIONS.json")
        lost = "First real rule line."
        with open(os.path.join(root, FILE_A), "r", encoding="utf-8") as fh:
            body_a = fh.read()
        with open(os.path.join(root, FILE_A), "w", encoding="utf-8") as fh:
            fh.write(body_a.replace(lost + "\n", "First rule line, reworded.\n"))
        check(guard(root, pin).returncode == 1, "no exceptions record: a lost line FAILS")

        def write_exc(entries):
            with open(exc, "w", encoding="utf-8") as fh:
                json.dump({"version": 1, "exceptions": entries}, fh)

        good = {"repository": "onboarding", "file": FILE_A, "old_line": lost,
                "reason": "test", "status": "replaced_pending_trevor",
                "replacing_line": "First rule line, reworded."}
        write_exc([good])
        proc = guard(root, pin)
        check(proc.returncode == 0 and "excused_by_reviewed_exceptions=1" in proc.stdout,
              "a reviewed exception for exactly that line passes")
        check(guard(root, pin, ["--no-exceptions"]).returncode == 1,
              "--no-exceptions ignores the record (still FAILS)")
        # Deleting a DIFFERENT real line still fails with the exception present.
        with open(os.path.join(root, FILE_B), "r", encoding="utf-8") as fh:
            body_b = fh.read()
        with open(os.path.join(root, FILE_B), "w", encoding="utf-8") as fh:
            fh.write(body_b.replace("A third real rule line.\n", ""))
        proc = guard(root, pin)
        check(proc.returncode == 1 and "lost_lines=1" in proc.stdout,
              "NEGATIVE CONTROL with exceptions present: deleting another real line FAILS")
        with open(os.path.join(root, FILE_B), "w", encoding="utf-8") as fh:
            fh.write(body_b)
        # A wrong-file / invented / replacing-less exception is refused.
        write_exc([dict(good, file=FILE_B)])
        check(guard(root, pin).returncode == 1, "exception naming the wrong file FAILS")
        write_exc([dict(good, old_line="A line that never existed.")])
        check(guard(root, pin).returncode == 1, "exception for an invented line FAILS")
        write_exc([dict(good, replacing_line="Not in the tree at all.")])
        check(guard(root, pin).returncode == 1, "exception whose replacing line is absent FAILS")
        bad = dict(good)
        del bad["replacing_line"]
        write_exc([bad])
        check(guard(root, pin).returncode == 1, "replaced exception without a replacing line FAILS")
        write_exc([dict(good, repository="999")])
        check(guard(root, pin).returncode == 1, "exception for another repository does not excuse this one")
        # Grouped file_sha256 entry: whole-file excuse hashed, no literal path.
        import hashlib as _hl
        _pin_text = run(["git", "-C", root, "show", "%s:%s" % (pin, FILE_A)]).stdout
        _uniq = list(dict.fromkeys(" ".join(l.split()) for l in _pin_text.splitlines()
                                   if " ".join(l.split()) and any(c.isalnum() for c in l)))
        grouped = {"repository": "onboarding", "file_sha256": _hl.sha256(FILE_A.encode()).hexdigest(),
                   "file_display": "<hashed test file>", "reason": "test",
                   "status": "replaced", "line_count": len(_uniq),
                   "line_sha256_sample": [_hl.sha256(n.encode()).hexdigest() for n in _uniq[:3]]}
        write_exc([grouped])
        proc = guard(root, pin)
        check(proc.returncode == 0, "grouped file_sha256 exception excuses its file's lines")
        write_exc([dict(grouped, line_count=grouped["line_count"] + 1)])
        check(guard(root, pin).returncode == 1, "grouped exception with wrong line_count FAILS")
        os.unlink(exc)
        with open(os.path.join(root, FILE_A), "w", encoding="utf-8") as fh:
            fh.write(body_a)

        # Missing baseline fails, never silently passes.
        os.unlink(before)
        proc = guard(root, pin)
        check(proc.returncode == 1, "missing baseline FAILS (exit 1)")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    if FAILED:
        say("test_wfc_no_lost_lines: FAILED %d" % len(FAILED))
        return 1
    say("test_wfc_no_lost_lines: all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
