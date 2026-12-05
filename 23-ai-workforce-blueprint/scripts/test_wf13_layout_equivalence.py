#!/usr/bin/env python3
"""WF-13: every department walk reaches the SAME verdict in both layouts.

Builds two throwaway boxes with identical content — one in the old flat layout
(``departments/<specialty>/``), one migrated (``departments/<department>/<specialty>/``
plus a relative symlink per specialty) — and runs the layout-sensitive scripts
against both. Any difference in a verdict is a failure.

    python3 test_wf13_layout_equivalence.py     # every line "ok", exit 0

Standard library only. Writes only under TMPDIR.
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import department_groups  # noqa: E402
from department_layout import iter_specialties  # noqa: E402

FILLED = "<!-- Filled from role-library role-slug=x dept=y content_sha=sha256:AA -->\n"
STUB = "# Role - how-to.md\n\n[Step 1 - to be personalized]\n[PENDING - FILL FROM LIBRARY]\n"

# specialty -> (role folder, how-to body)
SPECIALTIES = {
    "marketing": ("01-director-of-marketing", FILLED + "x" * 4000),
    "sales": ("01-head-of-sales", STUB),
    "general-task": ("01-generalist", FILLED + "y" * 4000),
    "podcast": ("01-director-of-podcast", FILLED + "z" * 4000),
}

FAILS = 0


def ok(name):
    print("ok %s" % name)


def bad(name, detail=""):
    global FAILS
    FAILS += 1
    print("FAIL %s%s" % (name, (" (" + detail + ")") if detail else ""))


def want_eq(name, left, right):
    if left == right:
        ok(name)
    else:
        bad(name, "old=%r new=%r" % (left, right))


def write_specialty(root: Path, specialty: str, role: str, body: str):
    role_dir = root / specialty / role
    role_dir.mkdir(parents=True, exist_ok=True)
    (role_dir / "how-to.md").write_text(body, encoding="utf-8")
    (root / specialty / "SOUL.md").write_text("# %s soul\n" % specialty, encoding="utf-8")


def build_old(base: Path) -> Path:
    depts = base / "old" / "departments"
    for specialty, (role, body) in SPECIALTIES.items():
        write_specialty(depts, specialty, role, body)
    return depts


def build_migrated(base: Path) -> Path:
    depts = base / "migrated" / "departments"
    for specialty, (role, body) in SPECIALTIES.items():
        department = department_groups.department_of(specialty)
        real = depts / department / specialty
        write_specialty(depts / department, specialty, role, body)
        depts.mkdir(parents=True, exist_ok=True)
        link = depts / specialty
        if not link.exists():
            os.symlink(os.path.join(department, specialty), link)
        assert real.is_dir()
    return depts


def load_module(name, filename):
    spec = importlib.util.spec_from_file_location(name, HERE / filename)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="wf13-layout-"))
    try:
        old = build_old(tmp)
        new = build_migrated(tmp)

        # 1. the one reader agrees on both fixtures
        rows_old = [(d, s) for d, s, _r in iter_specialties(old)]
        rows_new = [(d, s) for d, s, _r in iter_specialties(new)]
        want_eq("layout: specialty set identical", rows_old, rows_new)
        want_eq("layout: no department container leaks as a specialty",
                sorted(s for _d, s in rows_new), sorted(SPECIALTIES))

        # 2. backfill-build-state
        backfill = load_module("wf13_backfill", "backfill-build-state.py")
        want_eq("backfill: specialty_slugs",
                backfill.specialty_slugs(old), backfill.specialty_slugs(new))
        want_eq("backfill: roleLibraryStatus",
                backfill.detect_role_library_status(old),
                backfill.detect_role_library_status(new))
        want_eq("backfill: sopLibraryStatus",
                backfill.detect_sop_library_status(old),
                backfill.detect_sop_library_status(new))

        # 3. fill-pending-howtos
        fill = load_module("wf13_fill", "fill-pending-howtos.py")
        pend_old = sorted((d.name, r.name) for d, r in fill.pending_roles(old))
        pend_new = sorted((d.name, r.name) for d, r in fill.pending_roles(new))
        want_eq("fill-pending-howtos: pending role set", pend_old, pend_new)

        # 4. reconcile-role-floor (dry run prints its report)
        def reconcile_report(depts):
            out = subprocess.run(
                [sys.executable, str(HERE / "reconcile-role-floor.py"),
                 "--departments", str(depts)],
                capture_output=True, text=True, timeout=180, cwd=str(tmp))
            try:
                return json.loads(out.stdout)
            except Exception:
                return {"error": (out.stdout + out.stderr)[-400:]}

        rep_old = reconcile_report(old)
        rep_new = reconcile_report(new)
        for key in ("gap", "renamed", "conflicts"):
            want_eq("reconcile-role-floor: %s" % key, rep_old.get(key), rep_new.get(key))

        # 5. regenerate-dept-roster (dry run counts)
        roster = load_module("wf13_roster", "regenerate-dept-roster.py")
        counts_old = roster.regenerate_company(tmp / "old", dry_run=True)
        counts_new = roster.regenerate_company(tmp / "migrated", dry_run=True)
        want_eq("regenerate-dept-roster: counts", counts_old, counts_new)

        # 6. fleet-consolidation-receipt board (same box shape, both layouts)
        receipt = HERE.parent.parent / "scripts" / "fleet-consolidation-receipt.sh"

        def board(depts, label):
            box = tmp / ("box-" + label)
            target = box / "zero-human-company" / "acme" / "departments"
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(depts, target, symlinks=True)
            env = dict(os.environ, FCR_GROUPS=str(HERE.parent / "department-groups.json"))
            out = subprocess.run(["bash", str(receipt), "--workspace", str(box)],
                                 capture_output=True, text=True, timeout=180, env=env)
            return [ln for ln in out.stdout.splitlines()
                    if ln.startswith(("departments_shown:", "specialties_reachable:",
                                      "specialties_duplicated:", "custom_departments:"))]

        want_eq("receipt: board verdicts", board(old, "old"), board(new, "new"))

        # 7. repair/ensure-general-task-dept (dry run: finds the existing folder
        # in both layouts instead of planning a duplicate departments/general-task)
        skill = HERE.parent

        def ensure_verdict(depts, label):
            box = tmp / ("ensure-" + label)
            shutil.copytree(depts.parent, box, symlinks=True)
            out = subprocess.run(
                [sys.executable, str(HERE / "repair" / "ensure-general-task-dept.py"),
                 "--dry-run", "--json", "--workspace", str(box),
                 "--departments-dir", str(box / "departments"), "--skill-dir", str(skill)],
                capture_output=True, text=True, timeout=300)
            try:
                rep = json.loads(out.stdout)
            except Exception:
                return {"error": (out.stdout + out.stderr)[-300:]}
            return {k: rep.get(k) for k in ("department_created", "real_playbooks", "changed")}

        want_eq("ensure-general-task-dept: verdict",
                ensure_verdict(old, "old"), ensure_verdict(new, "new"))

        print("PASS" if FAILS == 0 else "FAILED %d" % FAILS)
        return 0 if FAILS == 0 else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
