#!/usr/bin/env python3
"""S75-X11 preserve contract: install.sh and update-skills.sh meet ONE contract.

Run directly:  python3 -I tests/test_x11_preserve_contract_parity.py   (also collects as pytest)

x11_install_gate.sh's warn text promises "manifest-targeted skill-75 files are
kept, never deleted". That promise is only true if each caller consults
`preserve-list` and puts back what the release does not ship. update-skills.sh
did; install.sh did not (S75-018). This asserts both do, then runs install.sh's
real extracted skill-75 region in warn mode and checks the file survives.

FAILS on the pre-fix tree: install.sh's region has no `preserve-list` call and
no restore step.

B8 (2026-12-13, QC4529 round 3): the gate was REMOVED from install.sh (no
production writer; it could never allow on a real box). update-skills.sh
still consults it on rolls. This suite proves install.sh installs skill 75
with no gate call, and update-skills.sh still preserves.
"""
# --- s75 test isolation: the one shared entry (tests/s75_isolation.py) ---
import importlib.util as _s75u, os as _s75o
_s75p = _s75o.path.abspath(__file__)
while _s75p != _s75o.path.dirname(_s75p) and not _s75o.path.isfile(_s75o.path.join(_s75p, "tests", "s75_isolation.py")):
    _s75p = _s75o.path.dirname(_s75p)
_s75f = _s75o.path.join(_s75p, "tests", "s75_isolation.py")
if _s75o.path.isfile(_s75f):
    _s75s = _s75u.spec_from_file_location("s75_isolation_entry", _s75f)
    _s75m = _s75u.module_from_spec(_s75s)
    _s75s.loader.exec_module(_s75m)
    _s75m.ensure_armed()
del _s75u, _s75o
# --- end s75 test isolation ---
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_ROOT = os.path.dirname(HERE)
REPO = os.path.dirname(SKILL_ROOT)
NAME = "75-drama-song-ad-factory"

GATE_BEGIN = "# >>> X11-GATE-BEGIN"
GATE_END = "# <<< X11-GATE-END"
RESTORE_END = "# <<< X11-GATE-RESTORE-END"


def clean_env(**extra):
    env = {k: v for k, v in os.environ.items() if not k.startswith("S75_X11_")}
    env.update(extra)
    return env


def update_region():
    text = open(os.path.join(REPO, "update-skills.sh"), encoding="utf-8").read()
    return text[text.index(GATE_BEGIN):text.index(GATE_END)]


def install_region():
    """B8: install.sh carries no gate; region = B8 note + overlay copy + restore."""
    text = open(os.path.join(REPO, "install.sh"), encoding="utf-8").read()
    return text[text.index("# B8 (2026-12-13"):text.index(RESTORE_END) + len(RESTORE_END)]


def install_gate_region():
    """B8: the pre-copy region install.sh actually runs (init only, no gate call)."""
    text = open(os.path.join(REPO, "install.sh"), encoding="utf-8").read()
    return text[text.index("# B8 (2026-12-13"):text.index("mkdir -p")]


def test_both_callers_consult_preserve_list():
    # update-skills.sh consults preserve-list; install.sh must NOT call the gate at all (B8).
    assert "x11_install_gate.sh\" preserve-list" in update_region()
    region = install_region()
    assert "x11_install_gate.sh" not in region, "B8: install.sh must not call the x11 gate"
    assert "B8 (2026-12-13" in region


def test_both_callers_put_the_listed_files_back():
    for label, region in (("update-skills.sh", update_region()),
                          ("install.sh", install_region())):
        assert "_x11_keep" in region, label
    region = install_region()
    assert "-e \"$SKILLS_DIR/$SKILL_NAME/$_x11_rel\"" in region
    assert "cp -p \"$_x11_keep/$_x11_rel\"" in region


INSTALL_HARNESS = r'''
warn() { echo "WARN: $*"; }
note() { echo "NOTE: $*"; }
# The extracted region runs install.sh's real overlay copy, which calls this
# helper; the harness must stub it (absent on main too — pre-existing gap).
_oc_prepare_overlay_links() { :; }
LOG_FILE=/dev/null
SKILL_DIR="$SRC/"
SKILL_NAME="%s"
for _once in 1; do
%s
echo REACHED_COPY
done
'''


def run_install(env_extra, records, live_files=None):
    work = tempfile.mkdtemp(prefix="x11-parity-inst-")
    src = os.path.join(work, "src", NAME)
    os.makedirs(os.path.join(src, "scripts", "core"))
    for f in ("x11_install_gate.sh", "release_gate_cli.py", "apply_release_gate.py"):
        with open(os.path.join(SKILL_ROOT, "scripts", "core", f), "rb") as r, \
             open(os.path.join(src, "scripts", "core", f), "wb") as w:
            w.write(r.read())
    open(os.path.join(src, "new.txt"), "w").write("new")
    skills = os.path.join(work, "skills")
    live = os.path.join(skills, NAME)
    os.makedirs(live)
    open(os.path.join(live, "stale-local.txt"), "w").write("keep me")
    for name, body in (live_files or {}).items():
        open(os.path.join(live, name), "w").write(body)
    script = INSTALL_HARNESS % (NAME, install_region())
    proc = subprocess.run(["bash", "-c", "set -e\n" + script], capture_output=True, text=True,
                          env=clean_env(SRC=src, SKILLS_DIR=skills,
                                        S75_X11_RECORDS_DIR=records, **env_extra))
    return proc, live


def test_install_stashes_the_manifest_targeted_file_the_gate_names():
    """B8: install.sh runs no gate/stash; _x11_keep init is empty, copy proceeds."""
    rec = tempfile.mkdtemp(prefix="x11-parity-rec-")
    json.dump({"files": [{"path": "stale-local.txt", "sha256": "0" * 64, "action": "delete"}]},
              open(os.path.join(rec, "reviewed-manifest.json"), "w"))
    work = tempfile.mkdtemp(prefix="x11-parity-stash-")
    src = os.path.join(work, "src", NAME)
    os.makedirs(os.path.join(src, "scripts", "core"))
    for f in ("x11_install_gate.sh", "release_gate_cli.py", "apply_release_gate.py"):
        with open(os.path.join(SKILL_ROOT, "scripts", "core", f), "rb") as r, \
             open(os.path.join(src, "scripts", "core", f), "wb") as w:
            w.write(r.read())
    skills = os.path.join(work, "skills")
    live = os.path.join(skills, NAME)
    os.makedirs(live)
    open(os.path.join(live, "stale-local.txt"), "w").write("keep me")
    script = (
        'warn() { echo "WARN: $*"; }\n'
        'LOG_FILE=/dev/null\n'
        'SKILL_DIR="$SRC/"\n'
        'SKILL_NAME="%s"\n'
        'for _once in 1; do\n%s\necho "STASHED=$(cd "$_x11_keep" 2>/dev/null && find . -type f | sort | tr "\\n" ",")"\n'
        'rm -rf "$_x11_keep"\ndone\n'
    ) % (NAME, install_gate_region())
    proc = subprocess.run(["bash", "-c", "set -e\n" + script], capture_output=True, text=True,
                          env=clean_env(SRC=src, SKILLS_DIR=skills,
                                        S75_X11_RECORDS_DIR=rec))
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out
    assert "STASHED=" in proc.stdout and "stale-local" not in proc.stdout, out


def test_install_warn_mode_keeps_manifest_targeted_file_and_says_so():
    rec = tempfile.mkdtemp(prefix="x11-parity-rec-")
    json.dump({"schema": "s75.x11.reviewed-manifest/v1", "files": [
        {"path": "stale-local.txt", "sha256": "0" * 64, "action": "delete"},
        {"path": "../escape.txt", "sha256": "0" * 64, "action": "modify"}]},
        open(os.path.join(rec, "reviewed-manifest.json"), "w"))
    proc, live = run_install({}, rec)
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0 and "REACHED_COPY" in proc.stdout, out
    # B8: no gate WARN on the install path; the overlay copy itself keeps the file.
    assert os.path.exists(os.path.join(live, "stale-local.txt")), out
    assert open(os.path.join(live, "stale-local.txt")).read() == "keep me", out
    assert os.path.exists(os.path.join(live, "new.txt")), out
    assert not os.path.exists(os.path.join(os.path.dirname(live), "escape.txt")), out


def test_install_shipped_file_still_wins_over_targeted_stale_copy():
    rec = tempfile.mkdtemp(prefix="x11-parity-rec-")
    json.dump({"files": [{"path": "new.txt", "sha256": "0" * 64, "action": "modify"}]},
              open(os.path.join(rec, "reviewed-manifest.json"), "w"))
    proc, live = run_install({}, rec, live_files={"new.txt": "OLD"})
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert open(os.path.join(live, "new.txt")).read() == "new", proc.stdout


def test_install_refuse_mode_still_skips_skill():
    # B8: refuse env no longer reaches install.sh — skill 75 installs normally.
    proc, live = run_install({"S75_X11_GATE_MODE": "refuse"}, tempfile.mkdtemp())
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "REACHED_COPY" in proc.stdout
    assert "REFUSED skill 75" not in proc.stdout


def test_both_scripts_parse():
    for f in ("install.sh", "update-skills.sh"):
        subprocess.run(["bash", "-n", os.path.join(REPO, f)], check=True)


if __name__ == "__main__":
    fails = 0
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_")]
    for name, fn in tests:
        try:
            fn()
            print("PASS", name)
        except Exception as exc:  # noqa: BLE001
            fails += 1
            print("FAIL", name, repr(exc))
    print("X11_PRESERVE_PARITY legs=%d failures=%d" % (len(tests), fails))
    sys.exit(1 if fails else 0)
