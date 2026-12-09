#!/usr/bin/env python3
"""
tests/unit/embedding-health-persona-coverage.test.py
─────────────────────────────────────────────────────────────────────────────
DEC 8 WS14-a (audit row 8, order D5): shared-utils/embedding_health.py's persona
leg read only the index STAMP, so an index holding 88 of 105 personas still
reported `overall: pass`. The audit's own control: the operator Mac's persona
index has 88 distinct persona ids against 105 keys in persona-categories.json,
and the 17 missing are named in audit/part-04.md row 8.

Proves, offline (fixture .openclaw roots under the test's temp dir):
  1. An index holding 88 of 105 personas is NOT a pass, reports
     `persona_coverage: 88/105`, and names all 17 missing ids.
  2. A complete index (105/105) is a pass, `persona_coverage: 105/105`.
  3. Both id shapes count: section rows (persona_id) and legacy chunk rows
     (file_path .../coaching-personas/personas/<slug>/persona-blueprint.md).
  4. A box with no persona-categories.json is left exactly as the legacy legs
     left it (coverage None) — never a false pass and never a false fail.
  5. The local-Ollama branch (same wrong-index shape) is also not a pass.

On main: test 1 (and the local-mode and empty-index twins) fail on the VERDICT
itself — an index short of the declared personas PASSES, which is the reported
bug. The remaining tests fail on main because `persona_coverage` does not exist
there; each asserts the verdict before that key so the reason stays visible.

Run: python3 tests/unit/embedding-health-persona-coverage.test.py -v
"""
from __future__ import annotations

import atexit
import contextlib
import importlib.util
import io
import json
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

tempfile.tempdir = tempfile.mkdtemp(prefix="onb-test-")
atexit.register(shutil.rmtree, tempfile.tempdir, True)

_HERE = Path(__file__).parent
_REPO_ROOT = _HERE.parent.parent
_SHARED_UTILS = _REPO_ROOT / "shared-utils"
assert _SHARED_UTILS.is_dir()
sys.path.insert(0, str(_SHARED_UTILS))

_spec = importlib.util.spec_from_file_location("embedding_health", _SHARED_UTILS / "embedding_health.py")
assert _spec is not None and _spec.loader is not None
eh = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(eh)  # type: ignore

# The 17 personas the audit (dec8-fixes/audit/part-04.md, row 8) lists as having
# no vectors on the operator Mac. Slugs are the persona-categories.json keys.
MISSING_17 = [
    "aliche-get-good-with-money",
    "berger-contagious",
    "carnegie-how-to-win-friends-digital-age",
    "charvet-words-that-change-minds",
    "duckworth-grit",
    "kahneman-thinking-fast-and-slow",
    "king-read-people-like-a-book",
    "kleon-show-your-work",
    "les-brown-its-not-over-until-you-win",
    "les-brown-live-your-dreams",
    "michalowicz-clockwork",
    "oprah-winfrey-the-path-made-clear",
    "oprah-winfrey-what-i-know-for-sure",
    "russell-brunson-dotcom-secrets",
    "russell-brunson-expert-secrets",
    "thiel-zero-to-one",
    "vsevolod-pudovkin-film-technique",
]
WANT = 105
PRESENT_88 = [f"persona-{i:03d}" for i in range(WANT - len(MISSING_17))]
ALL_105 = PRESENT_88 + MISSING_17
assert len(PRESENT_88) == 88 and len(ALL_105) == WANT

SCHEMA = (
    "CREATE TABLE embeddings (id TEXT PRIMARY KEY, file_path TEXT, chunk_index INTEGER, "
    "content TEXT, vector BLOB, last_updated REAL, provider TEXT, model TEXT, dim INTEGER, "
    "section_number INTEGER, mode TEXT, persona_id TEXT)"
)


def _box(slugs_in_index, *, section_rows=True, categories_slugs=None, provider="gemini"):
    """A fixture .openclaw root: persona-categories.json + gemini-index.sqlite."""
    root = Path(tempfile.mkdtemp())
    cp = root / "workspace" / "data" / "coaching-personas"
    cp.mkdir(parents=True)
    if categories_slugs is not None:
        (cp / "persona-categories.json").write_text(json.dumps(
            {"schemaVersion": "1.4", "personas": {s: {"domainTags": []} for s in categories_slugs}}))
    db = cp / "gemini-index.sqlite"
    con = sqlite3.connect(db)
    con.execute(SCHEMA)
    dim = 768 if provider == "ollama" else 3072
    vec = (b"\x00" * (dim * 4))
    for n, slug in enumerate(slugs_in_index):
        if section_rows:
            con.execute(
                "INSERT INTO embeddings VALUES (?,?,0,?,?,0,?,?,?,3,'both',?)",
                (f"{slug}__section_01", f"/x/coaching-personas/personas/{slug}/persona-blueprint.md",
                 "text", vec, provider, "embeddinggemma-2:740m" if provider == "ollama" else "gemini-embedding-2",
                 dim, slug))
        else:
            con.execute(
                "INSERT INTO embeddings VALUES (?,?,0,?,?,0,?,?,?,NULL,NULL,NULL)",
                (f"chunk{n}", f"/x/coaching-personas/personas/{slug}/persona-blueprint.md",
                 "text", vec, provider, "gemini-embedding-2", dim))
    con.commit()
    con.close()
    return root


@contextlib.contextmanager
def _iso():
    """Isolate the box-local env sources: no real gateway env file, no inherited
    PERSONA_CATEGORIES, and no key from the real home. Every test uses this."""
    with patch.dict("os.environ",
                    {"OPENCLAW_SANDBOX": "1", "PERSONA_CATEGORIES": "",
                     "GOOGLE_API_KEY": "", "GEMINI_API_KEY": "", "OLLAMA_EMBED_URL": "http://127.0.0.1:11434"}), \
         patch.object(eh, "_get_gateway_env_file", lambda: {}):
        yield


def _quiet(fn, *a, **k):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        res = fn(*a, **k)
    return res, err.getvalue()


class CoverageCountsThePersonas(unittest.TestCase):
    def test_88_of_105_is_not_a_pass_and_names_the_17(self):
        root = _box(PRESENT_88, categories_slugs=ALL_105)
        with _iso(), \
                patch.object(eh, "_smoke_embed_google", lambda *a, **k: (True, "stub smoke")):
            res, err = _quiet(eh.check_persona_gemini_index, root, {"env": {"vars": {"GOOGLE_API_KEY": "stub"}}}, None)
        # THE BUG, asserted first: on main this line fails because the verdict is True.
        self.assertFalse(res["pass"], res)
        self.assertTrue(res["needs_reindex"], res)
        self.assertEqual(res["persona_coverage"], "88/105", res)
        self.assertEqual(sorted(res["persona_coverage_detail"]["missing"]), sorted(MISSING_17))
        self.assertIn("persona_coverage: 88/105", err)
        for slug in MISSING_17:
            self.assertIn(slug, err, slug)

    def test_105_of_105_is_a_pass(self):
        root = _box(ALL_105, categories_slugs=ALL_105)
        with _iso(), \
                patch.object(eh, "_smoke_embed_google", lambda *a, **k: (True, "stub smoke")):
            res, err = _quiet(eh.check_persona_gemini_index, root, {"env": {"vars": {"GOOGLE_API_KEY": "stub"}}}, None)
        self.assertTrue(res["pass"], res)
        self.assertEqual(res["persona_coverage"], "105/105", res)
        self.assertTrue(res["persona_coverage_ok"], res)
        self.assertEqual(res["persona_coverage_detail"]["missing"], [])

    def test_legacy_chunk_rows_count_too(self):
        """Rows with only file_path (no persona_id) still cover their persona."""
        root = _box(PRESENT_88, section_rows=False, categories_slugs=ALL_105)
        with _iso(), \
                patch.object(eh, "_smoke_embed_google", lambda *a, **k: (True, "stub smoke")):
            res, _ = _quiet(eh.check_persona_gemini_index, root, {"env": {"vars": {"GOOGLE_API_KEY": "stub"}}}, None)
        self.assertEqual(res["persona_coverage"], "88/105", res)
        self.assertFalse(res["pass"], res)

    def test_no_categories_file_leaves_the_legacy_verdict_alone(self):
        root = _box(PRESENT_88, categories_slugs=None)
        with _iso(), \
                patch.object(eh, "_smoke_embed_google", lambda *a, **k: (True, "stub smoke")):
            res, _ = _quiet(eh.check_persona_gemini_index, root, {"env": {"vars": {"GOOGLE_API_KEY": "stub"}}}, None)
        self.assertIsNone(res["persona_coverage"], res)
        self.assertTrue(res["pass"], res)  # exactly as main behaved; nothing invented

    def test_empty_index_is_not_a_pass(self):
        root = _box([], categories_slugs=ALL_105)
        with _iso(), \
                patch.object(eh, "_smoke_embed_google", lambda *a, **k: (True, "stub smoke")):
            res, _ = _quiet(eh.check_persona_gemini_index, root, {"env": {"vars": {"GOOGLE_API_KEY": "stub"}}}, None)
        # THE BUG, asserted first: on main a person-less index passes on a keyed box.
        self.assertFalse(res["pass"], res)
        self.assertEqual(res["persona_coverage"], "0/105", res)


class LocalOllamaBranchAlsoCounts(unittest.TestCase):
    def test_local_mode_88_of_105_is_not_a_pass(self):
        root = _box(PRESENT_88, categories_slugs=ALL_105, provider="ollama")
        with _iso(), \
                patch.object(eh, "_smoke_embed_ollama_local", lambda *a, **k: (True, "stub local smoke")):
            res, err = _quiet(eh.check_persona_gemini_index, root, {}, None)
        # THE BUG, asserted first: on main an 88-of-105 local index passes.
        self.assertFalse(res["pass"], res)
        self.assertEqual(res["persona_coverage"], "88/105", res)
        self.assertIn("persona_coverage", err)

    def test_local_mode_105_of_105_passes(self):
        root = _box(ALL_105, categories_slugs=ALL_105, provider="ollama")
        with _iso(), \
                patch.object(eh, "_smoke_embed_ollama_local", lambda *a, **k: (True, "stub local smoke")):
            res, _ = _quiet(eh.check_persona_gemini_index, root, {}, None)
        self.assertEqual(res["persona_coverage"], "105/105", res)
        self.assertTrue(res["pass"], res)


class OverallVerdictCarriesTheGap(unittest.TestCase):
    def test_run_embedding_health_overall_is_not_pass_with_a_gap(self):
        root = _box(PRESENT_88, categories_slugs=ALL_105)
        with _iso(), \
                patch.object(eh, "_smoke_embed_google", lambda *a, **k: (True, "stub smoke")), \
                patch.object(eh, "check_memory_search_index",
                             lambda *a, **k: eh._make_index_result("memory_search")), \
                patch.object(eh, "check_cc_sop_index",
                             lambda *a, **k: eh._make_index_result("cc_sop")):
            res, _ = _quiet(eh.run_embedding_health, root,
                            {"env": {"vars": {"GOOGLE_API_KEY": "stub"}}}, None)
        persona = res["indexes"]["persona_gemini"]
        self.assertFalse(persona["pass"], persona)          # main: True (the bug)
        self.assertEqual(persona["persona_coverage"], "88/105")
        self.assertNotEqual(res["overall"], "pass", res["overall"])
        self.assertEqual(res["overall"], "fail", res["overall"])  # the gap is an error, not a warning


if __name__ == "__main__":
    unittest.main(verbosity=2)
