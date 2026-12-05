#!/usr/bin/env python3
"""P-08 / R-11: the eight example requests go through routing TWICE each.

FABLE-PERSONA-ROUTING-REVIEW-20261205.md section 3a ran 23 requests through
the real persona selector by hand. Nothing in the repository repeated that
run, so every routing defect the review found (a ten-department name losing
its persona pool, a craft team tied into a leadership-only pool, a team and
its department disagreeing) shipped without a failing check. This file is
that run, frozen: each of the eight examples is filed under the TEAM and
under its DEPARTMENT, in a throwaway home with no keys and no network, on
the built-in fallback scorer.

Gates:
  * every run exits 0 and never prints a traceback;
  * requests that need a persona get a non-empty persona_id;
  * a craft team never lands in a leadership-only pool (pool > the 36
    personas carrying the leadership tag, and the winner is not
    leadership-only);
  * a team and its department agree: same persona for the email, call-script
    and podcast examples; the same narrow pool for bookkeeping filed under
    billing-finance, finance-legal and accounting (the P-01/F-22 ten-name
    path);
  * the department/team filter and the procedure catalog are above zero for
    finance-legal and accounting, so a ten-name identity can never quietly
    resolve to nothing again;
  * every ten-department identity and every team of the eight examples maps
    to a real department (never "custom") and carries domain tags.

Scoring is the fallback (heuristic) scorer: persona QUALITY is a floor here,
not what a keyed box produces. Only structure is asserted.

Run: python3 tests/unit/test_double_persona_routing.py
     (or: python3 -m pytest tests/unit/test_double_persona_routing.py -q)
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "23-ai-workforce-blueprint" / "scripts"
SELECTOR = SCRIPTS / "persona-selector-v2.py"
CATEGORIES = (REPO / "22-book-to-persona-coaching-leadership-system"
              / "persona-categories.json")

MARKETING_EMAIL = "Draft a marketing email announcing our spring promotion"
SALES_SCRIPT = "Write a sales call script for following up with a new lead"
PODCAST_EPISODE = "Plan a podcast episode about small business growth"
PRESENTATION_DECK = "Build a presentation deck for our quarterly review"
BOOKKEEPING = "Reconcile last month's bank statement"
MECHANICAL = "Restart the gateway service"

TEN_DEPARTMENTS = (
    "creative-media", "customer-success", "finance-legal",
    "leadership-planning", "marketing-growth", "operations-delivery",
    "personal-assistance", "quality-reliability", "sales-partnerships",
    "technology-automation",
)

# team -> the department that owns it (department-groups.json).
TEAM_HOME = {
    "marketing": "marketing-growth",
    "marketing-growth": "marketing-growth",
    "sales": "sales-partnerships",
    "sales-partnerships": "sales-partnerships",
    "podcast": "creative-media",
    "creative-media": "creative-media",
    "presentations": "creative-media",
    "billing-finance": "finance-legal",
    "finance-legal": "finance-legal",
    "accounting": "finance-legal",
    "openclaw-maintenance": "quality-reliability",
}

LEADERSHIP_TAG = "leadership"

_MODULES: dict = {}
_ROWS = None


def _load(name: str, path: Path):
    """Import a hyphenated script by path (the repo's own convention)."""
    if name in _MODULES:
        return _MODULES[name]
    if not path.is_file():
        _MODULES[name] = None
        return None
    spec = importlib.util.spec_from_file_location(name, str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    _MODULES[name] = module
    return module


def selector_module():
    return _load("p08_selector", SELECTOR)


def department_groups_module():
    return _load("p08_department_groups", SCRIPTS / "department_groups.py")


def sop_catalogs_module():
    return _load("p08_sop_catalogs", SCRIPTS / "sop_catalogs.py")


def catalog_rows():
    """Every SOP catalog row, derived once (see sop_catalogs.derive_rows)."""
    global _ROWS
    if _ROWS is None:
        module = sop_catalogs_module()
        _ROWS = module.derive_rows() if module is not None else []
    return _ROWS


def scrubbed(home: str) -> dict:
    """A minimal environment: no keys, no network hints, throwaway HOME."""
    return {
        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
        "HOME": home,
        "TMPDIR": home,
        "LANG": "C.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        "OPENCLAW_PLATFORM": "mac",
        "SCORING_MODE": "heuristic",
        "PERSONA_CATEGORIES_PATH": str(
            Path(home) / ".openclaw" / "workspace" / "data"
            / "coaching-personas" / "persona-categories.json"),
    }


class DoubleRouting(unittest.TestCase):
    """The eight examples, each filed under the team and its department."""

    @classmethod
    def setUpClass(cls):
        if shutil.which("python3") is None:
            raise unittest.SkipTest("python3 not on PATH")
        if not SELECTOR.is_file():
            raise unittest.SkipTest("persona-selector-v2.py not in this tree")
        if not CATEGORIES.is_file():
            raise unittest.SkipTest("persona-categories.json not in this tree")
        cls._home_dir = tempfile.TemporaryDirectory(prefix="p08-home-")
        cls.home = cls._home_dir.name
        seed = (Path(cls.home) / ".openclaw" / "workspace" / "data"
                / "coaching-personas")
        seed.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(CATEGORIES, seed / "persona-categories.json")
        cls.catalog = json.loads(CATEGORIES.read_text(encoding="utf-8"))
        cls.personas = cls.catalog.get("personas", {})

    @classmethod
    def tearDownClass(cls):
        cls._home_dir.cleanup()

    # -- helpers ---------------------------------------------------------

    def select(self, department: str, task: str) -> dict:
        """Run the real selector once; assert the process contract."""
        proc = subprocess.run(
            [sys.executable, "-I", "-B", str(SELECTOR),
             "--task", task, "--department", department,
             "--no-variety", "--skip-stickiness", "--no-record",
             "--format", "json"],
            capture_output=True, text=True, env=scrubbed(self.home),
            timeout=120,
        )
        self.assertEqual(
            proc.returncode, 0,
            "selector exited %d for department %r (stderr: %s)"
            % (proc.returncode, department, proc.stderr[-800:]))
        self.assertNotIn(
            "Traceback", proc.stdout + proc.stderr,
            "selector printed a traceback for department %r" % department)
        try:
            return json.loads(proc.stdout)
        except json.JSONDecodeError as exc:
            self.fail("selector did not emit JSON for department %r: %s"
                      % (department, exc))

    def persona_of(self, department: str, task: str) -> str:
        result = self.select(department, task)
        persona = result.get("persona_id")
        self.assertTrue(
            persona,
            "no persona for department %r (result: %s)"
            % (department, json.dumps(result)[:400]))
        return persona

    def persona_domains(self, persona: str) -> set:
        info = self.personas.get(persona) or {}
        return {t.strip().lower() for t in (info.get("domain") or [])}

    def dept_tags(self, department: str) -> list:
        module = selector_module()
        resolve = getattr(module, "_dept_tags", None) if module else None
        if resolve is None:
            self.fail(
                "persona-selector-v2.py has no _dept_tags(); a team or "
                "ten-department name cannot inherit its home department's "
                "filter (P-01)")
        return list(resolve(department) or [])

    def department_of(self, identity: str) -> str:
        module = department_groups_module()
        if module is None:
            self.fail("department_groups.py is missing from this tree")
        return module.department_of(identity)

    def procedure_rows(self, department: str) -> int:
        """Catalog rows owned by the department this identity belongs to."""
        home = self.department_of(department)
        self.assertNotEqual(home, "custom",
                            "%r resolves to no real department" % department)
        return sum(1 for row in catalog_rows()
                   if row["home_department"] == home)

    def assert_craft_pool(self, department: str, result: dict) -> None:
        """A craft team's pool is wider than the leadership tag and its
        winner is not a leadership-only persona."""
        pool = (result.get("funnel") or {}).get("pool")
        self.assertIsInstance(pool, int, "no funnel pool for %r" % department)
        leadership_only = {
            pid for pid, info in self.personas.items()
            if (info.get("domain") or []) and
            set(t.lower() for t in info["domain"]) == {LEADERSHIP_TAG}
        }
        self.assertGreater(
            pool, len(leadership_only),
            "leadership-only pool for craft team %r: pool=%d, "
            "leadership-only personas=%d"
            % (department, pool, len(leadership_only)))
        persona = result.get("persona_id")
        domains = self.persona_domains(persona)
        self.assertTrue(
            domains - {LEADERSHIP_TAG},
            "winner %r for craft team %r is leadership-only"
            % (persona, department))

    # -- 1/2/3: marketing email under marketing, marketing-growth, label --

    def test_01_marketing_email_under_team_and_departments(self):
        picked = {
            department: self.persona_of(department, MARKETING_EMAIL)
            for department in ("marketing", "marketing-growth",
                               "Marketing & Growth")
        }
        for department in ("marketing", "marketing-growth"):
            result = self.select(department, MARKETING_EMAIL)
            self.assert_craft_pool(department, result)
        self.assertEqual(
            picked["marketing"], picked["marketing-growth"],
            "team and department disagree for the marketing email: %s"
            % picked)

    # -- 4: sales call script under sales and sales-partnerships ----------

    def test_04_sales_call_script_under_team_and_department(self):
        team = self.persona_of("sales", SALES_SCRIPT)
        department = self.persona_of("sales-partnerships", SALES_SCRIPT)
        self.assertEqual(
            team, department,
            "sales and sales-partnerships disagree: %s vs %s"
            % (team, department))
        self.assert_craft_pool("sales", self.select("sales", SALES_SCRIPT))
        self.assert_craft_pool(
            "sales-partnerships",
            self.select("sales-partnerships", SALES_SCRIPT))

    # -- 5: podcast episode under podcast and creative-media --------------

    def test_05_podcast_episode_under_team_and_department(self):
        team = self.persona_of("podcast", PODCAST_EPISODE)
        department = self.persona_of("creative-media", PODCAST_EPISODE)
        self.assertEqual(
            team, department,
            "podcast and creative-media disagree: %s vs %s"
            % (team, department))
        self.assert_craft_pool("podcast", self.select("podcast", PODCAST_EPISODE))
        self.assert_craft_pool(
            "creative-media", self.select("creative-media", PODCAST_EPISODE))

    # -- 6: presentation deck, and NOT a leadership-only pool -------------

    def test_06_presentation_deck_not_leadership_only(self):
        result = self.select("presentations", PRESENTATION_DECK)
        self.assertTrue(result.get("persona_id"),
                        "no persona for presentations")
        self.assert_craft_pool("presentations", result)
        # A craft team must offer at least one non-leadership persona.
        tags = {t.strip().lower() for t in self.dept_tags("presentations")}
        self.assertTrue(tags, "presentations inherits no department filter")
        craft = [pid for pid, info in self.personas.items()
                 if (set(t.lower() for t in (info.get("domain") or []))
                     & tags) - {LEADERSHIP_TAG}]
        self.assertTrue(
            craft,
            "no non-leadership craft persona exists for presentations")

    # -- 7: bookkeeping under billing-finance, finance-legal, accounting --

    def test_07_bookkeeping_ten_name_path(self):
        filters = {}
        for department in ("billing-finance", "finance-legal", "accounting"):
            result = self.select(department, BOOKKEEPING)
            self.assertTrue(
                result.get("persona_id"),
                "no persona for bookkeeping under %r" % department)
            funnel = result.get("funnel") or {}
            filters[department] = funnel.get("category")
            self.assertIsInstance(
                filters[department], int,
                "no category filter reported for %r" % department)
            self.assertGreater(
                filters[department], 0,
                "empty department/team filter for %r" % department)
        self.assertEqual(
            len(set(filters.values())), 1,
            "a ten-department name routes to a different pool than its team: "
            "%s" % filters)
        for department in ("finance-legal", "accounting"):
            rows = self.procedure_rows(department)
            self.assertGreater(
                rows, 0,
                "the procedure filter for %r is empty (P-02/F-22 ten-name "
                "path regressed)" % department)

    # -- 8: mechanical job under openclaw-maintenance ---------------------

    def test_08_mechanical_job_needs_no_persona(self):
        result = self.select("openclaw-maintenance", MECHANICAL)
        self.assertTrue(
            result.get("no_persona_required"),
            "a mechanical job was given a persona workload: %s"
            % json.dumps(result)[:400])
        self.assertIsNone(result.get("persona_id"),
                          "mechanical job carried a persona_id")
        self.assertTrue(
            result.get("governance_persona_id"),
            "mechanical job has no oversight pointer")

    # -- the map every case above depends on ------------------------------

    def test_09_every_identity_has_a_real_home_and_a_filter(self):
        for identity in TEN_DEPARTMENTS:
            with self.subTest(identity=identity):
                self.assertEqual(
                    self.department_of(identity), identity,
                    "ten-department name %r does not resolve to itself"
                    % identity)
                self.assertTrue(
                    self.dept_tags(identity),
                    "ten-department name %r inherits no domain filter"
                    % identity)
        for team, home in TEAM_HOME.items():
            with self.subTest(team=team):
                self.assertEqual(
                    self.department_of(team), home,
                    "%r does not resolve to its home department %r"
                    % (team, home))
        for identity in TEN_DEPARTMENTS + tuple(TEAM_HOME):
            with self.subTest(identity=identity):
                self.assertNotEqual(
                    self.department_of(identity), "custom",
                    "%r resolves to custom, so it gets no team filter"
                    % identity)


if __name__ == "__main__":
    unittest.main(verbosity=2)
