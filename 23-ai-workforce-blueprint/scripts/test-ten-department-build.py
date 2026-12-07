#!/usr/bin/env python3
"""test-ten-department-build.py — WF-10 build fixture.

Builds a standard workforce into a scratch company and asserts:
  1. departments/ holds exactly one real folder per committed department;
  2. every standard specialty exists as a real folder at
     departments/<its PHYSICAL department>/<specialty>/ — the folder the loader
     says it lives in, which is not the owning department for general-task
     (General Task belongs to `general`; its folder stays under
     operations-delivery and never moves, CORE-02);
  3. every old path departments/<specialty> OPENS and resolves to that real
     folder (the relative link);
  4. a second build changes nothing (idempotent).

Exit 0 = all pass; 1 = any failure.
"""
import importlib.util
import json
import os
import sys
import tempfile
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPT_DIR.parent

spec = importlib.util.spec_from_file_location("bw", SCRIPT_DIR / "build-workforce.py")
bw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bw)

groups = json.loads((SKILL_DIR / "department-groups.json").read_text(encoding="utf-8"))

sys.path.insert(0, str(SCRIPT_DIR))
import department_groups as _groups  # noqa: E402

# WHERE each specialty's folder really goes. For every specialty but
# general-task this is its owning department; General Task's owning department
# is `general` while its folder stays under operations-delivery, which is the
# one fact this fixture has to model to test the build and not the table.
def physical_home(specialty):
    return _groups.department_of(specialty)

fail = 0
def check(cond, msg):
    global fail
    if cond:
        print(f"  PASS: {msg}")
    else:
        print(f"  FAIL: {msg}")
        fail = 1

tmp = Path(tempfile.mkdtemp(prefix="wf10-build-"))
try:
    workspace = tmp / "workspace"
    departments = tmp / "company" / "departments"
    workspace.mkdir(parents=True)
    departments.mkdir(parents=True)
    bw.WORKSPACE_ROOT = str(workspace)
    bw.COMPANY_DIR = str(tmp / "company")
    bw.DEPARTMENTS_DIR = str(departments)

    answers = {"company_name": "WF-10 Fixture Co", "industry": "software"}
    # A pre-existing flat department must be MIGRATED, not duplicated: the
    # build moves it into the new layout and leaves the old path a link.
    (departments / "marketing").mkdir()
    (departments / "marketing" / "AGENTS.md").write_text("owner agents\n", encoding="utf-8")
    built = []
    # master-orchestrator/ceo write outside the scratch tree; a real build
    # provisions them separately and they are not specialties under test.
    skip = {"master-orchestrator", "ceo", "dept-ceo"}
    for dept_id, dept in groups["departments"].items():
        for specialty in dept["specialties"]:
            if specialty in skip:
                continue
            floor = bw.load_canonical_floor()
            info = floor.get(specialty) or {
                "name": specialty.replace("-", " ").title(),
                "emoji": "",
                "head": f"{specialty} lead",
                "description": specialty,
            }
            bw.create_department_workspace(specialty, info, answers)
            built.append((physical_home(specialty), specialty))

    real_folders = sorted(p.name for p in departments.iterdir()
                          if p.is_dir() and not p.is_symlink())
    expected_folders = sorted({home for home, _spec in built})
    check(real_folders == expected_folders,
          f"exactly the real department folders the specialties need exist "
          f"(got {real_folders}, expected {expected_folders})")
    # Every committed department is represented by a folder this build made,
    # except a department whose only specialty is the catch-all: `general` owns
    # General Task and creates no folder of its own (its folder does not move).
    unmade = sorted(set(groups["departments"]) - set(expected_folders))
    check(unmade in ([], ["general"]),
          f"only `general` may own no folder of its own (unmade: {unmade})")

    missing = []
    wrong_home = []
    for dept_id, specialty in built:
        real_path = departments / dept_id / specialty
        if not real_path.is_dir() or real_path.is_symlink():
            missing.append(f"{dept_id}/{specialty}")
        if real_path.parent.name != dept_id:
            wrong_home.append(f"{specialty} under {real_path.parent.name}")
    check(not missing, f"every specialty has a real folder under its department (missing: {missing})")
    check(not wrong_home, f"every specialty sits under the right department (wrong: {wrong_home})")

    unopenable = []
    misdirected = []
    for dept_id, specialty in built:
        old = departments / specialty
        if not old.exists():
            unopenable.append(specialty)
            continue
        try:
            resolved = old.resolve()
            if resolved != (departments / dept_id / specialty).resolve():
                misdirected.append(specialty)
            # The link must OPEN: a sentinel written through it is readable
            # through the real path.
            sentinel = old / ".wf10-open-check"
            sentinel.write_text("ok", encoding="utf-8")
            if not (departments / dept_id / specialty / ".wf10-open-check").is_file():
                misdirected.append(f"{specialty} (sentinel)")
            sentinel.unlink()
        except OSError as exc:
            unopenable.append(f"{specialty}: {exc}")
    check(not unopenable, f"every old path opens (unopenable: {unopenable})")
    check(not misdirected, f"every old path resolves to its new folder (wrong: {misdirected})")

    link_files = [p.name for p in departments.iterdir() if p.is_symlink() and p.is_file()]
    check(not link_files, f"no old path is a file link (file links: {link_files})")

    legacy = departments / "marketing"
    check(legacy.is_symlink(), "a pre-existing flat department is migrated to a link")
    check((departments / "marketing-growth" / "marketing" / "AGENTS.md").is_file(),
          "the flat department's files moved into the new layout")

    before = sorted(str(p.relative_to(tmp)) for p in tmp.rglob("*"))
    for dept_id, specialty in built:
        bw.create_department_workspace(specialty, {"name": specialty, "emoji": "",
                                                  "head": specialty, "description": specialty}, answers)
    after = sorted(str(p.relative_to(tmp)) for p in tmp.rglob("*"))
    check(before == after, "a second build adds or removes nothing")
finally:
    import shutil
    shutil.rmtree(tmp, ignore_errors=True)

print("RESULT:", "PASS" if fail == 0 else "FAIL")
sys.exit(fail)
