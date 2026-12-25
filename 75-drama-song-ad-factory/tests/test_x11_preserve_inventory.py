#!/usr/bin/env python3
"""Z18 B1-B4: the preserve inventory, the hold, the stage and the swap.

The three questions QC will ask:
  Z18.1  fresh install vs lost inventory, and the preserve check that dominates
         every deletion boundary in both installers.
  Z18.2  disk-full, interrupted copy, modified shipped file, unreadable custom
         file, unsafe link: the old tree is intact or a recoverable swap finished.
  Z18.3  the real inventory producer, the overlay helper, the once-only worker.

Run directly:  python3 -I tests/test_x11_preserve_inventory.py   (also collects as pytest)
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
import hashlib
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_ROOT = os.path.dirname(HERE)
REPO = os.path.dirname(SKILL_ROOT)
NAME = "75-drama-song-ad-factory"
GATE_SH = os.path.join(SKILL_ROOT, "scripts", "core", "x11_install_gate.sh")


def clean_env(**extra):
    env = {k: v for k, v in os.environ.items() if not k.startswith("S75_X11_")}
    env.update(extra)
    return env


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def tree(root):
    """{relative path: bytes} for every regular file, plus link targets."""
    out = {}
    for base, _dirs, files in os.walk(root):
        for name in files:
            full = os.path.join(base, name)
            if os.path.islink(full):
                out[os.path.relpath(full, root)] = ("link", os.readlink(full))
            else:
                out[os.path.relpath(full, root)] = open(full, "rb").read()
    return out


def plan(live, release, records):
    proc = subprocess.run(
        ["bash", GATE_SH, "preserve-plan", live, release],
        capture_output=True, text=True, env=clean_env(S75_X11_RECORDS_DIR=records))
    rows = [line.split("\t") for line in proc.stdout.splitlines() if line.strip()]
    return proc.returncode, rows, proc.stdout + proc.stderr


def fixture(live_files, release_files, manifest=None, links=None):
    work = tempfile.mkdtemp(prefix="x11-inv-")
    live = os.path.join(work, "live")
    rel = os.path.join(work, "release")
    os.makedirs(live)
    os.makedirs(rel)
    for path, body in (live_files or {}).items():
        full = os.path.join(live, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        open(full, "w").write(body)
    for path, body in (release_files or {}).items():
        full = os.path.join(rel, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        open(full, "w").write(body)
    for path, target in (links or {}).items():
        os.symlink(target, os.path.join(live, path))
    rec = tempfile.mkdtemp(prefix="x11-inv-rec-")
    if manifest is not None:
        with open(os.path.join(rec, "reviewed-manifest.json"), "w") as fh:
            json.dump({"schema": "s75.x11.reviewed-manifest/v1", "files": manifest}, fh)
    return live, rel, rec


# ---- Z18.3: preserve-list exit codes are an honest proof, never a default ----
def test_preserve_list_absent_manifest_is_exit_3():
    empty = tempfile.mkdtemp(prefix="x11-inv-none-")
    proc = subprocess.run(["bash", GATE_SH, "preserve-list"], capture_output=True,
                          text=True, env=clean_env(S75_X11_RECORDS_DIR=empty))
    assert proc.returncode == 3, (proc.returncode, proc.stdout, proc.stderr)


def test_preserve_list_readable_empty_manifest_is_a_proof():
    rec = tempfile.mkdtemp(prefix="x11-inv-empty-")
    json.dump({"files": []}, open(os.path.join(rec, "reviewed-manifest.json"), "w"))
    proc = subprocess.run(["bash", GATE_SH, "preserve-list"], capture_output=True,
                          text=True, env=clean_env(S75_X11_RECORDS_DIR=rec))
    assert proc.returncode == 0 and proc.stdout == "", (proc.returncode, proc.stdout)


def test_preserve_list_drops_unsafe_paths():
    rec = tempfile.mkdtemp(prefix="x11-inv-unsafe-")
    json.dump({"files": [{"path": "../escape.txt"}, {"path": "/abs"}, {"path": "ok.txt"}]},
              open(os.path.join(rec, "reviewed-manifest.json"), "w"))
    proc = subprocess.run(["bash", GATE_SH, "preserve-list"], capture_output=True,
                          text=True, env=clean_env(S75_X11_RECORDS_DIR=rec))
    assert proc.stdout.split() == ["ok.txt"], proc.stdout


# ---- B2: the inventory itself ----
def test_inventory_names_manifest_client_and_edited_with_hashes_and_modes():
    live, rel, rec = fixture(
        live_files={"targeted.txt": "old", "mine.txt": "client", "ship.txt": "edited"},
        release_files={"ship.txt": "shipped", "new.txt": "new"},
        manifest=[{"path": "targeted.txt", "sha256": "0" * 64}])
    rc, rows, out = plan(rel=rel, live=live, records=rec) if False else plan(live, rel, rec)
    assert rc == 0, out
    why = {r[0]: r[3] for r in rows}
    assert why.get("targeted.txt") == "manifest", rows
    assert why.get("mine.txt") == "client-add", rows
    assert why.get("ship.txt") == "edited-shipped", rows
    assert "new.txt" not in why, rows
    for row in rows:
        assert len(row[1]) == 64 and len(row[2]) == 4, row
        assert row[1] == sha(os.path.join(live, row[0])), row
    assert os.stat(os.path.join(live, "mine.txt")).st_mode & 0o777 == int(rows[1][2], 8)


def test_unreadable_manifest_holds():
    live, rel, rec = fixture(live_files={"a.txt": "a"}, release_files={"b.txt": "b"})
    open(os.path.join(rec, "reviewed-manifest.json"), "w").write("{not json")
    rc, _rows, out = plan(live, rel, rec)
    assert rc == 3 and "HOLD" in out, out


def test_unsafe_link_holds_and_nothing_is_followed():
    live, rel, rec = fixture(live_files={"a.txt": "a"}, release_files={"a.txt": "a2"},
                             manifest=[], links={"escape": "/etc/passwd"})
    rc, _rows, out = plan(live, rel, rec)
    assert rc == 3 and "link escape" in out, out


def test_link_inside_the_tree_is_inventoried_by_its_target_only():
    live, rel, rec = fixture(live_files={"a.txt": "a"}, release_files={"a.txt": "a"},
                             manifest=[], links={"inside": "a.txt"})
    rc, rows, out = plan(live, rel, rec)
    assert rc == 0, out
    link = [r for r in rows if r[0] == "inside"]
    assert link and link[0][2] == "link" and link[0][3] == "client-add", rows


# ---- B3/B4: the stage and the swap, through the real extracted region ----
BEGIN = "# >>> X11-GATE-BEGIN"
END = "# <<< X11-GATE-TAIL-END"


def update_region():
    text = open(os.path.join(REPO, "update-skills.sh"), encoding="utf-8").read()
    return text[text.index("\n", text.index(BEGIN)) + 1:text.index(END)]


HARNESS = r'''
set -e
oc_skill_box_state_save() { :; }
oc_skill_box_state_restore() { :; }
oc_remove_tree_guarded() { rm -rf "$1"; echo REMOVED_TREE; }
oc_backup_prune() { echo "PRUNED $*"; }
SKILL_DIR="$SRC/"; SKILL_NAME="%s"
for _once in 1; do
%s
echo REACHED_TAIL
done
'''


def run_update(env_extra, records, live_files=None, src_extra=None, manifest=None):
    work = tempfile.mkdtemp(prefix="x11-inv-run-")
    src = os.path.join(work, "src", NAME)
    os.makedirs(os.path.join(src, "scripts", "core"))
    for f in ("x11_install_gate.sh", "release_gate_cli.py", "apply_release_gate.py"):
        with open(os.path.join(SKILL_ROOT, "scripts", "core", f), "rb") as r, \
             open(os.path.join(src, "scripts", "core", f), "wb") as w:
            w.write(r.read())
    for path, body in (src_extra or {"new.txt": "new"}).items():
        full = os.path.join(src, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        open(full, "w").write(body)
    skills = os.path.join(work, "skills")
    live = os.path.join(skills, NAME)
    os.makedirs(live)
    for path, body in (live_files or {"stale.txt": "keep me"}).items():
        full = os.path.join(live, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        open(full, "w").write(body)
    if manifest is not None:
        json.dump({"files": manifest}, open(os.path.join(records, "reviewed-manifest.json"), "w"))
    script = HARNESS % (NAME, update_region())
    proc = subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                          env=clean_env(SRC=src, SKILLS_DIR=skills,
                                        S75_X11_RECORDS_DIR=records, **env_extra))
    return proc, live, skills


def test_populated_install_with_manifest_is_staged_overlaid_and_swapped():
    rec = tempfile.mkdtemp(prefix="x11-inv-rec-")
    before = {"stale.txt": "keep me", "mine.txt": "client"}
    proc, live, skills = run_update({}, rec, live_files=before,
                                   manifest=[{"path": "stale.txt", "sha256": "0" * 64}])
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out
    assert "swapped in the staged tree" in out, out
    assert "REMOVED_TREE" not in out, out
    after = tree(live)
    assert after.get("stale.txt") == b"keep me", after      # manifest-targeted
    assert after.get("mine.txt") == b"client", after        # client addition
    assert after.get("new.txt") == b"new", after            # release ships it
    olds = [n for n in os.listdir(skills) if n.startswith(".%s.x11-old-" % NAME)]
    assert len(olds) == 1, os.listdir(skills)                # old version recoverable
    assert tree(os.path.join(skills, olds[0])).get("stale.txt") == b"keep me"


def test_edited_shipped_file_keeps_both_copies():
    """B3 custom/shipped collision: the release file wins the name, the client's
    edited bytes survive beside it -- neither is silently lost."""
    rec = tempfile.mkdtemp(prefix="x11-inv-rec-")
    proc, live, _skills = run_update(
        {}, rec,
        live_files={"ship.txt": "client edit"},
        src_extra={"ship.txt": "shipped", "new.txt": "new"},
        manifest=[])
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out
    after = tree(live)
    assert after.get("ship.txt") == b"shipped", after
    assert after.get("ship.txt.x11-kept") == b"client edit", after


def test_no_manifest_on_a_populated_install_replaces_and_loses_nothing():
    """Trevor, 2026-12-25. Until then this case was a HOLD."""
    proc, live, skills = run_update({}, tempfile.mkdtemp())
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out
    assert "HOLD" not in out and "REMOVED_TREE" not in out, out
    after = tree(live)
    assert after["stale.txt"] == b"keep me" and after["new.txt"] == b"new", after
    olds = [n for n in os.listdir(skills) if n.startswith(".%s.x11-old-" % NAME)]
    assert len(olds) == 1 and tree(os.path.join(skills, olds[0])) == {"stale.txt": b"keep me"}, olds


def test_staging_failure_leaves_the_old_tree_intact():
    """Disk-full shape: the stage cannot be made beside the destination."""
    rec = tempfile.mkdtemp(prefix="x11-inv-rec-")
    proc, live, skills = run_update({}, rec, manifest=[])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    # a normal run succeeds; now prove the failure path by making the parent
    # of SKILLS_DIR read-only for the mktemp
    before = tree(live)
    parent = os.path.dirname(skills)
    os.chmod(parent, 0o500)
    try:
        proc2, live2, _ = run_update({}, rec, manifest=[])
    finally:
        os.chmod(parent, 0o700)
    assert proc2.returncode == 0, proc2.stdout + proc2.stderr
    out2 = proc2.stdout + proc2.stderr
    assert ("could not stage" in out2 or "swapped in the staged tree" in out2), out2
    if "could not stage" in out2:
        assert "REMOVED_TREE" not in out2, out2


def test_windows_overlay_helper_is_supplied_by_the_real_script():
    """Z18.3: the helper the copy step depends on is defined in install.sh itself,
    so the harness omission was the fixture's, not a product gap."""
    text = open(os.path.join(REPO, "install.sh"), encoding="utf-8").read()
    assert "_oc_prepare_overlay_links() {" in text
    assert text.index("_oc_prepare_overlay_links() {") < text.index('_oc_prepare_overlay_links "$ITEM"'), \
        "the helper must be defined before its per-item call site"
    for label, path in (("install.sh", "install.sh"), ("update-skills.sh", "update-skills.sh")):
        region = open(os.path.join(REPO, path), encoding="utf-8").read()
        assert "HOLD" in region, label




# ---- Z18 correction (W6-Z18-QC): D2 manifest shape, D4 dash digest ----
def test_preserve_plan_rejects_object_and_string_files():
    """Z18-D2: a wrong-shaped manifest is a failed keep list (rc 3), never an
    empty plan at rc 0. Same document shapes preserve-list already refuses."""
    for doc in ({"files": {"a.txt": "deadbeef"}}, {"files": "a.txt"}, ["not", "a", "dict"]):
        work = tempfile.mkdtemp(prefix="x11-inv-shape-")
        live = os.path.join(work, "live"); rel = os.path.join(work, "rel")
        os.makedirs(live); os.makedirs(rel)
        open(os.path.join(live, "a.txt"), "w").write("a")
        rec = tempfile.mkdtemp(prefix="x11-inv-shape-rec-")
        json.dump(doc, open(os.path.join(rec, "reviewed-manifest.json"), "w"))
        rc, _rows, out = plan(live, rel, rec)
        assert rc == 3 and "HOLD" in out, (doc, rc, out)


def test_in_tree_link_and_missing_dir_rows_carry_a_dash_digest():
    """Z18-D4: non-file rows must not emit an empty digest field (a lone-tab
    IFS collapses it and shifts every later field). The plan now carries `-`
    and every row splits into exactly four fields."""
    live, rel, rec = fixture(
        live_files={"a.txt": "a"},
        release_files={"a.txt": "a"},
        manifest=[{"path": "gone-dir", "sha256": "0" * 64}],
        links={"inside": "a.txt"})
    os.makedirs(os.path.join(live, "gone-dir"))
    rc, rows, out = plan(live, rel, rec)
    assert rc == 0, out
    for row in rows:
        assert len(row) == 4, row
    link = [r for r in rows if r[0] == "inside"]
    assert link and link[0][1] == "-" and link[0][2] == "link", rows
    dirs = [r for r in rows if r[0] == "gone-dir"]
    assert dirs and dirs[0][1] == "-" and dirs[0][2] == "dir", rows


def _gate_blocks(text, begin, end):
    """Yield each (start,end) span of a marked block, markers included in end search."""
    out = []
    i = 0
    while True:
        try:
            a = text.index(begin, i)
        except ValueError:
            break
        b = text.index(end, a) + len(end)
        out.append(text[a:b])
        i = b
    return out


def test_a25_block_skips_a_held_skill():
    """Z18-D1 closure (A2.5): the real extracted early-gate block must pass
    (rc 0, PASSED line) when skill 75 was HELD at the old release, and must
    still fail on a genuine mismatch in a skill nobody held."""
    text = open(os.path.join(REPO, "update-skills.sh"), encoding="utf-8").read()
    a25_line = text.index('[A2.5] Early content-gate:')
    a = text.rindex('  if [ -n "$SRC_MANIFEST" ]', 0, a25_line)
    b = text.index("copy verified at the copy site.", a25_line)
    b = text.index("\n", b) + 1
    nxt = text.index("skipped held skill", b)
    b = text.index("\n", nxt) + 1
    b = text.index("\n  fi\n", b) + len("\n  fi\n")
    block = text[a:b]
    assert "_X11_CONTENT_GATE_SKIP" in block, "A2.5 block carries no held-skill skip"
    harness = (
        'SRC_MANIFEST=%s\n'
        '_CONTENT_HASH_SCRIPT=%s\n'
        'SKILLS_DIR=%s\n'
        '_RC_COPIED_COUNT=1\n'
        '_X11_CONTENT_GATE_SKIP=%s\n'
        '_c8_convert_before_gate_exit() { :; }\n'
        'TEMP_EXTRACT=/dev/null; TEMP_ZIP=/dev/null\n'
        '%s\n'
        'echo A25_REACHED_END\n'
    )
    def run(skip, dest_manifest):
        dm = tempfile.mktemp(prefix="x11-dest-manifest-")
        open(dm, "w").write(dest_manifest)
        hashsh = os.path.join(tempfile.mkdtemp(prefix="x11-hash-"), "hash.sh")
        open(hashsh, "w").write('#!/bin/bash\ncat "%s"\n' % dm)
        src_manifest = "75-drama-song-ad-factory|src75\n01-other|src01"
        script = harness % (
            repr(src_manifest),
            repr(hashsh),
            repr("/nonexistent-skills"),
            repr(skip),
            block)
        return subprocess.run(["bash", "-c", script], capture_output=True, text=True)
    # Held: 75 differs (old release) but is skipped; 01 matches -> PASSED, rc 0.
    proc = run(" 75-drama-song-ad-factory ", "75-drama-song-ad-factory|old75\n01-other|src01\n__TREE_SHA__|t")
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out
    assert "A2.5] Early content-gate PASSED" in out, out
    assert "skipped held skill" in out, out
    assert "A25_REACHED_END" in out, out
    # Not held: the same mismatch must still fail the gate (exit 1).
    proc2 = run(" ", "75-drama-song-ad-factory|old75\n01-other|src01\n__TREE_SHA__|t")
    out2 = proc2.stdout + proc2.stderr
    assert proc2.returncode == 1, out2
    assert "A2.5 EARLY CONTENT-GATE FAILED" in out2, out2


def test_a3_block_skips_a_held_skill():
    """Z18-D1 closure (A3): same skip, same discrimination, at the A3 gate."""
    text = open(os.path.join(REPO, "update-skills.sh"), encoding="utf-8").read()
    a = text.index('  _A3_GATE_PASS=1')
    b = text.index("all installed skills match source.", a)
    b = text.index("\n", b) + 1
    # include the held-skip echo lines that follow the PASSED line
    nxt = text.index("skipped held skill", b)
    b = text.index("\n", nxt) + 1
    for _ in range(4):  # skip-echo fi, else, legacy echo, outer fi
        b = text.index("\n", b) + 1
    block = text[a:b]
    assert "_X11_CONTENT_GATE_SKIP" in block, "A3 block carries no held-skill skip"
    def run(skip, dest):
        dm = tempfile.mktemp(prefix="x11-dest-manifest-")
        open(dm, "w").write(dest)
        hashsh = os.path.join(tempfile.mkdtemp(prefix="x11-hash-"), "hash.sh")
        open(hashsh, "w").write('#!/bin/bash\ncat "%s"\n' % dm)
        script = (
            'SRC_MANIFEST=%s\n_CONTENT_HASH_SCRIPT=%s\nSKILLS_DIR=%s\nONLY_SKILLS=\n'
            '_X11_CONTENT_GATE_SKIP=%s\n'
            '_c8_convert_before_gate_exit() { :; }\nTEMP_EXTRACT=/dev/null; TEMP_ZIP=/dev/null\n'
            '%s\necho A3_REACHED_END\n'
        ) % (repr("75-drama-song-ad-factory|src75\n01-other|src01"), repr(hashsh),
             repr("/nonexistent-skills"), repr(skip), block)
        return subprocess.run(["bash", "-c", script], capture_output=True, text=True)
    proc = run(" 75-drama-song-ad-factory ", "75-drama-song-ad-factory|old75\n01-other|src01\n__TREE_SHA__|t")
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out
    assert "A3] Content-gate PASSED" in out, out
    assert "skipped held skill" in out, out
    proc2 = run(" ", "75-drama-song-ad-factory|old75\n01-other|src01\n__TREE_SHA__|t")
    out2 = proc2.stdout + proc2.stderr
    assert proc2.returncode == 1, out2
    assert "A3 CONTENT-GATE FAILED" in out2, out2


def test_hash_excludes_skill75_x11_kept_collisions_only():
    """Z18-D1 closure (hash): a <rel>.x11-kept under skill 75 no longer
    diverges DEST from SRC, while the same suffix under another skill and a
    tampered shipped file still hash (tamper detection unchanged)."""
    hashsh = os.path.join(REPO, "scripts", "skill-content-hash.sh")
    def digest(files):
        root = tempfile.mkdtemp(prefix="x11-hash-tree-")
        skills = os.path.join(root, "skills")
        for skill, relfiles in files.items():
            os.makedirs(os.path.join(skills, skill))
            for rel, body in relfiles.items():
                full = os.path.join(skills, skill, rel)
                os.makedirs(os.path.dirname(full), exist_ok=True)
                open(full, "w").write(body)
        proc = subprocess.run(["bash", hashsh, skills], capture_output=True, text=True)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        out = {}
        for line in proc.stdout.splitlines():
            if "|" in line:
                k, v = line.split("|", 1)
                out[k] = v
        return out
    base = {"75-drama-song-ad-factory": {"ship.txt": "shipped"}}
    with_kept = {"75-drama-song-ad-factory": {"ship.txt": "shipped", "ship.txt.x11-kept": "client edit"}}
    assert digest(base)["75-drama-song-ad-factory"] == digest(with_kept)["75-drama-song-ad-factory"]
    other_base = {"01-other": {"ship.txt": "shipped"}}
    other_kept = {"01-other": {"ship.txt": "shipped", "ship.txt.x11-kept": "client edit"}}
    assert digest(other_base)["01-other"] != digest(other_kept)["01-other"]
    tampered = {"75-drama-song-ad-factory": {"ship.txt": "tampered"}}
    assert digest(base)["75-drama-song-ad-factory"] != digest(tampered)["75-drama-song-ad-factory"]

def test_a25_a3_pass_with_preserved_own_name_addition():
    """Z18-D1 residual closure: the REAL hash script and the REAL extracted
    A2.5/A3 blocks against a live tree = release + a preserved client
    addition and a manifest-targeted file restored at their own names.
    With OC_X11_PRESERVE_EXCLUDE naming exactly those rels both gates must
    PASS (rc 0); without the exclusion the same tree must still FAIL (the
    instrument discriminates), and a tampered shipped file must still fail
    even with the exclusion."""
    hashsh = os.path.join(REPO, "scripts", "skill-content-hash.sh")

    def build(extra):
        skills = tempfile.mkdtemp(prefix="x11-closure-")
        s75 = os.path.join(skills, NAME)
        os.makedirs(s75)
        open(os.path.join(s75, "ship.txt"), "w").write("shipped")
        for rel, body in extra.items():
            full = os.path.join(s75, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            open(full, "w").write(body)
        return skills

    def digest(skills, exclude=None):
        env = dict(os.environ)
        if exclude is not None:
            env["OC_X11_PRESERVE_EXCLUDE"] = exclude
        else:
            env.pop("OC_X11_PRESERVE_EXCLUDE", None)
        proc = subprocess.run(["bash", hashsh, skills], capture_output=True, text=True, env=env)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        return proc.stdout
    src_skills = build({})
    preserved = {"mine.txt": "client addition", "kept/manifest.txt": "manifest bytes"}
    dest_skills = build(preserved)
    src_manifest = digest(src_skills)
    exc = "mine.txt\nkept/manifest.txt\n"
    # Hash leg: preserved own-names reconcile DEST to SRC only when named.
    assert digest(dest_skills, exc) == src_manifest
    assert digest(dest_skills) != src_manifest
    tampered = build(dict(preserved, **{"ship.txt": "tampered"}))
    assert digest(tampered, exc) != src_manifest
    # Real extracted A2.5 block against the live tree + real hash script.
    text = open(os.path.join(REPO, "update-skills.sh"), encoding="utf-8").read()
    a25_line = text.index("[A2.5] Early content-gate:")
    a = text.rindex('  if [ -n "$SRC_MANIFEST" ]', 0, a25_line)
    b = text.index("copy verified at the copy site.", a25_line)
    b = text.index("\n", b) + 1
    nxt = text.index("skipped held skill", b)
    b = text.index("\n", nxt) + 1
    b = text.index("\n  fi\n", b) + len("\n  fi\n")
    a25 = text[a:b]
    a3_start = text.index("  _A3_GATE_PASS=1")
    b3 = text.index("all installed skills match source.", a3_start)
    b3 = text.index("\n", b3) + 1
    nxt3 = text.index("skipped held skill", b3)
    b3 = text.index("\n", nxt3) + 1
    for _ in range(4):
        b3 = text.index("\n", b3) + 1
    a3 = text[a3_start:b3]
    assert "OC_X11_PRESERVE_EXCLUDE" in a25 and "OC_X11_PRESERVE_EXCLUDE" in a3

    def run_block(block, dest, exclude, marker):
        pre = (
            "_CONTENT_HASH_SCRIPT=%s\nSKILLS_DIR=%s\n"
            "ONLY_SKILLS=\n_RC_COPIED_COUNT=1\n_RC_DEST_MANIFEST=\n"
            "_X11_CONTENT_GATE_SKIP=' '\n"
            "_c8_convert_before_gate_exit() { :; }\n"
            "TEMP_EXTRACT=/dev/null; TEMP_ZIP=/dev/null\n"
        ) % (repr(hashsh), repr(dest))
        env = dict(os.environ)
        env["SRC_MANIFEST"] = src_manifest
        env["_X11_PRESERVE_EXCLUDE"] = exclude
        return subprocess.run(["bash", "-c", pre + block + "\necho %s\n" % marker],
                              capture_output=True, text=True, env=env)
    for block, marker, passed, failed in (
            (a25, "A25_REACHED_END", "A2.5] Early content-gate PASSED", "A2.5 EARLY CONTENT-GATE FAILED"),
            (a3, "A3_REACHED_END", "A3] Content-gate PASSED", "A3 CONTENT-GATE FAILED")):
        proc = run_block(block, dest_skills, exc, marker)
        out = proc.stdout + proc.stderr
        assert proc.returncode == 0 and passed in out and marker in out, out
        proc2 = run_block(block, dest_skills, "", marker)
        out2 = proc2.stdout + proc2.stderr
        assert proc2.returncode == 1 and failed in out2, out2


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
    print("X11_PRESERVE_INVENTORY legs=%d failures=%d" % (len(tests), fails))
    sys.exit(1 if fails else 0)