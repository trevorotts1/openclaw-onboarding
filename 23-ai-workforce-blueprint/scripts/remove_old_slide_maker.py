#!/usr/bin/env python3
"""remove_old_slide_maker.py: take the retired slide maker's own files off a box.

Pull request 5110 deleted the old slide maker from this repo. The department
mirror (refresh-dept-scripts.py) and install.sh only add and overwrite, so a box
updated in place kept the old files, and the watchdog and the poller still use
them when they are there.

A file is removed only when ALL of this is true:
  1. its path is in old-slide-maker-files.json (made from git history; see --write-list);
  2. the new release's scripts are already in that folder, byte for byte;
  3. it really sits inside that folder (nothing is reached through a link that leaves it);
  4. its bytes are a version this repo shipped. A link is judged by its own text, never followed.
Anything else stays; a listed file with other contents is named, because a person may have
edited it. Folders are never removed. While an old slide maker process is seen using this folder
(or cannot be told apart from one), everything stays.

reconcile-orphan-library-files.py is not used for this: it reports only by default, knows
only .md files, and by design cannot reach a department folder.

  remove_old_slide_maker.py [--workspace DIR] [--skill-dir DIR ...]
  remove_old_slide_maker.py --write-list | --check-list     (inside a full git checkout)

Exit 0 for every box result (this never fails an update); 1 when --check-list finds a difference.
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True

LIST = HERE / "old-slide-maker-files.json"
SCRIPTS = "templates/role-library/presentations/scripts"
# The department move left a link here for every script.
OLD_LINKS = "department-groups/creative-media/23-ai-workforce-blueprint/" + SCRIPTS
LAST_SHIPPED = "f975183ff90f7ad0e4e83ab928d43bbef3b51c79"
DELETED_IN = "f8102a7343930efdc171adadc4725d5983159cb6"


def say(text):
    print("  [old-slides] " + text)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def _inside(path, folder):
    """Compared as files, not text: on a Mac Presentations and presentations are one folder."""
    path = os.path.realpath(path)
    while not (os.path.exists(path) and os.path.samefile(path, folder)):
        if path == os.path.dirname(path):
            return False
        path = os.path.dirname(path)
    return True


# ── is the old slide maker running from this folder? ─────────────────────────

def _processes():
    if os.path.isdir("/proc/self"):
        for pid in filter(str.isdigit, os.listdir("/proc")):
            try:
                raw = Path("/proc", pid, "cmdline").read_bytes()
            except OSError:
                continue
            yield pid, raw.replace(b"\0", b" ").decode("utf-8", "replace").strip()
        return
    out = subprocess.run(["ps", "-axww", "-o", "pid=,command="], check=True,
                         capture_output=True, timeout=30).stdout.decode("utf-8", "replace")
    for line in out.splitlines():
        pid, _, command = line.strip().partition(" ")
        yield pid, command


def _cwd(pid):
    try:
        return os.readlink("/proc/%s/cwd" % pid)
    except OSError:
        pass
    try:
        out = subprocess.run(["lsof", "-a", "-p", pid, "-d", "cwd", "-Fn"],
                             capture_output=True, timeout=30).stdout.decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError):
        return ""
    return next((line[1:] for line in out.splitlines() if line.startswith("n/")), "")


def _environ(pid):
    """A process's environment, or None when it cannot be read."""
    if os.path.isdir("/proc/self"):
        try:
            raw = Path("/proc", pid, "environ").read_bytes()
            return dict(kv.split("=", 1) for kv in raw.decode("utf-8", "replace").split("\0") if "=" in kv)
        except OSError:
            return None
    try:
        out = subprocess.run(["ps", "eww", "-p", pid, "-o", "command="],
                             capture_output=True, timeout=30).stdout.decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError):
        return None
    # ps prints the command, then the raw environment; a value with spaces runs to the next NAME=.
    env = dict(re.findall(r"(?:^|\s)([A-Za-z_][A-Za-z0-9_]*)=(.*?)(?=\s+[A-Za-z_][A-Za-z0-9_]*=|\s*$)", out))
    return env or None


def _module_from_folder(pid, folder):
    """Could a `python -m presentation_job...` process be using this folder's copy? Doubt counts as yes."""
    cwd = _cwd(pid)
    if not cwd:
        return True
    if _inside(cwd, folder):
        return True
    env = _environ(pid)
    if env is None:
        return True
    for entry in [cwd] + (env.get("PYTHONPATH") or "").split(os.pathsep):
        if not entry:
            continue
        if not os.path.isabs(entry):
            entry = os.path.join(cwd, entry)
        package = os.path.join(entry, "presentation_job")
        if os.path.isdir(package):
            return _inside(package, folder)  # Python imports the first presentation_job it finds
    return True  # not on a path we can see: cannot prove it is another copy


def _linked_engine(pid, command, folder, engine):
    """A python process whose script path, through a link, is this folder's old engine."""
    names = {os.path.basename(e) for e in engine}
    cwd = None
    for word in re.finditer(r"(?<!\S)\S", command):
        if "python" not in command[:word.start()].lower():
            continue
        tail = command[word.start():]
        for end in [m.start() for m in re.finditer(r"\s", tail)] + [len(tail)]:
            if cwd is None:
                cwd = _cwd(pid)
            path = os.path.join(cwd, tail[:end])
            if not os.path.isfile(path):
                continue
            real = os.path.realpath(path)
            if os.path.basename(real) not in names:
                continue
            mine = os.path.join(folder, os.path.basename(real))
            if os.path.exists(mine) and os.path.samefile(real, mine):
                return True
    return False


def running_from(folder, listed):
    """The pid of an old slide maker process using this folder, or None. Doubt counts as running."""
    engine = [rel for rel in listed if not rel.startswith("tests/")]
    modules = [rel[len("presentation_job/"):-len(".py")] for rel in engine if "/" in rel]
    script = re.compile(r"(?:^|(?<=[\s/]))(%s)(?=\s|$)" % "|".join(map(re.escape, engine)))
    module = re.compile(r"(?i:python)\S*\s(?:.*\s)?-m\s+presentation_job(?:\.(?:%s))?(?=\s|$)" % "|".join(modules))
    for pid, command in _processes():
        found = script.search(command)
        if not found or "python" not in command[:found.start()].lower():
            if module.search(command) and _module_from_folder(pid, folder):
                return pid
            if _linked_engine(pid, command, folder, engine):
                return pid
            continue
        # ps does not quote, and folders have spaces: try every word start as the path's start.
        cwd, resolved = _cwd(pid), False
        for word in re.finditer(r"(?<!\S)\S", command[:found.end()]):
            path = os.path.join(cwd, command[word.start():found.end()])
            if os.path.exists(path):
                resolved = True
                mine = os.path.join(folder, found.group(1))
                if _inside(path, folder) or (os.path.exists(mine) and os.path.samefile(path, mine)):
                    return pid
        if not resolved:
            return pid
    return None


# ── removal ──────────────────────────────────────────────────────────────────

def clean(folder, home, listed, links):
    """Remove the listed files from one scripts folder of the install at `home`."""
    folder, removed = Path(folder), 0
    if not _inside(folder, home):
        say("left alone: %s is a link that leaves %s" % (folder, home))
        return
    for rel in sorted(listed):
        path = folder / rel
        if not os.path.lexists(path):
            continue
        if not _inside(path.parent, folder):
            say("kept %s: it is reached through a link that leaves the folder" % path)
            continue
        try:
            if path.is_symlink():
                shipped = sha256(os.readlink(path).encode()) in links.get(rel, ())
            else:
                shipped = path.is_file() and sha256(path.read_bytes()) in listed[rel]
            if not shipped:
                say("kept %s: it matches no version we shipped, so a person may have changed it" % path)
                continue
            path.unlink()
            removed += 1
        except OSError as exc:
            say("could not remove %s (%s); the next update tries again" % (path, exc))
    if removed:
        say("removed %d old slide maker file(s) from %s" % (removed, folder))


def _load_crw():
    """create_role_workspaces from this skill folder, or None (named in one line) when it cannot load."""
    try:
        import create_role_workspaces
    except Exception as exc:
        say("nothing done: create_role_workspaces cannot load (%s); the next update tries again" % exc)
        return None
    return create_role_workspaces


def clean_install(home, folders, release, listed, links):
    """`folders[0]` holds the real scripts; the others hold links to them."""
    crw = _load_crw()
    if crw is None:
        return
    if not any(os.path.lexists(Path(f, rel)) for f in folders for rel in listed):
        return
    if not (release / "runner" / "scheduled.py").is_file() or \
            ((release / "presentation_job.py").exists() and not os.path.samefile(release, folders[0])):
        say("left alone: this release does not carry the new slide maker on its own")
        return
    problems = crw.verify_scripts_materialization(release, folders[0])
    if problems:
        say("left alone: %d new slide maker file(s) are not in place yet in %s (first: %s)"
            % (len(problems), folders[0], problems[0]["path"]))
        return
    try:
        pid = running_from(folders[0], listed)
    except (OSError, subprocess.SubprocessError) as exc:
        say("left alone: could not see which programs are running (%s)" % exc)
        return
    if pid:
        say("left alone: the old slide maker is still running from %s (process %s); "
            "the next update removes its files" % (folders[0], pid))
        return
    for folder in folders:
        if os.path.isdir(folder):
            clean(folder, home, listed, links)


# ── the list, from git history ───────────────────────────────────────────────

def build_list():
    repo = HERE.parent.parent

    def git(*args, **kw):
        return subprocess.run(["git", "-C", str(repo)] + list(args), check=True,
                              stdout=subprocess.PIPE, **kw).stdout

    root = "23-ai-workforce-blueprint/"
    gone = git("diff", "--no-renames", "--diff-filter=D", "--name-only", LAST_SHIPPED, DELETED_IN,
               "--", root + SCRIPTS, root + OLD_LINKS).decode().split("\n")
    gone = [p for p in gone if p]
    # -m: a version made only while merging counts too.
    raw = git("log", "--full-history", "-m", "--no-renames", "--raw", "--no-abbrev",
              "--pretty=format:", LAST_SHIPPED, "--", *gone).decode()
    blobs = {}
    for line in raw.splitlines():
        if line.startswith(":"):
            meta, _, path = line.partition("\t")
            _, mode, _, blob, _ = meta.split()
            if mode != "000000":
                blobs.setdefault((path, mode == "120000"), set()).add(blob)
    out = {"files": {}, "links": {}}
    for (path, is_link), ids in blobs.items():
        rel = path.split("/presentations/scripts/", 1)[1]
        shas = {sha256(git("cat-file", "blob", i)) for i in ids}
        kind = out["links" if is_link else "files"]
        kind[rel] = sorted(shas.union(kind.get(rel, ())))
    return {"what": "Every version this repo shipped of each old slide maker file that pull request "
                    "5110 deleted. Made by remove_old_slide_maker.py --write-list; do not edit by hand.",
            "last_shipped": LAST_SHIPPED, "deleted_in": DELETED_IN,
            "files": dict(sorted(out["files"].items())), "links": dict(sorted(out["links"].items()))}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Remove the retired slide maker's own files from a box.")
    ap.add_argument("--workspace", help="workspace whose departments/ holds the Presentations department")
    ap.add_argument("--skill-dir", action="append", default=[], help="an installed Skill 23 folder")
    ap.add_argument("--write-list", action="store_true")
    ap.add_argument("--check-list", action="store_true")
    args = ap.parse_args(argv)

    if args.write_list or args.check_list:
        text = json.dumps(build_list(), indent=1) + "\n"
        if args.write_list:
            LIST.write_text(text, encoding="utf-8")
        elif LIST.read_text(encoding="utf-8") != text:
            print("old-slide-maker-files.json does not match git history; run --write-list", file=sys.stderr)
            return 1
        return 0

    try:
        data = json.loads(LIST.read_text(encoding="utf-8"))
        listed, links = data["files"], data["links"]
    except (OSError, ValueError, KeyError) as exc:
        say("nothing done: the list of shipped files cannot be read (%s)" % exc)
        return 0

    release = HERE.parent / SCRIPTS
    # Skill folders first: a department is only cleaned against a release folder that is clean itself.
    for skill in map(Path, args.skill_dir):
        if (skill / SCRIPTS).is_dir():
            clean_install(skill, [skill / SCRIPTS, skill / OLD_LINKS], release, listed, links)
    if args.workspace:
        crw = _load_crw()
        if crw is not None:
            dept = crw.resolve_dept_dir(Path(args.workspace) / "departments", "presentations")
            if dept and (dept / "scripts").is_dir():
                clean_install(dept, [dept / "scripts"], release, listed, links)
    return 0


if __name__ == "__main__":
    sys.exit(main())
