#!/usr/bin/env python3
"""WS13 (Dec 8 2026): persona <- department pools. Fails on main, passes on the branch.

p2: every one of the ELEVEN department ids resolves to the UNION of its specialties' pools and
    never to the bare generic pool. The answer is generated from department-groups.json by ONE
    function (`_dept_union_from_groups`), so the five persona maps cannot drift apart.
p3: the mirror test `test-dept-domain-mirror.py` is green with the departments added (it is run
    here as a child process so a broken T11 fails this file too).
p6: the persona set triad (folders / persona-categories keys / INDEX-MANIFEST persona_count) is
    105 / 105 / 105 and this test fails if any one of the three moves alone.

Read-only: no live persona DB, no network, no writes. Uses AST to read the shipped maps, the
same way test-dept-domain-mirror.py does, so what is read is the literal that runs in production.
"""
import ast
import json
import subprocess
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
S23 = REPO / "23-ai-workforce-blueprint"
SCRIPTS = S23 / "scripts"
GROUPS = json.loads((S23 / "department-groups.json").read_text(encoding="utf-8"))["departments"]
ELEVEN = sorted(GROUPS)


def literal_assign(path: Path, name: str):
    """Every module-level literal assignment of `name` in `path`, read with AST (never imported)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = []
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == name for t in node.targets):
            try:
                out.append(ast.literal_eval(node.value))
            except Exception:
                out.append(None)
    return out


def norm(tags):
    return [str(t).lower().replace("/", "-").replace(" ", "-").strip("-") for t in (tags or []) if str(t).strip()]


SEL = SCRIPTS / "persona-selector-v2.py"
BUILD = SCRIPTS / "build-workforce.py"
CREATE = SCRIPTS / "create_role_workspaces.py"


def dept_tag_map():
    maps = [m for m in literal_assign(SEL, "DEPT_DOMAIN_TAGS") if isinstance(m, dict)]
    assert maps, "DEPT_DOMAIN_TAGS not found in persona-selector-v2.py"
    return maps[0]


def dept_to_domains_copies():
    """dept_to_domains is assigned inside functions, so walk the whole tree (both copies)."""
    tree = ast.parse(BUILD.read_text(encoding="utf-8"))
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "dept_to_domains" for t in node.targets):
            try:
                v = ast.literal_eval(node.value)
                if isinstance(v, dict):
                    out.append(v)
            except Exception:
                out.append(None)
    return [m for m in out if isinstance(m, dict)]


def physical_home():
    """The documented PHYSICAL_HOME join (General Task lives under operations-delivery), read from
    department_groups.py with AST so this test uses the shipped literal, never a typed copy."""
    tree = ast.parse((SCRIPTS / "department_groups.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "PHYSICAL_HOME" for t in node.targets):
            return ast.literal_eval(node.value)
    return {}


def dept_domain_hints():
    """DEPT_DOMAIN_HINTS is assigned inside a function body, so walk the whole tree."""
    tree = ast.parse(CREATE.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "DEPT_DOMAIN_HINTS" for t in node.targets):
            return ast.literal_eval(node.value)
    return {}


class T(unittest.TestCase):
    def test_p2_every_department_resolves_its_union(self):
        """p2: each of the eleven ids returns the union of its specialties' pools, never bare ['leadership']
        and never the generic empty answer, from the ONE generated function's rule."""
        dept = dept_tag_map()
        home = physical_home()
        for dept_id in ELEVEN:
            group = GROUPS[dept_id]
            expected = []
            for spec in group.get("specialties") or []:
                for t in norm(dept.get(spec, [])):
                    if t not in expected:
                        expected.append(t)
            # PHYSICAL_HOME: a department that physically holds another department's specialty
            # (General Task under operations-delivery) legitimately carries its domains too.
            for identity, where in home.items():
                if where == dept_id:
                    for t in norm(dept.get(identity, [])):
                        if t not in expected:
                            expected.append(t)
            # `general` resolves through its specialty general-task, which carries an entry.
            lookup = "general-task" if dept_id == "general" else dept_id
            actual = norm(dept.get(lookup, []))
            self.assertTrue(actual, "%s resolves to no pool" % dept_id)
            self.assertEqual(set(actual), set(expected),
                             "%s pool %s != union of its specialties %s" % (dept_id, actual, expected))
            if dept_id != "leadership-planning":
                self.assertNotEqual(actual, ["leadership"],
                                    "%s must never fall to the bare leadership pool" % dept_id)
        # the generator exists and reads the one source
        src = SEL.read_text(encoding="utf-8")
        self.assertIn("_dept_union_from_groups", src)
        self.assertIn("department-groups.json", src)
        self.assertIn("--pool-for", src)

    def test_all_five_maps_learn_the_eleven(self):
        """WS13 item 1: the five maps each know all eleven ids (the vendored copy is proved byte-identical
        to the canonical selector by T10 and by scripts/test-consolidation-end-to-end.sh)."""
        dept = dept_tag_map()
        hints = dept_domain_hints()
        copies = dept_to_domains_copies()
        self.assertTrue(copies, "build-workforce dept_to_domains not found")
        for name, mapping in [("DEPT_DOMAIN_TAGS", dept), ("DEPT_DOMAIN_HINTS", hints)] + [
                ("dept_to_domains[%d]" % i, c) for i, c in enumerate(copies)]:
            missing = [d for d in ELEVEN if d not in mapping and d != "general"]
            self.assertEqual(missing, [], "%s is missing %s" % (name, missing))
        for i, c in enumerate(copies):
            for d in ELEVEN:
                self.assertTrue(norm(c.get(d) or dept.get("general-task" if d == "general" else d)),
                                "dept_to_domains[%d] has no pool for %s" % (i, d))

    def test_p3_mirror_test_is_green(self):
        """p3: the mirror test passes, including T11 (the generated union) and T10 (one selector sha)."""
        r = subprocess.run([sys.executable, "-B", str(SCRIPTS / "test-dept-domain-mirror.py")],
                           capture_output=True, text=True, timeout=300)
        self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-1000:])
        self.assertIn("T11 WS13-UNION", r.stdout)

    def test_p6_persona_set_triad(self):
        """p6: folders / persona-categories keys / INDEX-MANIFEST persona_count are 105/105/105; a single
        mover fails. The count is read from the three sources, never typed as the truth."""
        folders_dir = REPO / "22-book-to-persona-coaching-leadership-system" / "personas"
        folders = len([p for p in folders_dir.iterdir() if p.is_dir()]) if folders_dir.is_dir() else 0
        cats = json.loads((REPO / "22-book-to-persona-coaching-leadership-system" / "persona-categories.json").read_text(encoding="utf-8"))
        keys = len((cats.get("personas") or cats))
        manifest = json.loads((REPO / "shared-utils" / "prebuilt-index" / "INDEX-MANIFEST.json").read_text(encoding="utf-8"))
        count = manifest.get("persona_count")
        self.assertEqual(folders, keys, "folders %d != persona-categories keys %d" % (folders, keys))
        self.assertEqual(folders, count, "folders %d != INDEX-MANIFEST persona_count %r" % (folders, count))


if __name__ == "__main__":
    unittest.main(verbosity=2)
