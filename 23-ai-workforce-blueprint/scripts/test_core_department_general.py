#!/usr/bin/env python3
"""CORE-02: General is the eleventh department; each department names its head
and its soul card, and no folder moves.

Prove line (7D.3, CORE-02)::

    HOME=$(mktemp -d) python3 test_core_department_general.py

The card's proof, one case each:

  A. The consistency check passes with eleven and every floor specialty has
     exactly one home. Fails on main (which has ten groups and no `general`).
  B. Every department carries `agent` (its head's id) and `soul` (three
     standards and one voice line). Fails on main: no department has either.
  C. Zero planned moves and an unchanged completion hash on a tree already in
     the ten-department layout. The tree is the REAL committed
     department-groups/ layout with a General Task folder under
     operations-delivery; plan_moves() sees nothing to move, plan_repairs()
     sees nothing to repair, --check exits 0, and the completion digest for
     versions 1, 2 and 3 is byte-identical before and after a --check.
  D. Old paths still resolve: department_of('general-task') is the REAL folder
     (operations-delivery), owner_of('general-task') is `general`, and every
     specialty the committed map carries resolves to a real department — no
     specialty silently became "custom".

Negative control (mutation proof, run here, no file touched):
  E. Removing `general` from the map, or restoring `general-task` to
     Operations & Delivery's specialties while General also lists it, makes the
     one-home rule fire. The check is proven to be a check.

Nothing here writes outside a temporary directory. HOME is set by the caller's
`HOME=$(mktemp -d)`; this file never reads the live OpenClaw tree.
"""
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent
REPO = SKILL.parent
FRAGMENTS = SKILL / "department-groups.d"
GROUPS_JSON = SKILL / "department-groups.json"
GATE = HERE / "qc-assert-repo-consistency.py"
LAYOUT_PY = HERE / "department_layout.py"
COMPLETION = HERE / "workforce_completion.py"
MIGRATE = HERE / "migrate-departments-to-ten.py"
LAYOUT_TREE = SKILL / "department-groups"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


groups = _load("core02_department_groups", HERE / "department_groups.py")
layout = _load("core02_department_layout", LAYOUT_PY)
wc = _load("core02_workforce_completion", COMPLETION)

COMMITTED = json.loads(GROUPS_JSON.read_text(encoding="utf-8"))["departments"]
FRAGMENT_IDS = sorted(
    json.loads(p.read_text(encoding="utf-8"))["id"]
    for p in FRAGMENTS.glob("*.json"))
FLOOR = _load("core02_department_floor", HERE / "department-floor.py")
NAMING = FLOOR.load_naming_map()
FLOOR_IDS = sorted(
    set(FLOOR.mandatory_ids(NAMING))
    | set(FLOOR.universal_primary_vertical_departments(NAMING))
    | {"master-orchestrator"})


def _gate_json(skill_dir):
    """Run the real consistency gate and return its JSON."""
    proc = subprocess.run(
        [sys.executable, "-B", str(GATE), "--skill-dir", str(skill_dir),
         "--only", "consistency", "--json"],
        capture_output=True, text=True, timeout=900)
    try:
        return proc.returncode, json.loads(proc.stdout)["consistency"]
    except (ValueError, KeyError):
        return proc.returncode, {"summary": {}, "failures": [(proc.stderr[-800:],)]}


def _copy_skill(tmp):
    """A sandbox copy of the skill, with the sibling PA library linked."""
    root = Path(tmp) / "repo"
    target = root / "23-ai-workforce-blueprint"
    target.parent.mkdir(parents=True, exist_ok=True)
    import shutil
    shutil.copytree(SKILL, target, symlinks=True,
                    ignore=shutil.ignore_patterns("__pycache__"))
    if (REPO / "42-personal-assistant-library").is_dir():
        (root / "42-personal-assistant-library").symlink_to(
            REPO / "42-personal-assistant-library")
    shared = root / "shared-utils"
    shared.mkdir(parents=True, exist_ok=True)
    policy = REPO / "shared-utils" / "ceo_execution_policy.py"
    if policy.is_file():
        (shared / "ceo_execution_policy.py").write_bytes(policy.read_bytes())
    return target


def _home_failure_owner(failures):
    """The (dept, category, detail) rows whose category is a home violation."""
    return [f for f in failures
            if len(f) >= 3 and f[1] == "TEN-SPECIALTY-HOME"]


class TestElevenDepartments(unittest.TestCase):

    # ── A. eleven groups, one home each, the gate passes ──────────────────────
    def test_A_gate_passes_with_eleven_and_one_home_per_specialty(self):
        self.assertEqual(sorted(COMMITTED), FRAGMENT_IDS,
                         "the merged map and the committed fragments disagree")
        self.assertEqual(len(COMMITTED), len(FRAGMENT_IDS))
        self.assertGreaterEqual(len(COMMITTED), 11,
                                "eleven departments are the whole point of CORE-02")
        self.assertIn("general", COMMITTED,
                      "the General department is missing from the committed map")

        homes = {}
        for dept_id, card in COMMITTED.items():
            for specialty in card.get("specialties") or []:
                homes.setdefault(specialty, []).append(dept_id)
        for specialty in FLOOR_IDS:
            self.assertEqual(len(homes.get(specialty, [])), 1,
                             "floor specialty %r must have exactly one home, got %r"
                             % (specialty, homes.get(specialty)))
        self.assertEqual(COMMITTED["general"]["specialties"], ["general-task"],
                         "General's one specialty must be General Task")
        self.assertNotIn("general-task",
                         COMMITTED["operations-delivery"]["specialties"],
                         "General Task must have moved off Operations & Delivery's list")

        rc, verdict = _gate_json(SKILL)
        summary = verdict.get("summary") or {}
        if summary:
            self.assertEqual(summary.get("ten_department_count"), len(FRAGMENT_IDS))
            self.assertEqual(summary.get("specialties_homed"),
                             summary.get("specialties_expected"))
        self.assertEqual(rc, 0, "the consistency gate must pass with eleven: %r"
                         % (verdict.get("failures"),))

    # ── B. every department names its head and its soul ───────────────────────
    def test_B_every_department_names_its_agent_and_its_soul(self):
        for dept_id, card in COMMITTED.items():
            with self.subTest(department=dept_id):
                agent = card.get("agent")
                self.assertIsInstance(agent, str)
                self.assertTrue(agent.strip(),
                                "%s carries no head id" % dept_id)
                self.assertTrue(agent.startswith("dept-"),
                                "%s head %r is not a department agent id"
                                % (dept_id, agent))
                soul = card.get("soul")
                self.assertIsInstance(soul, dict, "%s carries no soul card" % dept_id)
                standards = soul.get("standards")
                self.assertIsInstance(standards, list)
                self.assertEqual(len(standards), 3,
                                 "%s must carry exactly three standards, got %r"
                                 % (dept_id, standards))
                self.assertTrue(all(isinstance(s, str) and s.strip() for s in standards))
                self.assertEqual(len(set(standards)), 3,
                                 "%s repeats a standard" % dept_id)
                voice = soul.get("voice")
                self.assertIsInstance(voice, str)
                self.assertTrue(voice.strip(), "%s carries no voice line" % dept_id)
                self.assertNotIn("\n", voice.strip(),
                                 "%s voice must be one line" % dept_id)
        self.assertEqual(COMMITTED["general"]["agent"], "dept-general-task",
                         "the General head keeps the id both repositories use")
        heads = [c["agent"] for c in COMMITTED.values()]
        self.assertEqual(len(set(heads)), len(heads),
                         "two departments claim the same head: %r" % heads)

    # ── C. zero planned moves, unchanged completion hash ──────────────────────
    def test_C_zero_planned_moves_and_unchanged_completion_hash(self):
        self.assertTrue(LAYOUT_TREE.is_dir() and any(LAYOUT_TREE.iterdir()),
                        "the committed department-groups/ tree is missing")
        migrate = _load("core02_migrate", MIGRATE)

        # A real ten-layout departments tree, built from the committed layout.
        # General Task's folder stays under operations-delivery: that is the
        # folder that exists on every box, and CORE-02 moves nothing.
        with tempfile.TemporaryDirectory() as tmp:
            departments = Path(tmp) / "departments"
            departments.mkdir()
            # One real folder per committed specialty, inside its PHYSICAL
            # department (so General Task lands under operations-delivery), plus
            # the relative old-path link every migrated box carries. There is NO
            # departments/general/ folder: the General department's one folder is
            # General Task's, and it does not move (7D.2, "Its folder does not
            # move on an existing box"). The repo-side department-groups/general/
            # is the skill tree, a different tree, checked by case A.
            for dept_id, card in COMMITTED.items():
                for specialty in card.get("specialties") or []:
                    home = groups.department_of(specialty)
                    self.assertNotEqual(home, "custom")
                    real = departments / home / specialty
                    real.mkdir(parents=True, exist_ok=True)
                    (real / "SOP.md").write_text("## SOP\nbody of %s\n" % specialty,
                                                 encoding="utf-8")
                    (real / "MEMORY.md").write_text("notes for %s\n" % specialty,
                                                    encoding="utf-8")
                    old = departments / specialty
                    if not old.is_symlink() and not old.is_dir():
                        old.symlink_to(Path(home) / specialty,
                                       target_is_directory=True)
            # A specialty whose physical home IS its own name sits at that path
            # directly and needs no link; either way every old path resolves.
            general_task = departments / "operations-delivery" / "general-task"
            self.assertTrue(general_task.is_dir(),
                            "General Task's real folder must stay under "
                            "operations-delivery")
            self.assertFalse((departments / "general").exists(),
                             "CORE-02 creates no departments/general/ folder on a box")
            old_general_task = departments / "general-task"
            self.assertTrue(old_general_task.is_symlink(),
                            "the old General Task path must still resolve")
            self.assertEqual(old_general_task.resolve(), general_task.resolve(),
                             "the old General Task path must point at its real folder")

            moves = migrate.plan_moves(departments)
            repairs = migrate.plan_repairs(departments)
            self.assertEqual(moves, [], "CORE-02 must plan ZERO moves, got %r" % (moves,))
            self.assertEqual(repairs, [], "CORE-02 must plan ZERO repairs, got %r"
                             % (repairs,))

            before = {str(v): wc.artifact_digest(departments, v) for v in (1, 2, 3)}
            # v3 drops every runtime file name, so a tree whose MD files are all
            # MEMORY/SOP files can legitimately digest to None at v3. Compare the
            # versions that produced a digest; require at least v1 and v2.
            compared = {k: v for k, v in before.items() if v}
            self.assertGreaterEqual(len(compared), 2,
                                    "too few completion digest versions produced a "
                                    "digest: %r" % (before,))

            proc = subprocess.run(
                [sys.executable, "-B", str(MIGRATE), "--departments", str(departments),
                 "--check"],
                capture_output=True, text=True, timeout=300,
                env=dict(os.environ, HOME=tmp))
            self.assertEqual(proc.returncode, 0,
                             "migrate --check must exit 0 on the ten-layout tree "
                             "(0 = nothing to move): %s%s"
                             % (proc.stdout[-600:], proc.stderr[-600:]))
            self.assertIn("nothing to move", proc.stdout)

            after = {str(v): wc.artifact_digest(departments, v) for v in (1, 2, 3)}
            self.assertEqual({k: after[k] for k in compared}, compared,
                             "the completion hash changed on a tree already in the "
                             "ten-department layout: before=%r after=%r"
                             % (before, after))

    # ── D. old paths still resolve ────────────────────────────────────────────
    def test_D_old_paths_still_resolve(self):
        self.assertEqual(groups.department_of("general-task"), "operations-delivery",
                         "General Task's FOLDER must stay where it is (no move)")
        self.assertEqual(groups.department_of("operations-delivery"),
                         "operations-delivery")
        self.assertEqual(groups.department_of("general"), "general")
        self.assertEqual(groups.owner_of("general-task"), "general",
                         "General Task's WORK must belong to the General department")
        self.assertEqual(groups.owner_of("general"), "general")
        self.assertEqual(groups.department_of("nosuchspecialty"), "custom")

        # Every specialty the committed map carries resolves to a real
        # department, never "custom": a specialty that fell to custom would be
        # silently re-filed on the next build.
        known = set(COMMITTED)
        for key in groups.LISTS:
            for dept_id, card in COMMITTED.items():
                for identity in card.get(key) or []:
                    resolved = groups.owner_of(identity)
                    with self.subTest(identity=identity, key=key):
                        self.assertIn(resolved, known,
                                      "%s identity %r resolved to %r"
                                      % (key, identity, resolved))
        # And the physical answer is a real department id for every specialty.
        for specialty in FLOOR_IDS:
            self.assertIn(groups.department_of(specialty),
                          known | {"custom"},
                          "%r resolved to an unknown department" % specialty)
            self.assertNotEqual(groups.department_of(specialty), "custom",
                                "floor specialty %r became custom" % specialty)

        # department_layout agrees: the general/ folder is a real container.
        self.assertTrue(layout.is_department_container(LAYOUT_TREE / "general"),
                        "department-groups/general/ must read as a department container")

    # ── E. the one-home rule is a real check (mutation proof) ─────────────────
    def test_E_the_home_rule_actually_fires(self):
        with tempfile.TemporaryDirectory() as tmp:
            sandbox = _copy_skill(tmp)
            map_path = sandbox / "department-groups.json"
            data = json.loads(map_path.read_text(encoding="utf-8"))
            data["departments"]["operations-delivery"]["specialties"].append(
                "general-task")
            map_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
            rc, verdict = _gate_json(sandbox)
            homes = _home_failure_owner(verdict.get("failures") or [])
            self.assertEqual(rc, 5,
                             "two homes for general-task must fail the gate, rc=%r" % rc)
            self.assertTrue(any("general-task" in str(f) for f in homes),
                            "the two-home failure must name general-task: %r" % (homes,))

        with tempfile.TemporaryDirectory() as tmp:
            sandbox = _copy_skill(tmp)
            map_path = sandbox / "department-groups.json"
            data = json.loads(map_path.read_text(encoding="utf-8"))
            dropped = data["departments"].pop("general")
            map_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
            rc, verdict = _gate_json(sandbox)
            self.assertEqual(rc, 5,
                             "a dropped department must fail the gate, rc=%r" % rc)
            self.assertIn("general-task",
                          " ".join(str(f) for f in (verdict.get("failures") or [])),
                          "dropping `general` must name the homeless specialty; "
                          "dropped card was %r" % (dropped.get("id"),))

        with tempfile.TemporaryDirectory() as tmp:
            sandbox = _copy_skill(tmp)
            map_path = sandbox / "department-groups.json"
            data = json.loads(map_path.read_text(encoding="utf-8"))
            del data["departments"]["marketing-growth"]["soul"]
            map_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
            rc, verdict = _gate_json(sandbox)
            self.assertEqual(rc, 5,
                             "a department with no soul card must fail the gate, rc=%r"
                             % rc)
            self.assertIn("DEPARTMENT-SOUL",
                          " ".join(str(f) for f in (verdict.get("failures") or [])),
                          "the missing-soul failure must be reported")


if __name__ == "__main__":
    unittest.main(verbosity=2)
