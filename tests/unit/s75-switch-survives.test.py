#!/usr/bin/env python3
"""Skill 75's engine switch survives an update and a reinstall.

FIX 22, lists/drama.md line 4. 75-drama-song-ad-factory/references/engine-settings.json is the
operator's engine switch: the release ships it true (Trevor's 7:39 PM order, 2026-12-28), and the
operator may turn it off on the box.
Before the repair:
  - install.sh copied the release over the installed folder, so a reinstall turned the switch
    back off ("engine_enabled": false);
  - update-skills.sh's staged swap treated the box copy as an edited shipped file and landed it
    BESIDE the release's file as engine-settings.json.x11-kept, so the switch read false;
  - scripts/skill-content-hash.sh excluded no settings state, so a box copy differing from the
    shipped default would fail the A2.5/A3 content gate and abort the roll.

What this runs (real blocks of install.sh / update-skills.sh / scripts/skill-content-hash.sh,
cut verbatim by anchors; scratch folders only, no network, no box):
  1. install: a box whose settings file says engine_enabled true still says true after
     install.sh's Step 5 copy, byte-identical, with no .x11-kept shadow.
  2. update: the real update-skills.sh swap keeps engine_enabled true (box bytes stand, the
     release default is not put back over it).
  3. content hash: a legal box settings document (true) digests the same as the release; a
     corrupted one stays in scope and changes the digest.
  4. controls: a box with no settings file gets the shipped default on install; a box whose other
     shipped file was edited still lands .x11-kept on update.

  python3 tests/unit/s75-switch-survives.test.py
  REPO_UNDER_TEST=<folder>   run the code of another checkout
"""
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
SETTINGS = "references/engine-settings.json"
ON = '{"engine_enabled": true}\n'
OFF = '{"engine_enabled": false}\n'
WORK = Path(tempfile.mkdtemp(prefix="s75-switch-"))
UPDATER = (REPO / "update-skills.sh").read_text(encoding="utf-8")
INSTALLER = (REPO / "install.sh").read_text(encoding="utf-8")


def between(text, begin, end, required=True):
    if begin not in text:
        if required:
            raise AssertionError("anchor missing: " + begin)
        return ""
    a = text.index(begin)
    return text[a:text.index(end, a) + len(end)]


def make_release():
    """The release as a box downloads it, with the helper scripts beside the skill folder."""
    out = WORK / "release"
    shutil.copytree(REPO / NAME, out / NAME, symlinks=True)
    (out / "scripts").mkdir()
    for f in ("s75-shipped-files.py", "s75-shipped-files.txt", "skill-content-hash.sh"):
        shutil.copy2(REPO / "scripts" / f, out / "scripts" / f)
    return out


RELEASE = make_release()

UPDATE_HARNESS = "\n".join([
    "set -euo pipefail",
    'oc_remove_tree_guarded() { rm -rf "$1"; echo REMOVED_TREE; }',
    'obs_set_status() { :; }',
    between(UPDATER, "#=== BEGIN OPENCLAW-BACKUP-RETENTION-V1", "#=== END OPENCLAW-BACKUP-RETENTION-V1 ==="),
    between(UPDATER, "# >>> SKILL-BOX-STATE-BEGIN", "# <<< SKILL-BOX-STATE-END"),
    "trap 'rc=$?; oc_skill_box_state_on_exit; exit $rc' EXIT",
    '_X11_PRESERVE_EXCLUDE=""; SKILL_DIR="$RELEASE/%s/"; SKILL_NAME="%s"' % (NAME, NAME),
    "for _once in 1; do",
    between(UPDATER, "    # >>> X11-SWAP-RECOVER-BEGIN", "# <<< X11-SWAP-RECOVER-END", required=False),
    between(UPDATER, "    # >>> X11-GATE-BEGIN", "# <<< X11-GATE-TAIL-END"),
    "done",
])


def new_box():
    box = Path(tempfile.mkdtemp(prefix="box-", dir=str(WORK)))
    (box / "skills" / NAME).parent.mkdir(parents=True)
    shutil.copytree(RELEASE / NAME, box / "skills" / NAME, symlinks=True)
    return box


def update(box):
    for d in ("home", "tmp"):
        (box / d).mkdir(exist_ok=True)
    keep = {k: v for k, v in os.environ.items() if not k.startswith(("S75_", "OC_", "OPENCLAW_"))}
    keep.update(HOME=str(box / "home"), TMPDIR=str(box / "tmp"), RELEASE=str(RELEASE),
                SKILLS_DIR=str(box / "skills"), LOG_FILE=str(box / "log"))
    p = subprocess.run(["bash", "-c", UPDATE_HARNESS], env=keep, text=True,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    assert p.returncode == 0, p.stdout[-1500:]
    assert "swapped in the staged tree" in p.stdout, p.stdout[-1500:]
    return p.stdout


def install(box):
    step = between(INSTALLER, "    # >>> S75-SWITCH-BEGIN", "    # <<< S75-SWITCH-RESTORE-END")
    env = dict(os.environ, SKILL_DIR="%s/%s/" % (RELEASE, NAME), SKILL_NAME=NAME,
               SKILLS_DIR=str(box / "skills"))
    script = (
        "_oc_prepare_overlay_links() { :; }\n"
        "note() { :; }\n"
        "warn() { echo \"WARN: $*\" >&2; }\n"
        + step
    )
    p = subprocess.run(["bash", "-euc", script], capture_output=True, text=True, env=env)
    assert p.returncode == 0, p.stdout + p.stderr
    return p


def digest_of(root):
    """The content digest of the Skill 75 tree under `root` (the A2.5/A3 instrument)."""
    out = subprocess.run(["bash", str(RELEASE / "scripts/skill-content-hash.sh"), str(root)],
                         check=True, text=True, stdout=subprocess.PIPE).stdout
    return next(line.split("|")[1] for line in out.splitlines() if line.startswith(NAME + "|"))


def test_install_keeps_the_switch_on():
    box = new_box()
    box.joinpath("skills", NAME, SETTINGS).write_text(ON)
    install(box)
    after = box.joinpath("skills", NAME, SETTINGS).read_bytes()
    assert after == ON.encode(), after
    assert not box.joinpath("skills", NAME, SETTINGS + ".x11-kept").exists()


def test_update_keeps_the_switch_on():
    box = new_box()
    box.joinpath("skills", NAME, SETTINGS).write_text(ON)
    out = update(box)
    live = box / "skills" / NAME
    assert (live / SETTINGS).read_bytes() == ON.encode(), (live / SETTINGS).read_bytes()
    assert not (live / (SETTINGS + ".x11-kept")).exists(), out[-1000:]

def test_install_keeps_the_switch_off():
    box = new_box()
    box.joinpath("skills", NAME, SETTINGS).write_text(OFF)
    install(box)
    after = box.joinpath("skills", NAME, SETTINGS).read_bytes()
    assert after == OFF.encode(), after
    assert not box.joinpath("skills", NAME, SETTINGS + ".x11-kept").exists()

def test_update_keeps_the_switch_off():
    box = new_box()
    box.joinpath("skills", NAME, SETTINGS).write_text(OFF)
    out = update(box)
    live = box / "skills" / NAME
    assert (live / SETTINGS).read_bytes() == OFF.encode(), (live / SETTINGS).read_bytes()
    assert not (live / (SETTINGS + ".x11-kept")).exists(), out[-1000:]


def test_fresh_install_gets_the_shipped_default():
    box = new_box()
    box.joinpath("skills", NAME, SETTINGS).unlink()
    install(box)
    assert box.joinpath("skills", NAME, SETTINGS).read_bytes() == (RELEASE / NAME / SETTINGS).read_bytes()
    assert json.loads((RELEASE / NAME / SETTINGS).read_text(encoding="utf-8"))["engine_enabled"] is True


def test_other_edited_shipped_file_still_lands_kept():
    box = new_box()
    other = "SKILL.md"
    body = b"client edit\n"
    box.joinpath("skills", NAME, other).write_bytes(body)
    update(box)
    live = box / "skills" / NAME
    assert (live / other).read_bytes() == (RELEASE / NAME / other).read_bytes()
    assert (live / (other + ".x11-kept")).read_bytes() == body


def test_content_hash_excludes_a_legal_settings_box_copy():
    release_root = WORK / "hash-release"
    box_root = WORK / "hash-box"
    shutil.copytree(RELEASE / NAME, release_root / NAME, symlinks=True)
    shutil.copytree(RELEASE / NAME, box_root / NAME, symlinks=True)
    assert (box_root / NAME / SETTINGS).read_bytes() == (release_root / NAME / SETTINGS).read_bytes()
    (box_root / NAME / SETTINGS).write_text(ON)
    assert digest_of(release_root) == digest_of(box_root), "a legal box copy changed the digest"
    (box_root / NAME / SETTINGS).write_text("{broken")
    assert digest_of(release_root) != digest_of(box_root), "a corrupted settings file stayed out of scope"
    (box_root / NAME / SETTINGS).write_text('{"engine_enabled": "yes"}')
    assert digest_of(release_root) != digest_of(box_root), "a wrong-typed settings file stayed out of scope"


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
    print("S75_SWITCH_SURVIVES tests=%d failures=%d" % (len(tests), fails))
    sys.exit(1 if fails or not tests else 0)
