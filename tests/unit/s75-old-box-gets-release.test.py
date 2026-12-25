#!/usr/bin/env python3
"""An older Skill 75 on a client box is replaced, and nothing of the client's is lost.

Trevor, 2026-12-25, on the boxes that already have an older Drama Studio: "yes it
should replace it". The real blocks of update-skills.sh run on scratch folders over
real old versions of the skill taken from git history. Nothing on this computer is
touched: scratch HOME, no network.

  python3 tests/unit/s75-old-box-gets-release.test.py [name of one test]

S75_INSTALLED_COPY=<folder>   also run over a copy of an installed Skill 75
REPO_UNDER_TEST=<checkout>    run the updater of another checkout (the red proof)
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent.parent
REPO = Path(os.environ.get("REPO_UNDER_TEST") or HERE)
NAME = "75-drama-song-ad-factory"
OLD_NOV = "9235cb2deb2840f2503adb7059670a060a320114"  # main on November 23, 2026: v2.9.208
OLD_DEC = "589cec5e1c38a71fbb26ffd47361cd7063f88a7b"  # main on December 14, 2026: v2.9.235
WORK = Path(tempfile.mkdtemp(prefix="s75-replace-"))
UPDATER = (REPO / "update-skills.sh").read_text(encoding="utf-8")


def between(begin, end, required=True):
    if begin not in UPDATER and not required:
        return ""
    a = UPDATER.index(begin)
    return UPDATER[a:UPDATER.index(end, a) + len(end)]


HARNESS = "\n".join([
    "set -euo pipefail",
    'oc_remove_tree_guarded() { rm -rf "$1"; echo REMOVED_TREE; }',
    'obs_set_status() { :; }',
    between("#=== BEGIN OPENCLAW-BACKUP-RETENTION-V1", "#=== END OPENCLAW-BACKUP-RETENTION-V1 ==="),
    between("# >>> SKILL-BOX-STATE-BEGIN", "# <<< SKILL-BOX-STATE-END"),
    "trap 'rc=$?; oc_skill_box_state_on_exit; exit $rc' EXIT",
    '_X11_PRESERVE_EXCLUDE=""; SKILL_DIR="$RELEASE/%s/"; SKILL_NAME="%s"' % (NAME, NAME),
    "@INJECT@",
    "for _once in 1; do",
    between("    # >>> X11-SWAP-RECOVER-BEGIN", "# <<< X11-SWAP-RECOVER-END", required=False),
    between("    # >>> X11-GATE-BEGIN", "# <<< X11-GATE-TAIL-END"),
    "done",
])


def make_release():
    """The files of this checkout, as the box downloads them."""
    out = WORK / "release"
    names = subprocess.run(["git", "-C", str(REPO), "ls-files", "-z", "--", NAME, "shared-utils",
                            "scripts/s75-shipped-files.txt", "scripts/s75-shipped-files.py",
                            "scripts/skill-content-hash.sh"],
                           check=True, stdout=subprocess.PIPE).stdout.decode().split("\0")
    for name in filter(None, names):
        if (REPO / name).is_file():
            (out / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO / name, out / name)
    return out


RELEASE = make_release()


def old_skill(ref, box):
    """Skill 75 as it shipped at `ref`, in the box's skills folder."""
    skills = box / "skills"
    skills.mkdir(parents=True)
    if ref.startswith("/"):
        shutil.copytree(ref, skills / NAME, symlinks=True)
    else:
        tar = subprocess.run(["git", "-C", str(HERE), "archive", ref, NAME], check=True, stdout=subprocess.PIPE).stdout
        subprocess.run(["tar", "-x", "-C", str(skills)], input=tar, check=True)
    return skills / NAME


def new_box():
    return Path(tempfile.mkdtemp(prefix="box-", dir=str(WORK)))


def update(box, inject="", release=RELEASE, **env):
    for d in ("home", "tmp"):
        (box / d).mkdir(exist_ok=True)
    keep = {k: v for k, v in os.environ.items() if not k.startswith(("S75_", "OC_", "OPENCLAW_"))}
    keep.update(HOME=str(box / "home"), TMPDIR=str(box / "tmp"), RELEASE=str(release),
                SKILLS_DIR=str(box / "skills"), LOG_FILE=str(box / "log"), **env)
    p = subprocess.run(["bash", "-c", HARNESS.replace("@INJECT@", inject)], env=keep, text=True,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    return p.returncode, p.stdout


def tree(root):
    """{path: bytes} of every file, ('link', target) of every link."""
    out = {}
    for base, dirs, files in os.walk(str(root)):
        for name in files + [d for d in dirs if os.path.islink(os.path.join(base, d))]:
            full = os.path.join(base, name)
            rel = os.path.relpath(full, str(root))
            out[rel] = ("link", os.readlink(full)) if os.path.islink(full) else Path(full).read_bytes()
    return out


def digest(root):
    """What the content check of this release says about Skill 75 under `root`."""
    env = {k: v for k, v in os.environ.items() if k != "OC_X11_PRESERVE_EXCLUDE"}
    out = subprocess.run(["bash", str(RELEASE / "scripts/skill-content-hash.sh"), str(root)], check=True,
                         env=env, text=True, stdout=subprocess.PIPE).stdout
    return next(line.split("|")[1] for line in out.splitlines() if line.startswith(NAME + "|"))


def leftovers(box):
    return [p.name for p in list(box.glob("oc-x11-stage.*")) + list((box / "tmp").glob("oc-*")) if p.is_dir()]


ADDED = {
    "client/logo.png": b"\x89PNG\r\n\x1a\n\x00\xffmade up",
    "client/settings.json": b'{"look": "gold"}',
    "characters/Ann \u00e9 \U0001F3B5.json": b'{"name": "Ann"}',
    "orders/order 1/brief.txt": b"a brief\n",
    "outputs/order-1/final.mp4": bytes(range(256)) * 400,
    "references/my-own-notes.md": b"mine, in a shipped folder\n",
    "scripts/core/my_helper.py": b"X = 1\n",
    ".checkpoint-pending": b"resume-stage:music\n",
    "scripts/core/state_store.py.part": b"half",
    "assets/face_landmarker.task": b"the face model",
    "back\\slash.txt": b"odd name",
    "scripts/core/__pycache__/notes.txt": b"beside Python's own files\n",
    ".wired-notes.txt": b"named almost like the updater's mark\n",
}


def client_changes(live, release_files):
    """Made-up additions and edits. -> (added {path: bytes}, edited {path: bytes})"""
    added, edited = dict(ADDED), {}
    shipped = tree(live)
    both = sorted(p for p in shipped if p in release_files and p.endswith((".json", ".md", ".py")))
    gone = sorted(p for p in shipped if p not in release_files and not p.startswith((".wired-", "assets/"))
                  and "__pycache__" not in p)
    for rel in ["SKILL.md", both[len(both) // 2]]:
        edited[rel] = shipped[rel] + b"\nthe client's own line\n"
    if gone:       # an edited file this release no longer ships: only the client has it now
        added[gone[0]] = shipped[gone[0]] + b"\nthe client's own line\n"
    copy = next(p for p in both if p not in edited)
    added["copy-of-a-shipped-file" + os.path.splitext(copy)[1]] = shipped[copy]
    for rel, body in list(added.items()) + list(edited.items()):
        (live / rel).parent.mkdir(parents=True, exist_ok=True)
        (live / rel).write_bytes(body)
    (live / "client/settings.json").chmod(0o600)
    os.symlink("client/logo.png", str(live / "logo-link"))
    (live / "inbox/new orders").mkdir(parents=True)        # an empty folder
    (live / ".wired-v0.0.1").write_bytes(b"")
    (live / "scripts/core/__pycache__/gone.cpython-311.pyc").write_bytes(b"old bytecode")
    return added, edited


def check_replaced(box, live, added, edited, before):
    now, release_files = tree(live), tree(RELEASE / NAME)
    for rel, body in release_files.items():
        assert now.get(rel) == body, "not the release's file: " + rel
    for rel, body in added.items():
        assert now.get(rel) == body, "a client file is lost or changed: " + rel
    for rel, body in edited.items():
        assert now.get(rel + ".x11-kept") == body, "a client edit is lost: " + rel
    assert now.get("logo-link") == ("link", "client/logo.png")
    assert (live / "client/settings.json").stat().st_mode & 0o777 == 0o600
    assert (live / "inbox/new orders").is_dir(), "a client's empty folder is lost"
    mine = set(added) | {r + ".x11-kept" for r in edited} | {"logo-link"}
    extra = set(now) - set(release_files) - mine
    assert not extra, "old shipped files stayed behind: %s" % sorted(extra)[:8]
    olds = sorted((box / "skills").glob(".%s.x11-old-*" % NAME))
    assert len(olds) == 1 and tree(olds[0]) == before, "the old folder is not whole"
    assert digest(box / "skills") == digest(RELEASE), "the content check would stop the roll"
    assert not leftovers(box), leftovers(box)


def pace_works(box):
    """The shared files land the way the update copies them; then the counter reads its pace."""
    subprocess.run(["cp", "-R", str(RELEASE / "shared-utils"), str(box / "skills")], check=True)
    out = subprocess.run([sys.executable, "-c", "import kie_counter; print(kie_counter.pace())"], text=True,
                         cwd=str(box / "skills/shared-utils"), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         env={"PATH": os.environ["PATH"], "HOME": str(box / "home")})
    assert out.returncode == 0 and out.stdout.strip() == "(20, 10.0)", out.stdout


def replaced(ref):
    box = new_box()
    live = old_skill(ref, box)
    added, edited = client_changes(live, tree(RELEASE / NAME))
    before = tree(live)
    was = (live / "skill-version.txt").read_text().strip()
    rc, out = update(box)
    assert rc == 0 and "swapped in the staged tree" in out, out[-1500:]
    assert (live / "skill-version.txt").read_bytes() == (RELEASE / NAME / "skill-version.txt").read_bytes()
    check_replaced(box, live, added, edited, before)
    pace_works(box)
    # The next roll of the same release: nothing piles up, nothing is lost.
    again = tree(live)
    rc, out = update(box)
    assert rc == 0 and tree(live) == again, out[-1500:]
    assert digest(box / "skills") == digest(RELEASE)
    print("    from %s to %s, %d client files" % (
        was, (live / "skill-version.txt").read_text().strip(), len(added) + len(edited)))


def test_the_version_before_november_24():
    replaced(OLD_NOV)


def test_the_version_of_mid_december():
    replaced(OLD_DEC)


def test_a_copy_of_an_installed_one():
    copy = os.environ.get("S75_INSTALLED_COPY")
    if not copy:
        print("    (not run: S75_INSTALLED_COPY is not set)")
        return
    replaced(os.path.abspath(copy))


def dec_box():
    box = new_box()
    live = old_skill(OLD_DEC, box)
    for rel, body in ADDED.items():
        (live / rel).parent.mkdir(parents=True, exist_ok=True)
        (live / rel).write_bytes(body)
    return box, live


def newer_release():
    """This release with one more version: a file changed, a file dropped."""
    out = Path(tempfile.mkdtemp(prefix="newer-", dir=str(WORK))) / "release"
    shutil.copytree(str(RELEASE), str(out), symlinks=True)
    (out / NAME / "skill-version.txt").write_text("v99.0.0\n")
    (out / NAME / "SKILL.md").write_bytes((out / NAME / "SKILL.md").read_bytes() + b"\nnewer\n")
    (out / NAME / "QC.md").unlink()
    return out


def fresh_install(box):
    """The copy step of install.sh, for Skill 75."""
    text = (REPO / "install.sh").read_text(encoding="utf-8")
    a = text.index('    mkdir -p "$SKILLS_DIR/$SKILL_NAME"\n\n    for ITEM in')
    step = text[a:text.index("    # >>> X11-GATE-RESTORE-BEGIN", a)]
    (box / "skills").mkdir()
    subprocess.run(["bash", "-euc", "_oc_prepare_overlay_links() { :; }\n" + step], check=True, env=dict(
        os.environ, SKILL_DIR="%s/%s/" % (RELEASE, NAME), SKILL_NAME=NAME, SKILLS_DIR=str(box / "skills")))
    return box / "skills" / NAME


def test_the_release_after_this_one_leaves_no_old_file_behind():
    """No list is regenerated for it: the box noted what it got, from the updater or from install.sh."""
    newer = newer_release()
    updated, live = dec_box()
    assert update(updated)[0] == 0
    installed = new_box()
    fresh_install(installed)
    for box in (updated, installed):
        live = box / "skills" / NAME
        for rel, body in ADDED.items():
            (live / rel).parent.mkdir(parents=True, exist_ok=True)
            (live / rel).write_bytes(body)
        rc, out = update(box, release=newer)
        assert rc == 0 and "swapped in the staged tree" in out, out[-1500:]
        now, want = tree(live), dict(tree(newer / NAME), **ADDED)
        assert now == want, sorted(k for k in set(now) | set(want) if now.get(k) != want.get(k))[:8]


def test_only_the_updaters_own_stage_folder_is_removed():
    recover = between("    # >>> X11-SWAP-RECOVER-BEGIN", "# <<< X11-SWAP-RECOVER-END")
    box = new_box()
    for name, files in (("oc-x11-stage.abcdef", ("mine.txt", NAME + "/order.txt")),
                        ("oc-x11-stage.ours01", (".made-by-update-skills", NAME + "/SKILL.md"))):
        for rel in files:
            (box / name / rel).parent.mkdir(parents=True, exist_ok=True)
            (box / name / rel).write_bytes(b"x")
    os.symlink("oc-x11-stage.ours01", str(box / "oc-x11-stage.linked"))
    (box / "skills dir").mkdir()
    theirs = tree(box / "oc-x11-stage.abcdef")
    for skills in (None, "/", "", str(box / "skills dir")):
        env = {"PATH": os.environ["PATH"], "SKILL_NAME": NAME}
        env.update({} if skills is None else {"SKILLS_DIR": skills})
        subprocess.run(["bash", "-c", "set -euo pipefail\n" + recover], env=env, cwd=str(box), check=True,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        assert tree(box / "oc-x11-stage.abcdef") == theirs, "a client's folder went, SKILLS_DIR=%r" % skills
        if skills in (None, "/", ""):
            assert (box / "oc-x11-stage.ours01").is_dir()
    assert not (box / "oc-x11-stage.ours01").exists(), "the updater's own left-over stayed"
    assert (box / "oc-x11-stage.linked").is_symlink()


def assert_held(box, live, before, said, inject="", **env):
    rc, out = update(box, inject, **env)
    assert rc == 0 and said in out and "Updated:" not in out, out[-1500:]
    assert tree(live) == before, "the held folder changed"
    assert not list((box / "skills").glob(".%s.x11-old-*" % NAME))
    assert not leftovers(box), leftovers(box)


def test_two_edits_of_one_file_both_stay():
    box, live = dec_box()
    (live / "SKILL.md").write_bytes(b"first edit")
    update(box)
    (live / "SKILL.md").write_bytes(b"second edit")
    rc, out = update(box)
    assert rc == 0, out
    kept = {b for r, b in tree(live).items() if r.startswith("SKILL.md.x11-kept")}
    assert kept == {b"first edit", b"second edit"}, kept


def test_cut_off_between_the_two_renames():
    """Killed after the old folder moved away: no stub is left, and the next roll finishes."""
    box, live = dec_box()
    before = tree(live)
    kill = 'mv() { command mv "$@" || return 1; [ "$1" != "$_x11_live" ] || exit 143; }'
    rc, out = update(box, kill)
    assert rc == 143, (rc, out[-800:])
    assert not live.exists(), "a stub folder would hide the client's files from the next roll"
    rc, out = update(box)
    assert rc == 0 and "cut off" in out, out[-1500:]
    now = tree(live)
    assert all(now.get(r) == b for r, b in ADDED.items())
    assert digest(box / "skills") == digest(RELEASE)
    assert tree(next((box / "skills").glob(".%s.x11-old-*" % NAME))) == before
    assert not list(box.glob("oc-x11-stage.*")), "the cut-off run's staged copy stayed"


def test_the_skills_own_python_environment_moves_across():
    box, live = dec_box()
    (live / ".venv-skill75/bin").mkdir(parents=True)
    os.symlink(sys.executable, str(live / ".venv-skill75/bin/python"))
    (live / ".venv-skill75/pyvenv.cfg").write_bytes(b"home = x\n")
    rc, out = update(box)
    assert rc == 0 and "swapped in" in out, out[-1500:]
    assert os.readlink(str(live / ".venv-skill75/bin/python")) == sys.executable
    assert (live / ".venv-skill75/pyvenv.cfg").read_bytes() == b"home = x\n"
    assert digest(box / "skills") == digest(RELEASE)


def test_held_only_when_the_inventory_cannot_be_taken():
    if os.geteuid() != 0:       # root reads everything
        for name, mode in (("", 0o000), ("orders", 0o000), ("client/logo.png", 0o000)):
            box, live = dec_box()
            before = tree(live)
            old = (live / name).stat().st_mode
            (live / name).chmod(mode)
            rc, out = update(box)
            (live / name).chmod(old)
            assert rc == 0 and "HOLD" in out and "unreadable" in out, out[-1500:]
            assert tree(live) == before and not leftovers(box)
    box, live = dec_box()
    os.symlink("/etc/hosts", str(live / "outside"))
    assert_held(box, live, tree(live), "link escape")
    box, live = dec_box()
    live.rename(box / "elsewhere")
    os.symlink(str(box / "elsewhere"), str(live))
    assert_held(box, live, tree(live), "the skill folder itself is a link")
    assert live.is_symlink()
    box, live = dec_box()
    (live / "tab\there.txt").write_bytes(b"x")
    assert_held(box, live, tree(live), "a tab or a line break")
    box, live = dec_box()
    before = tree(live)
    os.mkfifo(str(live / "pipe"))
    rc, out = update(box)
    os.unlink(str(live / "pipe"))
    assert rc == 0 and "not a plain file" in out and tree(live) == before, out[-1500:]


def test_held_when_a_copy_fails():
    for where in ("oc-x11-keep", "oc-x11-stage"):       # no room for the copies
        box, live = dec_box()
        full = 'cp() { case "${!#}" in *%s*) return 1 ;; esac; command cp "$@"; }' % where
        assert_held(box, live, tree(live), "left untouched this roll", full)


def test_held_when_a_job_writes_during_the_staging():
    box, live = dec_box()
    before = tree(live)
    job = 'cp() { command cp "$@" || return 1; case "${!#}" in *oc-x11-stage*) echo late > "$_x11_live/late.txt" ;; esac; }'
    assert_held(box, live, dict(before, **{"late.txt": b"late\n"}), "changed while it was being staged", job)
    rc, out = update(box)
    assert rc == 0 and (live / "late.txt").read_bytes() == b"late\n", out[-800:]


def test_held_when_a_job_writes_during_the_note():
    """The note step hashes the release; a write into the live folder then must not slip past the swap."""
    box, live = dec_box()
    before = tree(live)
    job = ('python3() { command python3 "$@"; _py=$?; '
           'case "$*" in *s75-shipped-files.py*--note*) echo late > "$_x11_live/late-during-note.txt" ;; esac; '
           'return $_py; }')
    assert_held(box, live, dict(before, **{"late-during-note.txt": b"late\n"}),
                "changed while it was being staged", job)
    rc, out = update(box)
    assert rc == 0 and (live / "late-during-note.txt").read_bytes() == b"late\n", out[-800:]


def test_a_dash_leading_client_folder_lands():
    """A client folder whose first name starts with a dash must not hold Skill 75 for ever."""
    box = new_box()
    live = old_skill(OLD_DEC, box)
    dash = {"-dir/file.txt": b"a dash folder\n", "-dir/sub/deep.txt": b"deep\n", "-n.txt": b"top file\n"}
    for rel, body in dash.items():
        (live / rel).parent.mkdir(parents=True, exist_ok=True)
        (live / rel).write_bytes(body)
    before = tree(live)
    rc, out = update(box)
    assert rc == 0 and "swapped in the staged tree" in out, out[-1500:]
    now = tree(live)
    for rel, body in dash.items():
        assert now.get(rel) == body, "a dash-leading client path is lost: " + rel
    assert (live / "skill-version.txt").read_bytes() == (RELEASE / NAME / "skill-version.txt").read_bytes()
    assert tree(next((box / "skills").glob(".%s.x11-old-*" % NAME))) == before
    assert digest(box / "skills") == digest(RELEASE)
    assert not leftovers(box), leftovers(box)


def test_a_broken_manifest_and_refuse_mode_still_hold():
    box, live = dec_box()
    rec = box / "records"
    rec.mkdir()
    (rec / "reviewed-manifest.json").write_text("{not json")
    assert_held(box, live, tree(live), "HOLD", S75_X11_RECORDS_DIR=str(rec))
    (rec / "reviewed-manifest.json").unlink()
    assert_held(box, live, tree(live), "refuse mode", S75_X11_RECORDS_DIR=str(rec), S75_X11_GATE_MODE="refuse")


def test_a_reviewed_manifest_works_as_before():
    """With a manifest every old file is protected, unedited ones too: the list is not asked."""
    box, live = dec_box()
    before = {r: b for r, b in tree(live).items() if "__pycache__" not in r}     # never looked into, as before
    rec = box / "records"
    rec.mkdir()
    (rec / "reviewed-manifest.json").write_text(json.dumps({"files": []}))
    rc, out = update(box, S75_X11_RECORDS_DIR=str(rec))
    assert rc == 0, out[-1500:]
    now, release_files = tree(live), tree(RELEASE / NAME)
    for rel, body in before.items():
        assert now.get(rel) == body or now.get(rel + ".x11-kept") == body, rel
    assert any(r not in release_files and r not in ADDED and not r.endswith(".x11-kept") for r in now)


def test_a_long_list_of_client_files_passes_the_content_check():
    """3000 names are more than one environment value may hold on Linux."""
    box = new_box()
    skill = box / "skills" / NAME
    skill.mkdir(parents=True)
    names = ["orders/%04d-%s.json" % (i, "x" * 60) for i in range(3000)]
    (skill / "orders").mkdir()
    for n in names:
        (skill / n).write_bytes(b"{}")
    (box / "skills" / ("." + NAME + ".x11-client-files")).write_text("\n".join(names) + "\n")
    assert digest(box / "skills") == "empty"
    (skill / "SKILL.md").write_bytes(b"x")
    assert digest(box / "skills") != "empty"


def test_the_list_of_shipped_files_is_whole():
    p = subprocess.run([sys.executable, str(REPO / "scripts/s75-shipped-files.py"), "--check"], text=True,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    assert p.returncode == 0, p.stdout
    # and it knows the old versions used above, by path AND bytes
    listed = set((REPO / "scripts/s75-shipped-files.txt").read_text().split())
    for rel, body in tree(old_skill(OLD_NOV, new_box())).items():
        for path, want in ((rel, True), ("client/" + rel, False)):
            key = path.encode() + b"\n" + hashlib.sha256(body).hexdigest().encode()
            assert (hashlib.sha256(key).hexdigest()[:32] in listed) is want, path


if __name__ == "__main__":
    only, fails = sys.argv[1:], 0
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and (not only or n in only)]
    try:
        for name, fn in tests:
            try:
                fn()
                print("PASS", name, flush=True)
            except Exception as exc:  # noqa: BLE001
                fails += 1
                print("FAIL", name, type(exc).__name__, str(exc)[-1500:], flush=True)
    finally:
        shutil.rmtree(str(WORK), ignore_errors=True)
    print("S75_OLD_BOX tests=%d failures=%d" % (len(tests), fails))
    sys.exit(1 if fails or not tests else 0)
