#!/usr/bin/env python3
"""
tests/unit/embedding-engine-keyword-provider-scope.test.py
─────────────────────────────────────────────────────────────────────────────
Z28 B2 — the keyword fallback must honour the same provider scope as the
cosine path.

`_rank_and_print()` filters
`provider = ? OR provider IS NULL OR provider = ''`.
`keyword_fallback_search()` filtered on `file_path` and the query words only,
so a row from ANOTHER provider's vector space in the same file answered for the
live index, and a persona present only in that foreign space was reported as
found.

The reachable case: `get_db_index_provider()` ignores rows stamped `unknown`
and `''`/NULL, so a file holding gemini rows PLUS `fake` plumbing rows still
reports ("gemini", GEMINI_MODEL) — the index *is* single-provider by that
definition, and the fake rows must not be returned.

FAIL-FIRST: test_fake_plumbing_rows_are_not_hits fails on the pre-fix tree.

Run:
    python3 tests/unit/embedding-engine-keyword-provider-scope.test.py
"""
from __future__ import annotations

import atexit
import contextlib
import importlib.util
import io
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

tempfile.tempdir = tempfile.mkdtemp(prefix="onb-test-")
atexit.register(shutil.rmtree, tempfile.tempdir, True)

_HERE = Path(__file__).parent
_REPO_ROOT = _HERE.parent.parent
_SHARED_UTILS = _REPO_ROOT / "shared-utils"
assert _SHARED_UTILS.is_dir()

sys.path.insert(0, str(_SHARED_UTILS))

_spec = importlib.util.spec_from_file_location("embedding_engine", _SHARED_UTILS / "embedding_engine.py")
assert _spec is not None
eng = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
_spec.loader.exec_module(eng)  # type: ignore

SCHEMA = (
    "CREATE TABLE embeddings (id TEXT PRIMARY KEY, file_path TEXT, chunk_index INTEGER, "
    "content TEXT, vector BLOB, last_updated REAL, provider TEXT, model TEXT, dim INTEGER)"
)


def _db(rows: list[tuple[str, str, str, str, object]]) -> Path:
    """rows: (id, persona_slug, provider, content, model)."""
    path = Path(tempfile.mkdtemp()) / "gemini-index.sqlite"
    con = sqlite3.connect(str(path))
    con.execute(SCHEMA)
    for row_id, slug, provider, content, model in rows:
        con.execute(
            "INSERT INTO embeddings VALUES (?,?,0,?,?,0,?,?,3072)",
            (row_id, f"/x/coaching-personas/personas/{slug}/persona-blueprint.md",
             content, b"\x00" * (3072 * 4), provider, model),
        )
    con.commit()
    con.close()
    return path


def _run(db: Path, query: str = "invoices") -> str:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = eng.keyword_fallback_search(query, 10, str(db))
    assert rc == 0, err.getvalue()
    return out.getvalue()


class TestForeignProviderRowsAreExcluded(unittest.TestCase):
    def test_fake_plumbing_rows_are_not_hits(self):
        # 'unknown' is NOT what the fake rows carry here — 'fake' is a real
        # provider string, so these rows are foreign to a gemini index. But
        # get_db_index_provider() sees two providers and says "mixed". Stamp
        # them '' instead: that is the shape provisioning/dev tooling writes
        # and the one get_db_index_provider() deliberately ignores.
        db = _db([
            ("g1", "gemini-persona", "gemini", "chasing invoices daily", "gemini-embedding-2"),
            ("x1", "plumbing-persona", "", "chasing invoices daily", "deterministic-hash-768"),
        ])
        # The index IS single-provider by the engine's own definition.
        self.assertEqual(eng.get_db_index_provider(str(db)), ("gemini", "gemini-embedding-2"))
        text = _run(db)
        self.assertIn("gemini-persona", text)
        self.assertNotIn("plumbing-persona", text,
                         "a row with no provider of its own is not the index provider's row")

    def test_foreign_index_never_answers_for_the_queried_one(self):
        # A document present only in a DIFFERENT index cannot satisfy the
        # lookup: the function reads exactly the db_path it was given.
        home = _db([("g1", "gemini-persona", "gemini", "chasing invoices daily", "gemini-embedding-2")])
        foreign = _db([("o1", "openai-persona", "openai", "chasing invoices daily", "text-embedding-3-small")])
        home_text = _run(home)
        self.assertIn("gemini-persona", home_text)
        self.assertNotIn("openai-persona", home_text)
        self.assertIn("openai-persona", _run(foreign))

    def test_legacy_null_provider_rows_stay_eligible(self):
        # Pre-PRD-1.8 indexes carry no provider metadata at all: nothing may be
        # hidden when there is no owner to scope by.
        db = _db([("l1", "legacy-persona", None, "chasing invoices daily", None)])
        text = _run(db)
        self.assertIn("legacy-persona", text)

    def test_own_provider_rows_are_returned(self):
        db = _db([("g1", "gemini-persona", "gemini", "chasing invoices daily", "gemini-embedding-2")])
        self.assertIn("gemini-persona", _run(db))


if __name__ == "__main__":
    unittest.main(verbosity=2)
