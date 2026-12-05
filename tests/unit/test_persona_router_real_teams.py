#!/usr/bin/env python3
"""P-07: PERSONA-ROUTER.md lists every catalog persona and names only real teams.

  * the persona identifiers in PERSONA-ROUTER.md equal the catalog exactly
    (105 today, 0 outside it, 0 missing, no duplicates);
  * no `*-dept/` folder name appears (those are not teams);
  * every team named under a domain is a department id or specialty id in
    department-groups.json;
  * the committed file is byte-identical to what gen-persona-router.py makes;
  * the box reflex (CORE_UPDATES.md) is one path: card persona, then the
    selector with the team name, then raw search only if the selector is missing.

Run: python3 tests/unit/test_persona_router_real_teams.py
"""
import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SKILL = REPO / "22-book-to-persona-coaching-leadership-system"
ROUTER = (SKILL / "PERSONA-ROUTER.md").read_text(encoding="utf-8")
CATS = json.loads((SKILL / "persona-categories.json").read_text(encoding="utf-8"))["personas"]
GROUPS = json.loads((REPO / "23-ai-workforce-blueprint" / "department-groups.json").read_text(encoding="utf-8"))["departments"]


class PersonaRouter(unittest.TestCase):
    def test_every_persona_listed_once(self):
        ids = re.findall(r"^- `([^`]+)`", ROUTER, re.M)
        self.assertEqual(len(ids), len(set(ids)), "duplicate persona line")
        self.assertEqual(set(ids) - set(CATS), set(), "persona not in the catalog")
        self.assertEqual(set(CATS) - set(ids), set(), "catalog persona missing from router")
        self.assertEqual(len(ids), len(CATS))

    def test_only_real_teams(self):
        real = set(GROUPS)
        for g in GROUPS.values():
            real |= set(g["specialties"])
        named = set()
        for line in ROUTER.splitlines():
            if line.startswith("Teams that reach this domain:"):
                named |= set(re.findall(r"`([^`]+)`", line))
        self.assertTrue(named)
        self.assertEqual(named - real, set(), "router names a non-team")
        self.assertNotRegex(ROUTER, r"[a-z-]+-dept/")

    def test_matches_generator(self):
        r = subprocess.run([sys.executable, str(SKILL / "scripts" / "gen-persona-router.py"), "--check"])
        self.assertEqual(r.returncode, 0, "PERSONA-ROUTER.md is stale: run scripts/gen-persona-router.py")

    def test_reflex_is_one_path(self):
        core = (SKILL / "CORE_UPDATES.md").read_text(encoding="utf-8")
        a = core.index("already attached to the task card")
        b = core.index("persona-selector-v2.py", a)
        c = core.index("Raw search ONLY if the selector script is missing", b)
        self.assertLess(a, b)
        self.assertLess(b, c)
        self.assertIn("Persona Reflex (DEFAULT BEHAVIOR)", core)
        self.assertIn("## Persona Reflex - ACTIVE", core)


if __name__ == "__main__":
    unittest.main()
