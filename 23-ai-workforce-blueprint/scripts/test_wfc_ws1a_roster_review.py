#!/usr/bin/env python3
"""WS1-a: every build-record department says how its name matched (core_roster).

Prove line (DEC8 addendum WS1-a, status rows A3 and A11)::

    HOME=$(mktemp -d) python3 -B test_wfc_ws1a_roster_review.py

  * ``matched`` is one of ``ten-id``, ``specialty``, ``industry``,
    ``library_only``, ``compatibility``, ``alias``, ``client`` on every
    department read from the build record.
  * A name that matches ONLY through industry/library_only/compatibility AND
    whose folder on the box holds at least one file whose hash is not a shipped
    hash prints ``REVIEW <name>: shipped name, client files inside``.
  * That row is listed first, and is still folded (it changes nothing about the
    heads or the retire allow-list).
  * Mutation proofs: a shipped-hash-only folder does not review; a specialty
    match never reviews; without the folder argument nothing reviews.

Every fixture is written under a temporary directory; HOME is the caller's.
"""
import importlib.util
import json
import shutil
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODULE = HERE / "core_roster.py"
ROLE_LIBRARY = HERE.parent / "templates" / "role-library"


def _load():
    spec = importlib.util.spec_from_file_location("core04_roster_review", str(MODULE))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


roster_mod = _load()

# A fixture table shaped exactly like the committed one: one department id, one
# specialty name, one industry name, and one alias.
TABLE = {
    "aliases": {"billing": "finance-legal"},
    "departments": {
        "general": {"agent": "dept-general-task", "label": "General",
                    "specialties": ["general-task"]},
        "quality-reliability": {"agent": "dept-quality-reliability",
                                "label": "Quality & Reliability",
                                "specialties": ["bugs"]},
        "marketing-growth": {"agent": "dept-marketing-growth",
                             "label": "Marketing & Growth",
                             "industry": ["listings"],
                             "library_only": ["trevors-books-lib"]},
        "finance-legal": {"agent": "dept-finance-legal", "label": "Finance & Legal",
                          "specialties": ["billing-finance"]},
    },
}


def _state(*slugs):
    return {"departments": [{"id": slug, "name": slug.title()} for slug in slugs],
            "company": {"agentNames": {}}}


def _shipped_bytes():
    """The bytes of one file the repository really ships."""
    for path in sorted(ROLE_LIBRARY.rglob("*.md")):
        if path.is_file() and not path.is_symlink():
            return path.read_bytes()
    raise unittest.SkipTest("role library not present beside the script")


class TestMatchedWord(unittest.TestCase):

    def test_every_word(self):
        self.assertEqual(roster_mod.match_word("quality-reliability", TABLE), "ten-id")
        self.assertEqual(roster_mod.match_word("bugs", TABLE), "specialty")
        self.assertEqual(roster_mod.match_word("listings", TABLE), "industry")
        self.assertEqual(roster_mod.match_word("trevors-books-lib", TABLE), "library_only")
        self.assertEqual(roster_mod.match_word("billing", TABLE), "alias")
        self.assertEqual(roster_mod.match_word("trevors-books", TABLE), "client")
        self.assertEqual(roster_mod.match_word("Bugs", TABLE), "specialty")

    def test_words_are_the_fixed_list(self):
        for slug in ("quality-reliability", "bugs", "listings", "billing", "nope"):
            self.assertIn(roster_mod.match_word(slug, TABLE), roster_mod.MATCH_WORDS)


class TestReviewRows(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, str(self.tmp))
        self.depts = self.tmp / "departments"
        self.depts.mkdir()

    def _folder(self, name, filename, payload):
        folder = self.depts / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / filename).write_bytes(payload)
        return folder

    def test_specialty_client_and_one_review_line(self):
        # bugs: shipped specialty, holding a file the repository never shipped.
        self._folder("bugs", "client-notes.md", b"the client's own notes\n")
        # trevors-books: a client name, not in the table at all.
        self._folder("trevors-books", "plan.md", b"a plan\n")
        # listings: matches only through industry, and holds an unshipped file.
        self._folder("listings", "client-listing.md", b"a client's listing\n")
        state = _state("bugs", "trevors-books", "listings")
        rows = roster_mod.reviewed_departments(state, TABLE, self.depts)
        by_name = {row["name"]: row for row in rows}
        self.assertEqual(by_name["bugs"]["matched"], "specialty")
        self.assertEqual(by_name["trevors-books"]["matched"], "client")
        self.assertEqual(by_name["listings"]["matched"], "industry")
        self.assertNotIn("review", by_name["bugs"])
        self.assertNotIn("review", by_name["trevors-books"])
        self.assertEqual(by_name["listings"]["review"],
                         "REVIEW listings: shipped name, client files inside")
        # Exactly one REVIEW line, and it is listed first.
        reviewed = [row for row in rows if row.get("review")]
        self.assertEqual(len(reviewed), 1)
        self.assertEqual(rows[0]["name"], "listings")

    def test_shipped_hashes_only_never_reviews(self):
        # The folder holds a file whose bytes ARE a shipped file, so it reads
        # as shipped and the row is not reviewed.
        self._folder("listings", "shipped.md", _shipped_bytes())
        rows = roster_mod.reviewed_departments(_state("listings"), TABLE, self.depts)
        self.assertNotIn("review", rows[0])

    def test_specialty_match_is_never_reviewed(self):
        self._folder("bugs", "client-notes.md", b"the client's own notes\n")
        rows = roster_mod.reviewed_departments(_state("bugs"), TABLE, self.depts)
        self.assertNotIn("review", rows[0])

    def test_no_folder_argument_reviews_nothing(self):
        self._folder("listings", "client-listing.md", b"a client's listing\n")
        rows = roster_mod.reviewed_departments(_state("listings"), TABLE, None)
        self.assertNotIn("review", rows[0])


class TestRosterCarriesIt(unittest.TestCase):

    def test_roster_json_has_the_field_and_folds_anyway(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, str(tmp))
        (tmp / "listings").mkdir()
        (tmp / "listings" / "client-listing.md").write_bytes(b"client bytes\n")
        state = _state("bugs", "trevors-books", "listings")
        state["departments"].append({"id": "quality-reliability", "name": "Quality & Reliability"})
        live = [("main", {"name": "CEO"}),
                ("dept-quality-reliability", {"name": "Head Of Quality & Reliability"}),
                ("dept-bugs", {"name": "Bugs"}),
                ("dept-billing-finance", {"name": "Billing Finance"})]
        out = roster_mod.roster(state, live=live, config={}, table=TABLE,
                                jobs=[], departments_dir=tmp)
        words = {row["name"]: row["matched"] for row in out["departments"]}
        self.assertEqual(words["bugs"], "specialty")
        self.assertEqual(words["trevors-books"], "client")
        self.assertEqual(words["listings"], "industry")
        self.assertTrue(any(row.get("review") for row in out["departments"]))
        # Rule 1 stands: the reviewed row changes nothing about the plan.
        # The folder argument is read-only: with and without it, the heads,
        # the retire allow-list and the kept rows are identical.
        plain = roster_mod.roster(state, live=live, config={}, table=TABLE, jobs=[])
        for key in ("heads", "custom_heads", "retire_allow_list", "kept"):
            self.assertEqual(out[key], plain[key], key)
        # A shipped specialty agent still folds; a head never does.
        self.assertIn("dept-billing-finance", out["retire_allow_list"])
        self.assertNotIn("dept-quality-reliability", out["retire_allow_list"])
        # JSON survives a round trip with the new field.
        blob = json.loads(json.dumps(out))
        self.assertEqual({r["name"]: r["matched"] for r in blob["departments"]}, words)


class TestCliFlag(unittest.TestCase):

    def test_departments_flag_is_accepted(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, str(tmp))
        state_path = tmp / "state.json"
        state_path.write_text(json.dumps(_state("bugs")), encoding="utf-8")
        depts = tmp / "departments"
        (depts / "listings").mkdir(parents=True)
        (depts / "listings" / "x.md").write_bytes(b"x\n")
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = roster_mod.main(["--json", "--state", str(state_path),
                                    "--config", str(tmp / "no-config.json"),
                                    "--departments", str(depts)])
        self.assertEqual(code, 0)
        payload = json.loads(out.getvalue())
        self.assertIn("departments", payload)
        self.assertEqual(payload["departments"][0]["matched"], "specialty")


if __name__ == "__main__":
    unittest.main(verbosity=2)
