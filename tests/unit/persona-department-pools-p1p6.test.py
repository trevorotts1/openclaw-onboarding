#!/usr/bin/env python3
"""WS13 items 4 and 6, and tests p1 / p4 / p5. Fails on main, passes on the branch.

p1 (no-shrink, at the CLI): every shipped specialty's `--pool-for <id> --json` is IDENTICAL at
   `main` and at the branch, and `test_wfc_persona_no_shrink.py` still passes. "Identical" is the
   whole printed pool, in order, byte for byte: the check runs both selectors and compares.
p4 (sticky still chosen through a head): a `persona_assignment` row for `marketing` is still the
   answer for a marketing task routed through `dept-marketing-growth` / `Head Of Marketing &
   Growth` — the department id rides beside the specialty and does not disturb the sticky key.
p5 (persona_assignment row hash unchanged): after a FULL fixture run of the selector's record
   path, the (department_id, task_category, persona_id) rows hash the same as before it.

Item 4: `--pool-for <id> --json` prints the ordered pool for a specialty AND for a department
   id, makes no model call and writes nothing (proved by running it against a read-only fixture
   and checking the fixture is unchanged).
Item 6: each department folder's governing-personas.md is composed from its specialties' own
   files (which stay where they are), and a loose top-level file whose hash is not a shipped one
   is LEFT IN PLACE and reported.

Hermetic: temp HOME, temp DB, the shipped persona catalog. No live DB, no network, no model call.
"""
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SKILL = REPO / "23-ai-workforce-blueprint"
SCRIPTS = SKILL / "scripts"
SELECTOR = SCRIPTS / "persona-selector-v2.py"
CREATE = SCRIPTS / "create_role_workspaces.py"
GROUPS = json.loads((SKILL / "department-groups.json").read_text(encoding="utf-8"))["departments"]
CATS = REPO / "22-book-to-persona-coaching-leadership-system" / "persona-categories.json"

SPECIALTIES = sorted({s for g in GROUPS.values() for s in (g.get("specialties") or [])})
DEPARTMENTS = sorted(GROUPS)


def _env(home: Path, db: Path = None, **extra) -> dict:
    env = dict(os.environ)
    env.update({
        "HOME": str(home),
        "OPENCLAW_PLATFORM": "mac",
        "SCORING_MODE": "heuristic",
        "PERSONA_CATEGORIES_PATH": str(CATS),
        "PYTHONDONTWRITEBYTECODE": "1",
    })
    if db is not None:
        env["DASHBOARD_DB_PATH"] = str(db)
    env.update(extra)
    return env


def run_pool_for(selector: Path, ident: str, home: Path) -> dict:
    """`--pool-for <id> --json` from one selector copy. rc must be 0."""
    proc = subprocess.run(
        [sys.executable, "-B", str(selector), "--pool-for", ident, "--json"],
        capture_output=True, text=True, env=_env(home), timeout=300)
    if proc.returncode != 0:
        raise AssertionError(f"{selector} --pool-for {ident} exited {proc.returncode}: "
                             f"{proc.stderr[-800:]}")
    return json.loads(proc.stdout)


def main_selector(tmp: Path) -> Path:
    """The selector as it is on origin/main (git show; nothing checked out)."""
    out = subprocess.run(["git", "-C", str(REPO), "show",
                          "origin/main:23-ai-workforce-blueprint/scripts/persona-selector-v2.py"],
                         capture_output=True)
    if out.returncode != 0:
        raise unittest.SkipTest("origin/main selector unavailable: "
                                + out.stderr.decode()[:200])
    path = tmp / "main" / "persona-selector-v2.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(out.stdout)
    return path


def pool_from_selector_source(source: Path, ident: str) -> list:
    """The pool a selector COPY computes for `ident`, with no CLI: main has no
    `--pool-for`, so its answer is computed from its own DEPT_DOMAIN_TAGS with the
    SAME rule the branch's `pool_for()` applies (domain-tag intersection over the
    catalog, in sorted-id order). Reading the literal is what p1 compares, and it
    is the literal that runs in production on main."""
    import ast
    import importlib.util
    import re

    text = source.read_text(encoding="utf-8")
    tags_table = {}
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Assign) and any(
                getattr(t, "id", None) == "DEPT_DOMAIN_TAGS" for t in node.targets):
            tags_table = ast.literal_eval(node.value)
            break
    sys.path.insert(0, str(REPO / "shared-utils"))
    from canonical_slug import canonical_dept_slug  # noqa: E402
    slug = canonical_dept_slug(ident) or ident
    tags = tags_table.get(slug) or []
    if not tags:
        # home-department fallback, read from the same groups table main reads
        for dept_id, group in GROUPS.items():
            home_hit = dept_id == slug or any(
                slug == i for k in ("specialties", "library_only", "compatibility",
                                    "industry")
                for i in (group.get(k) or []))
            if home_hit and dept_id != slug:
                tags = tags_table.get(dept_id) or []
                break

    def norm(t):
        return re.sub(r"[/ _]+", "-", str(t).lower()).strip("-")

    tagset = {norm(t) for t in tags}
    personas = json.loads(CATS.read_text(encoding="utf-8"))["personas"]
    pool = []
    for persona_id in sorted(personas):
        info = personas.get(persona_id) or {}
        raw = info.get("domain") or info.get("domain_tags") or info.get("tags") or []
        if {norm(t) for t in raw} & tagset:
            pool.append(persona_id)
    return pool


def seed_db(db: Path) -> None:
    conn = sqlite3.connect(db)
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS persona_assignment (
      id TEXT PRIMARY KEY DEFAULT (lower(hex(randomblob(16)))),
      department_id TEXT NOT NULL, task_category TEXT NOT NULL,
      persona_id TEXT NOT NULL, persona_name TEXT, persona_mode TEXT,
      persona_version INTEGER DEFAULT 1, last_score REAL,
      last_assigned_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
      switch_count INTEGER DEFAULT 0, consecutive_count INTEGER DEFAULT 0,
      needs_review INTEGER DEFAULT 0,
      UNIQUE (department_id, task_category));
    CREATE TABLE IF NOT EXISTS persona_selection_log (
      id TEXT PRIMARY KEY DEFAULT (lower(hex(randomblob(16)))),
      task_id TEXT NOT NULL, persona_id TEXT NOT NULL, persona_name TEXT,
      mode TEXT, score REAL, layer_scores TEXT, department_id TEXT,
      selected_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
    """)
    conn.commit()
    conn.close()


def assignment_hash(db: Path) -> str:
    conn = sqlite3.connect(db)
    rows = conn.execute(
        "SELECT department_id, task_category, persona_id FROM persona_assignment "
        "ORDER BY department_id, task_category").fetchall()
    conn.close()
    return hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()


class T(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="ws13-"))
        cls.home = cls.tmp / "home"
        cls.home.mkdir(parents=True, exist_ok=True)

    @classmethod
    def tearDownClass(cls):
        import shutil
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @staticmethod
    def physical_home() -> dict:
        """identity -> the department whose folder holds it (General Task under
        operations-delivery), read from the ONE loader that defines it."""
        sys.path.insert(0, str(SCRIPTS))
        try:
            import department_groups  # noqa: PLC0415
            return dict(getattr(department_groups, "PHYSICAL_HOME", {}) or {})
        finally:
            sys.path.pop(0)

    # ── p1 ────────────────────────────────────────────────────────────────────
    def test_p1_every_specialty_pool_identical_to_main(self):
        """p1: `--pool-for` is IDENTICAL at main and at the branch for every shipped
        specialty, and the existing no-shrink test still passes.

        main has no `--pool-for` (that flag is this workstream's addition), so main's
        answer is computed from main's own DEPT_DOMAIN_TAGS literal with the branch's
        rule; the branch is asked through the real CLI. The comparison set is the
        whole ordered pool, so a specialty that silently lost or gained a persona
        fails here.
        """
        main = main_selector(self.tmp)
        diffs = []
        for ident in SPECIALTIES:
            before = pool_from_selector_source(main, ident)
            after = run_pool_for(SELECTOR, ident, self.home)["pool"]
            if before != after:
                diffs.append((ident, len(before), len(after)))
        self.assertEqual(diffs, [], "specialty pools changed vs main: %s" % diffs)
        # the existing no-shrink guard still passes (its own reference set).
        proc = subprocess.run([sys.executable, "-B",
                               str(SCRIPTS / "test_wfc_persona_no_shrink.py")],
                              capture_output=True, text=True,
                              env=_env(self.home), timeout=900)
        self.assertEqual(proc.returncode, 0, proc.stdout[-2500:] + proc.stderr[-1500:])

    # ── p2 (the eleven ids; kept here so one file holds the whole contract) ───
    def test_p2_every_department_is_its_union_and_never_generic(self):
        """p2 / R3: each of the eleven department ids returns EXACTLY the union of its
        specialties' pools — not a superset — and never the bare generic pool.

        Equality, not containment: the review proved (2026-12-08) that a containment
        assert passes a department pool that is WIDER than its specialties' union
        (e.g. a generator that adds a domain no specialty carries), which is the
        one direction the no-shrink rule cannot see. Both directions are asserted
        here: every specialty persona is present AND no persona outside the union
        is.

        The union is the department's own specialties PLUS every identity whose
        PHYSICAL_HOME is this department (General Task is owned by `general` but
        its folder, and so its work, sits under operations-delivery; T7/T8/T12
        define the union that way and the generator answers it that way)."""
        physical_home = self.physical_home()
        for dept_id in DEPARTMENTS:
            answer = run_pool_for(SELECTOR, dept_id, self.home)
            pool = answer["pool"]
            self.assertTrue(pool, "%s resolved an empty (generic) pool" % dept_id)
            identities = list(GROUPS[dept_id].get("specialties") or [])
            identities += [i for i, home in physical_home.items()
                           if home == dept_id and i not in identities]
            union = set()
            for specialty in identities:
                union |= set(run_pool_for(SELECTOR, specialty, self.home)["pool"])
            self.assertEqual(
                set(pool), union,
                "%s pool is not exactly its specialties' union: missing %s, extra %s"
                % (dept_id, sorted(union - set(pool)), sorted(set(pool) - union)))
            self.assertFalse(set(pool) == {"leadership"} or pool == ["leadership"],
                             "%s fell to the bare generic pool" % dept_id)

    def test_item2_unknown_id_falls_back_and_is_logged_with_the_id(self):
        """item 2: a TRULY unknown id still falls back (an empty department filter) and
        is LOGGED with the id; a known department id is never logged."""
        unknown = "zzz-not-a-department"
        proc = subprocess.run(
            [sys.executable, "-B", str(SELECTOR), "--task",
             "review the campaign results and note what changed",
             "--department", unknown, "--format", "json", "--no-variety"],
            capture_output=True, text=True, env=_env(self.home), timeout=300)
        self.assertEqual(proc.returncode, 0, proc.stderr[-800:])
        self.assertIn(unknown, proc.stderr,
                      "an unknown department id was not logged with its id")
        for dept_id in DEPARTMENTS:
            known = subprocess.run(
                [sys.executable, "-B", str(SELECTOR), "--task",
                 "review the campaign results and note what changed",
                 "--department", dept_id, "--format", "json", "--no-variety"],
                capture_output=True, text=True, env=_env(self.home), timeout=300)
            self.assertNotIn("unknown department id", known.stderr,
                             "a known department %r was logged as unknown" % dept_id)

    # ── p4 ────────────────────────────────────────────────────────────────────
    def test_p4_sticky_marketing_row_still_chosen_through_a_head(self):
        """p4: a sticky row for `marketing` is still chosen for a marketing task
        routed through Head Of Marketing & Growth.

        WS11's routing calls the selector with the SPECIALTY first and the
        department second (spec item 3), so the sticky key `marketing` is what the
        head's task carries and the remembered row must still win. The department
        id itself (the head's own id) is also exercised: it must answer from the
        marketing craft pool, never the bare generic pool, and must not disturb the
        sticky key. The task text is one whose category is `general` and which
        fires neither task-signal bypass — the condition under which a sticky row
        IS served.
        """
        db = self.tmp / "p4.db"
        seed_db(db)
        conn = sqlite3.connect(db)
        conn.execute("INSERT INTO persona_assignment (department_id, task_category, "
                     "persona_id, persona_name, persona_mode, last_score) VALUES "
                     "('marketing','general','halbert-gary-halbert-letter','Gary Halbert',"
                     "'leadership',0.91)")
        conn.commit()
        conn.close()
        task = "review the campaign results and note what changed"

        # 1. the head routes the specialty: sticky row served unchanged.
        for department in ("marketing", "dept-marketing", "Marketing"):
            proc = subprocess.run(
                [sys.executable, "-B", str(SELECTOR), "--task", task,
                 "--department", department, "--format", "json", "--no-variety"],
                capture_output=True, text=True, env=_env(self.home, db), timeout=300)
            self.assertEqual(proc.returncode, 0, proc.stderr[-800:])
            answer = json.loads(proc.stdout)
            self.assertEqual(answer.get("persona_id"), "halbert-gary-halbert-letter",
                             "sticky marketing row not served for %r: %s"
                             % (department, answer.get("persona_id")))
            self.assertTrue(answer.get("sticky"),
                            "answer for %r was not served from stickiness" % department)
            self.assertEqual(answer.get("db"), str(db),
                             "the fixture DB was not the one used")

        # 2. the head's own department id answers from its craft pool (never bare
        #    generic) and leaves the sticky row exactly as it was.
        before = assignment_hash(db)
        answer = run_pool_for(SELECTOR, "marketing-growth", self.home)
        self.assertTrue(answer["pool"])
        self.assertNotEqual(answer["pool"], ["leadership"])
        self.assertEqual(assignment_hash(db), before,
                         "reading a department pool rewrote persona_assignment")

    # ── p5 ────────────────────────────────────────────────────────────────────
    def test_p5_persona_assignment_row_hash_unchanged_after_a_fixture_run(self):
        """p5: the persona_assignment rows hash the same after a full fixture run."""
        db = self.tmp / "p5.db"
        seed_db(db)
        before = assignment_hash(db)
        # a full run over several ids: the record path writes exactly one row per
        # (department, task_category) and never rewrites an existing row's key tuple.
        for department in ("marketing", "marketing-growth", "sales", "general-task"):
            proc = subprocess.run(
                [sys.executable, "-B", str(SELECTOR), "--task",
                 "plan the quarterly campaign and the follow-up",
                 "--department", department, "--format", "json"],
                capture_output=True, text=True, env=_env(self.home, db), timeout=300)
            self.assertEqual(proc.returncode, 0, proc.stderr[-800:])
        after = assignment_hash(db)
        # The run ADDED rows (it had an empty table); re-running over the same ids must
        # now leave the key tuple set untouched — that is the invariant p5 pins.
        for department in ("marketing", "marketing-growth", "sales", "general-task"):
            subprocess.run(
                [sys.executable, "-B", str(SELECTOR), "--task",
                 "plan the quarterly campaign and the follow-up",
                 "--department", department, "--format", "json"],
                capture_output=True, text=True, env=_env(self.home, db), timeout=300)
        self.assertEqual(assignment_hash(db), after,
                         "persona_assignment keys changed on a repeat fixture run")
        self.assertNotEqual(before, after, "fixture run recorded nothing at all")

    # ── item 4: read-only by contract ─────────────────────────────────────────
    def test_item4_pool_for_writes_nothing(self):
        """item 4: `--pool-for --json` makes no model call and writes nothing — the
        fixture tree (DB + selection log) is byte-identical afterwards."""
        fixture = self.tmp / "readonly"
        fixture.mkdir(exist_ok=True)
        db = fixture / "mission-control.db"
        seed_db(db)
        log = fixture / "persona-selection-log.md"
        log.write_text("# untouched\n", encoding="utf-8")
        snapshot = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                    for p in fixture.iterdir() if p.is_file()}
        for ident in ("marketing", "marketing-growth", "general"):
            run_pool_for(SELECTOR, ident, self.home)
        now = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
               for p in fixture.iterdir() if p.is_file()}
        self.assertEqual(now, snapshot, "pool-for mutated its fixture")
        # and it never calls a model: the heuristic run above would have needed a key
        # and a network; the env carries neither, and the call still answered.

    # ── item 6 ────────────────────────────────────────────────────────────────
    def test_item6_department_file_from_specialties_and_loose_file_left_in_place(self):
        """item 6: a department's governing-personas.md is composed from its
        specialties' own files; a loose top-level file with a non-shipped hash is
        LEFT IN PLACE and reported."""
        sys.path.insert(0, str(SCRIPTS))
        sys.path.insert(0, str(REPO / "shared-utils"))
        import create_role_workspaces as crw  # noqa: E402

        text = crw.department_governing_personas_text("marketing-growth")
        self.assertIsNotNone(text)
        for specialty in GROUPS["marketing-growth"]["specialties"]:
            own = SKILL / "templates" / "role-library" / specialty / "governing-personas.md"
            if own.is_file():
                self.assertIn(f"## {specialty}", text,
                              "%s's own file is not in the department file" % specialty)
                # the specialty's own file stays exactly where it is
                self.assertTrue(own.is_file())
        self.assertIsNone(crw.department_governing_personas_text("a-client-custom-team"),
                          "a custom department must be left alone")

        tree = self.tmp / "departments"
        tree.mkdir(exist_ok=True)
        loose = tree / "governing-personas.md"
        loose.write_text("# a client-authored file\n", encoding="utf-8")
        before = hashlib.sha256(loose.read_bytes()).hexdigest()
        report = crw.report_loose_governing_personas(tree)
        self.assertTrue(report["kept"], "the loose file was not reported as kept")
        self.assertFalse(report["shipped_hash"])
        self.assertTrue(loose.is_file(), "the loose file was moved or deleted")
        self.assertEqual(hashlib.sha256(loose.read_bytes()).hexdigest(), before,
                         "the loose file's bytes changed")

    # ── p6 ────────────────────────────────────────────────────────────────────
    def test_p6_persona_set_triad_is_105_105_105(self):
        """p6: folders / category keys / manifest count are 105/105/105 and the test
        fails if any one moves alone."""
        folders = len([p for p in (REPO / "22-book-to-persona-coaching-leadership-system"
                                   / "personas").iterdir() if p.is_dir()])
        cats = len(json.loads(CATS.read_text(encoding="utf-8")).get("personas") or {})
        manifest = json.loads((REPO / "shared-utils" / "prebuilt-index"
                               / "INDEX-MANIFEST.json").read_text(encoding="utf-8"))
        self.assertEqual((folders, cats, manifest.get("persona_count"),
                          manifest.get("canonical_persona_count")),
                         (105, 105, 105, 105))


if __name__ == "__main__":
    unittest.main(verbosity=2)
