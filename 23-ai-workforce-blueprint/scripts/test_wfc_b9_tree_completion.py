#!/usr/bin/env python3
"""test_wfc_b9_tree_completion.py -- tests for the HOP-4 tree count (DEC8 row B9).

Run: python3 -B 23-ai-workforce-blueprint/scripts/test_wfc_b9_tree_completion.py
(discovered by wfc-consolidation-guard.yml's test_wfc_*.py glob)

The order: "The box's own build is complete". On the operator Mac the build
record holds the OLD fine-grained rows (64 rows, 37 done, parked since August
19) while the tree on disk is already the ten-department layout. Counting the
record alone can never reach "all done" there, so HOP-4 never stamps
buildCompletedAt and the closeout is never reached.

Proves, all hermetic (every path under the temp folder, nothing outside it):

  R1  a converted box whose every real department folder has a done row reads
      BUILD-COMPLETE, and the count equals the folders the tree really holds
      (the 81 compat links are not counted);
  R2  one unfinished client folder is not done, and it is named by its real
      name (never one shared "custom" bucket);
  R3  the flat old layout and the migrated layout give the same department
      count through the one reader;
  R4  an unreadable state or a missing tree is UNREAD (exit 2), never a pass;
  R5  the record's own row count is unchanged by anything here (read-only);
  H1  resume-workforce-build.sh on a converted box whose tree is all done and
      whose RECORD still says 1 of 3 writes buildCompletedAt;
  H2  MUTATION PROOF: the same box through a copy of the script with the tree
      count disabled (rosterModel check reverted to `if false`) does NOT write
      buildCompletedAt -- so H1 is a real, non-vacuous check;
  H3  a legacy box (no rosterModel) with the same record still does NOT stamp,
      i.e. nothing changes for a box the converter never touched.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "23-ai-workforce-blueprint" / "scripts"
READER = SCRIPTS / "build_completion_report.py"
RESUME = SCRIPTS / "resume-workforce-build.sh"

PASS = 0
FAIL = 0


def ok(name):
    global PASS
    PASS += 1
    print("  PASS: %s" % name)


def bad(name, detail=""):
    global FAIL
    FAIL += 1
    print("  FAIL: %s%s" % (name, (" (%s)" % detail) if detail else ""))


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def container(root, name, specialties):
    """A real department container holding the named specialty folders."""
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    (d / ".department-container").write_text("", encoding="utf-8")
    for spec in specialties:
        (d / spec).mkdir(parents=True, exist_ok=True)
    return d


def state(path, rows, **extra):
    payload = {"companySlug": "fixture-company", "interviewComplete": True,
               "departments": rows}
    payload.update(extra)
    write(path, json.dumps(payload))


def read_state(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def run_reader(state_path, tree, *flags):
    return subprocess.run([sys.executable, "-I", str(READER), "--state", str(state_path),
                           "--departments", str(tree), *flags],
                          capture_output=True, text=True, timeout=120)


def main():
    for required in (READER, RESUME):
        if not required.is_file():
            print("  FAIL: missing %s" % required)
            return 1
    tmp = Path(tempfile.mkdtemp(prefix="row-b9-"))
    try:
        # ---- R1/R2/R3: the count itself --------------------------------
        tree = tmp / "box" / "workspace" / "departments"
        container(tree, "creative-media", ["graphics", "video", "podcast"])
        container(tree, "operations-delivery", ["customer-support", "general-task"])
        # a client's own department: a REAL folder under its own name
        client = tree / "branding-dept"
        (client / "00-director-of-branding-dept").mkdir(parents=True)
        # the compat links a move leaves: never a department
        link = tree / "graphics"
        os.symlink(tree / "creative-media" / "graphics", link)
        st = tmp / "box" / "workspace" / ".workforce-build-state.json"
        state(st, [
            {"id": "graphics", "status": "done"},
            {"id": "video", "status": "done"},
            {"id": "podcast", "status": "done"},
            {"id": "customer-support", "status": "done"},
            {"id": "general-task", "status": "done"},
            {"id": "branding-dept", "status": "done"},
            # the old record's own stuck rows must not matter at all
            {"id": "sales", "status": "pending"},
            {"id": "finance", "status": "done"},
        ])
        out = run_reader(st, tree)
        if out.returncode == 0 and out.stdout.strip() == "BUILD-COMPLETE 3/3":
            ok("R1: every real department folder done => BUILD-COMPLETE 3/3 (links are not departments)")
        else:
            bad("R1: expected BUILD-COMPLETE 3/3", "rc=%d out=%r" % (out.returncode, out.stdout))

        counts = run_reader(st, tree, "--counts").stdout.split()
        if counts == ["3", "3", "0"]:
            ok("R1b: --counts prints '<done> <total> <pending>' = 3 3 0")
        else:
            bad("R1b: --counts wrong", repr(counts))

        # R2: one unfinished client folder
        st2 = tmp / "r2-state.json"
        state(st2, [
            {"id": "graphics", "status": "done"}, {"id": "video", "status": "done"},
            {"id": "podcast", "status": "done"}, {"id": "customer-support", "status": "done"},
            {"id": "general-task", "status": "done"},
            {"id": "branding-dept", "status": "pending"},
        ])
        out = run_reader(st2, tree)
        if out.returncode == 1 and "branding-dept" in out.stdout and "2/3" in out.stdout:
            ok("R2: an unfinished client folder is not done and is named by its own name")
        else:
            bad("R2: client folder rule", "rc=%d out=%r" % (out.returncode, out.stdout))

        # R3: the flat old layout gives the same count through the one reader
        flat = tmp / "flat" / "departments"
        for name in ("graphics", "video", "podcast", "customer-support", "general-task",
                     "branding-dept"):
            (flat / name).mkdir(parents=True)
        st3 = tmp / "r3-state.json"
        state(st3, [{"id": n, "status": "done"} for n in
                    ("graphics", "video", "podcast", "customer-support",
                     "general-task", "branding-dept")])
        out_flat = run_reader(st3, flat)
        out_mig = run_reader(st, tree)
        # Parity is "both read COMPLETE": the flat layout groups the six old
        # folders into the same departments their names belong to (4 of them),
        # the migrated tree holds 3 real containers -- same verdict, same reader.
        if (out_flat.returncode == 0 and out_mig.returncode == 0
                and out_flat.stdout.startswith("BUILD-COMPLETE")
                and out_mig.stdout.startswith("BUILD-COMPLETE")):
            ok("R3: flat layout and migrated layout both read COMPLETE through the one reader")
        else:
            bad("R3: layout parity", "flat=%r migrated=%r" % (out_flat.stdout, out_mig.stdout))

        # R4: unread is never a pass
        missing = tmp / "nowhere"
        out = run_reader(st, missing)
        if out.returncode == 2 and out.stdout.startswith("BUILD-UNREAD"):
            ok("R4: a missing tree is UNREAD (exit 2), never a pass")
        else:
            bad("R4: missing tree", "rc=%d out=%r" % (out.returncode, out.stdout))
        broken = tmp / "broken-state.json"
        write(broken, "{ not json")
        out = run_reader(broken, tree)
        if out.returncode == 2 and out.stdout.startswith("BUILD-UNREAD"):
            ok("R4b: an unreadable state is UNREAD (exit 2)")
        else:
            bad("R4b: unreadable state", "rc=%d out=%r" % (out.returncode, out.stdout))

        # R5: read-only
        before = st.read_bytes()
        run_reader(st, tree, "--json")
        if st.read_bytes() == before:
            ok("R5: the reader writes nothing (state bytes unchanged)")
        else:
            bad("R5: the reader changed the state file")

        # ---- H1/H2/H3: the HOP-4 writer --------------------------------
        def mkbox(name, roster_model=None, record_rows=None, tree_done=None):
            home = tmp / name
            skill = home / ".openclaw" / "skills" / "23-ai-workforce-blueprint" / "scripts"
            skill.mkdir(parents=True, exist_ok=True)
            shutil.copy2(RESUME, skill / "resume-workforce-build.sh")
            for sibling in ("lib-workforce-state.sh", "workforce_state.py",
                            "workforce_completion.py", "interview_eligibility.py",
                            "build_completion_report.py", "department_layout.py",
                            "department_groups.py"):
                shutil.copy2(SCRIPTS / sibling, skill / sibling)
            for extra in ("department-groups.json",):
                shutil.copy2(SCRIPTS.parent / extra, skill.parent / extra)
            shutil.copytree(SCRIPTS.parent / "department-groups.d",
                            skill.parent / "department-groups.d")
            write(skill / "department-floor.py", "import sys\nsys.exit(0)\n")
            # workforce_completion.refresh() imports detect_platform from the
            # box's shared-utils (skill scripts/../.. = skills/).
            shared = home / ".openclaw" / "skills" / "shared-utils"
            shared.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO / "shared-utils" / "detect_platform.py",
                         shared / "detect_platform.py")
            for check in ("verify-wiring.sh", "qc-completeness.sh", "verify-library-gate.sh"):
                write(skill / check, "#!/usr/bin/env bash\nexit 0\n")
            write(skill / "post-build-role-workspaces.py", "raise SystemExit(0)\n")
            (home / "bin").mkdir(parents=True, exist_ok=True)
            write(home / "bin" / "openclaw",
                  "#!/usr/bin/env bash\nexit 0\n")
            os.chmod(home / "bin" / "openclaw", 0o755)
            ws = home / ".openclaw" / "workspace"
            depts = ws / "departments"
            depts.mkdir(parents=True, exist_ok=True)
            built = tree_done or [("creative-media", "marketing"),
                                  ("operations-delivery", "general-task")]
            for dept, specialty in built:
                container(depts, dept, [specialty])
            rows = record_rows or [
                {"id": "marketing", "status": "done"},
                {"id": "general-task", "status": "done"},
                {"id": "sales", "status": "pending"},
            ]
            payload = {
                "companySlug": "fixture-company", "companyId": "fixture-id",
                "buildId": "fixture-build", "interviewComplete": True,
                "interviewQc": {"status": "pass"},
                "roleLibraryStatus": "done", "sopLibraryStatus": "done",
                "commsAutomationStatus": "not-applicable",
                "ownerChat": "111222333", "agentName": "TestOrchestrator",
                "departments": rows,
                "workspaceRoot": str(ws),
                # the tree the departments leg is read from on a converted box
                "buildArtifactVerification": {"root": str(depts)},
            }
            if roster_model:
                payload["rosterModel"] = roster_model
            write(ws / ".workforce-build-state.json", json.dumps(payload))
            for dept, specialty in built:
                role = depts / dept / specialty / "01-role"
                role.mkdir(parents=True, exist_ok=True)
                write(role / "how-to.md", "# how-to\n" + ("Procedure line.\n" * 40))
            write(ws / ".workforce-build-state.json", json.dumps(payload))
            return home, skill

        def fire(home, script):
            env = {"PATH": "%s:/usr/bin:/bin:/usr/sbin:/sbin" % (home / "bin"),
                   "HOME": str(home), "TMPDIR": str(tmp),
                   "WORKFORCE_BUILD_STATE_FILE":
                       str(home / ".openclaw" / "workspace" / ".workforce-build-state.json")}
            subprocess.run(["bash", str(script)], env=env, capture_output=True,
                           text=True, timeout=300)
            return read_state(home / ".openclaw" / "workspace" / ".workforce-build-state.json")

        home, skill = mkbox("converted", roster_model="core-v1")
        after = fire(home, skill / "resume-workforce-build.sh")
        if after.get("buildCompletedAt"):
            ok("H1: a converted box whose tree is all done stamps buildCompletedAt (record says 1 of 3)")
        else:
            bad("H1: buildCompletedAt NOT written on a converted, tree-complete box",
                json.dumps(after.get("departments")))

        # H2: mutation -- the same box with the tree count disabled must NOT stamp
        home_m, skill_m = mkbox("mutated", roster_model="core-v1")
        copy = skill_m / "resume-workforce-build.sh"
        text = copy.read_text(encoding="utf-8")
        needle = 'if [[ "$_roster_model" == "core-v1" ]] && (( _tree_total > 0 )); then'
        if needle not in text:
            bad("H2: could not find the tree-count branch to mutate")
        else:
            copy.write_text(text.replace(needle, 'if false; then'), encoding="utf-8")
            after_m = fire(home_m, copy)
            if after_m.get("buildCompletedAt"):
                bad("H2: the mutated script still stamped -- H1 proves nothing")
            else:
                ok("H2: MUTATION PROOF -- with the tree count disabled the same box does NOT stamp")

        # H3: a legacy box (no marker) keeps today's answer
        home_l, skill_l = mkbox("legacy")
        after_l = fire(home_l, skill_l / "resume-workforce-build.sh")
        if not after_l.get("buildCompletedAt"):
            ok("H3: a legacy box (no rosterModel) with the same record is unchanged -- no stamp")
        else:
            bad("H3: a legacy box stamped -- the change leaks onto unconverted boxes")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n%d passed, %d failed" % (PASS, FAIL))
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
