#!/usr/bin/env python3
"""Tests for tree_shrink_proof.py (order C8: nothing shrinks on the box's own tree).

Every case builds a small departments tree under a temporary directory and runs
the real tool as a subprocess, so the exit code, the REASON lines and the last
line are the tool's own.

  s1  a tree unchanged between snapshot and verify prints NO SHRINK, exit 0
  s2  a file deleted after the snapshot is named by path and exit is 1
  s3  one of two BYTE-IDENTICAL files deleted is still a shrink (the digest
      exists elsewhere; a digest-anywhere rule would read green here)
  s4  a file whose bytes changed is named, exit 1
  s5  a file whose SOP heading count dropped is named, exit 1
  s6  a directory removed is named, exit 1
  s7  a file moved with a link left at the old path (the department
      migration's own shape) is NOT a shrink, exit 0
  s8  a tree added to after the snapshot (nothing lost) is NOT a shrink
  s9  a snapshot from another machine is refused, exit 2
  s10 a snapshot file that is not this tool's is refused, exit 2
  s11 no tree at all is UNREAD, exit 2
  s12 a runtime file (MEMORY.md) rewritten between runs is NOT a shrink, but
      deleting it IS
  s13 the tool writes nothing into the tree it reads
  s14 a whole folder moved with a directory link at the old path (the
      migration's real shape) is NOT a shrink, exit 0
  s15 a file that cannot be read at verify is UNREAD, exit 2, never a pass
  s16 a directory link back to an ancestor terminates and passes unchanged

Python 3 standard library only.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, "tree_shrink_proof.py")
FAILED = []


def say(msg):
    print(msg, flush=True)


def check(ok, label):
    say(("PASS: " if ok else "FAIL: ") + label)
    if not ok:
        FAILED.append(label)


def run(*args):
    proc = subprocess.run([sys.executable, "-I", TOOL] + list(args),
                          capture_output=True, text=True)
    return proc.returncode, proc.stdout, proc.stderr


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def make_tree(root):
    write(root / "marketing-growth" / "email" / "how-to-use-this-department.md",
          "### SOP Same\nidentical body\n")
    write(root / "marketing-growth" / "ads" / "how-to-use-this-department.md",
          "### SOP Same\nidentical body\n")
    write(root / "marketing-growth" / "email" / "SOP-A.md",
          "### SOP A\n### SOP B\nonly one copy\n")
    write(root / "sales-partnerships" / "partnerships" / "MEMORY.md", "memory v1\n")


def snap(tmp, tree):
    out = os.path.join(tmp, "before.json")
    rc, so, se = run("--snapshot", "--out", out, "--departments", str(tree))
    return rc, so, se, out


def test_s1_unchanged(tmp):
    tree = os.path.join(tmp, "depts")
    make_tree(__import__("pathlib").Path(tree))
    rc, so, se, out = snap(tmp, tree)
    check(rc == 0 and "SHRINK-SNAPSHOT" in so, "s1 snapshot writes (rc %d)" % rc)
    rc, so, se = run("--verify", "--before", out, "--departments", tree)
    check(rc == 0 and so.strip().endswith("trees=1 files=4 dirs=5")
          and "NO SHRINK" in so, "s1 unchanged tree: %r" % so.strip())


def test_s2_file_deleted(tmp):
    tree = os.path.join(tmp, "depts")
    make_tree(__import__("pathlib").Path(tree))
    rc, so, se, out = snap(tmp, tree)
    os.remove(os.path.join(tree, "marketing-growth", "email", "SOP-A.md"))
    rc, so, se = run("--verify", "--before", out, "--departments", tree)
    check(rc == 1 and "SHRUNK" in so and "REASON" in so
          and "email/SOP-A.md" in so.replace(os.sep, "/"),
          "s2 deleted file named: rc %d %r" % (rc, so.strip().splitlines()[-1]))


def test_s3_identical_duplicate_deleted(tmp):
    tree = os.path.join(tmp, "depts")
    make_tree(__import__("pathlib").Path(tree))
    rc, so, se, out = snap(tmp, tree)
    os.remove(os.path.join(tree, "marketing-growth", "ads",
                           "how-to-use-this-department.md"))
    rc, so, se = run("--verify", "--before", out, "--departments", tree)
    check(rc == 1 and "ads/how-to-use-this-department.md" in so.replace(os.sep, "/"),
          "s3 one of two identical files deleted is still a shrink: rc %d" % rc)


def test_s4_file_changed(tmp):
    tree = os.path.join(tmp, "depts")
    make_tree(__import__("pathlib").Path(tree))
    rc, so, se, out = snap(tmp, tree)
    write(__import__("pathlib").Path(tree) / "marketing-growth" / "email" / "SOP-A.md",
          "### SOP A\n### SOP B\nedited body\n")
    rc, so, se = run("--verify", "--before", out, "--departments", tree)
    check(rc == 1 and "file changed" in so and "SOP-A.md" in so,
          "s4 changed file named: rc %d" % rc)


def test_s5_sop_sections_dropped(tmp):
    tree = os.path.join(tmp, "depts")
    make_tree(__import__("pathlib").Path(tree))
    rc, so, se, out = snap(tmp, tree)
    write(__import__("pathlib").Path(tree) / "marketing-growth" / "email" / "SOP-A.md",
          "### SOP A\nonly one section now\n")
    rc, so, se = run("--verify", "--before", out, "--departments", tree)
    check(rc == 1 and "SOP sections dropped" in so,
          "s5 dropped SOP section named: rc %d %r" % (rc, so.strip().splitlines()[-1]))


def test_s6_directory_removed(tmp):
    tree = os.path.join(tmp, "depts")
    make_tree(__import__("pathlib").Path(tree))
    rc, so, se, out = snap(tmp, tree)
    shutil.rmtree(os.path.join(tree, "marketing-growth", "ads"))
    rc, so, se = run("--verify", "--before", out, "--departments", tree)
    check(rc == 1 and "directory gone" in so,
          "s6 removed directory named: rc %d" % rc)


def test_s7_move_with_link(tmp):
    tree = os.path.join(tmp, "depts")
    make_tree(__import__("pathlib").Path(tree))
    rc, so, se, out = snap(tmp, tree)
    src = os.path.join(tree, "marketing-growth", "email", "SOP-A.md")
    dst = os.path.join(tree, "marketing-growth", "shared-sops", "SOP-A.md")
    os.makedirs(os.path.dirname(dst))
    os.rename(src, dst)
    os.symlink(os.path.relpath(dst, os.path.dirname(src)), src)
    rc, so, se = run("--verify", "--before", out, "--departments", tree)
    check(rc == 0 and "NO SHRINK" in so,
          "s7 a real move (link at the old path) is not a shrink: rc %d %r"
          % (rc, so.strip().splitlines()[-1]))


def test_s8_added_files(tmp):
    tree = os.path.join(tmp, "depts")
    make_tree(__import__("pathlib").Path(tree))
    rc, so, se, out = snap(tmp, tree)
    write(__import__("pathlib").Path(tree) / "marketing-growth" / "email" / "NEW.md",
          "### SOP NEW\nadded\n")
    rc, so, se = run("--verify", "--before", out, "--departments", tree)
    check(rc == 0 and "NO SHRINK" in so, "s8 growth is not a shrink: rc %d" % rc)


def test_s9_other_machine(tmp):
    tree = os.path.join(tmp, "depts")
    make_tree(__import__("pathlib").Path(tree))
    rc, so, se, out = snap(tmp, tree)
    data = json.loads(open(out).read())
    data["machine"] = "some-other-box"
    open(out, "w").write(json.dumps(data))
    rc, so, se = run("--verify", "--before", out, "--departments", tree)
    check(rc == 2 and "UNREAD" in so and "some-other-box" in so,
          "s9 another machine's snapshot refused: rc %d" % rc)


def test_s10_not_our_snapshot(tmp):
    tree = os.path.join(tmp, "depts")
    make_tree(__import__("pathlib").Path(tree))
    out = os.path.join(tmp, "alien.json")
    open(out, "w").write(json.dumps({"tool": "something-else", "trees": {}}))
    rc, so, se = run("--verify", "--before", out, "--departments", tree)
    check(rc == 2 and "UNREAD" in so, "s10 alien snapshot refused: rc %d" % rc)


def test_s11_no_tree(tmp):
    rc, so, se = run("--snapshot", "--out", os.path.join(tmp, "x.json"))
    check(rc == 2 and "UNREAD" in se, "s11 no tree given is UNREAD: rc %d" % rc)


def test_s12_runtime_file(tmp):
    tree = os.path.join(tmp, "depts")
    make_tree(__import__("pathlib").Path(tree))
    rc, so, se, out = snap(tmp, tree)
    mem = __import__("pathlib").Path(tree) / "sales-partnerships" / "partnerships" / "MEMORY.md"
    write(mem, "memory v1\nplus what the agent learned today\n")
    rc, so, se = run("--verify", "--before", out, "--departments", tree)
    check(rc == 0, "s12a a runtime file rewritten is not a shrink: rc %d" % rc)
    os.remove(str(mem))
    rc, so, se = run("--verify", "--before", out, "--departments", tree)
    check(rc == 1 and "file gone" in so, "s12b a runtime file deleted IS a shrink: rc %d" % rc)


def test_s13_read_only(tmp):
    tree = os.path.join(tmp, "depts")
    make_tree(__import__("pathlib").Path(tree))
    before = set()
    for root, dirs, files in os.walk(tree):
        for f in files:
            before.add(os.path.join(root, f))
    rc, so, se, out = snap(tmp, tree)
    run("--verify", "--before", out, "--departments", tree)
    after = set()
    for root, dirs, files in os.walk(tree):
        for f in files:
            after.add(os.path.join(root, f))
    check(before == after, "s13 the tool writes nothing into the tree")


def test_s14_dir_move_with_link(tmp):
    import pathlib
    tree = os.path.join(tmp, "depts")
    make_tree(pathlib.Path(tree))
    rc, so, se, out = snap(tmp, tree)
    src = os.path.join(tree, "marketing-growth", "email")
    dst = os.path.join(tree, "marketing-growth", "shared", "email")
    os.makedirs(os.path.dirname(dst))
    os.rename(src, dst)
    os.symlink(os.path.relpath(dst, os.path.dirname(src)), src)
    rc, so, se = run("--verify", "--before", out, "--departments", tree)
    check(rc == 0 and "NO SHRINK" in so,
          "s14 a real folder move (dir link at the old path) is not a shrink: "
          "rc %d %r" % (rc, so.strip().splitlines()[-1]))


def test_s15_unreadable_at_verify(tmp):
    import pathlib
    tree = os.path.join(tmp, "depts")
    make_tree(pathlib.Path(tree))
    rc, so, se, out = snap(tmp, tree)
    target = pathlib.Path(tree) / "marketing-growth" / "email" / "SOP-A.md"
    target.write_text("### SOP A\n### SOP B\nchanged\n", encoding="utf-8")
    os.chmod(str(target), 0)
    try:
        rc, so, se = run("--verify", "--before", out, "--departments", tree)
    finally:
        os.chmod(str(target), 0o644)
    check(rc == 2 and "UNREAD" in so,
          "s15 an unreadable changed file is UNREAD, never a pass: rc %d %r"
          % (rc, so.strip().splitlines()[-1]))


def test_s16_link_cycle(tmp):
    import pathlib
    tree = os.path.join(tmp, "depts")
    make_tree(pathlib.Path(tree))
    os.symlink(tree, os.path.join(tree, "marketing-growth", "loop"))
    rc, so, se, out = snap(tmp, tree)
    rc, so, se = run("--verify", "--before", out, "--departments", tree)
    check(rc == 0 and "NO SHRINK" in so,
          "s16 a link cycle terminates and passes unchanged: rc %d" % rc)


def main():
    tests = [test_s1_unchanged, test_s2_file_deleted, test_s3_identical_duplicate_deleted,
             test_s4_file_changed, test_s5_sop_sections_dropped, test_s6_directory_removed,
             test_s7_move_with_link, test_s8_added_files, test_s9_other_machine,
             test_s10_not_our_snapshot, test_s11_no_tree, test_s12_runtime_file,
             test_s13_read_only, test_s14_dir_move_with_link,
             test_s15_unreadable_at_verify, test_s16_link_cycle]
    with tempfile.TemporaryDirectory() as tmp:
        for test in tests:
            case = os.path.join(tmp, test.__name__)
            os.makedirs(case)
            try:
                test(case)
            except Exception as exc:  # noqa: BLE001
                check(False, "%s raised %r" % (test.__name__, exc))
    if FAILED:
        say("FAILED %d: %s" % (len(FAILED), "; ".join(FAILED)))
        return 1
    say("OK: %d tests" % len(tests))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
