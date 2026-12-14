#!/usr/bin/env python3
"""
tests/unit/embedding-health-cc-sop-dims.test.py
─────────────────────────────────────────────────────────────────────────────
Z28 B1 — a sop_embeddings row on the ACTIVE model but the WRONG WIDTH is
incompatible, not covered.

`rankSOPsBySemantic()` selects rows where
`r.embedding_model === activeProvider.model && r.embedding_dims === activeProvider.dims`.
Leg-b used to count coverage by `embedding_model` alone, so a box whose rows all
carried model='gemini-embedding-2' with embedding_dims=1536 reported
`active_model_count == sops_total` — full coverage — while semantic search
matched ZERO rows.

FAIL-FIRST: TestWrongWidthIsNotCoverage asserts pass is False and names the
dims bucket. On the pre-fix tree those rows count as covered.

Run:
    python3 tests/unit/embedding-health-cc-sop-dims.test.py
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
from unittest.mock import patch

# Every temp file/dir this test makes lands in one sandbox, removed at exit.
tempfile.tempdir = tempfile.mkdtemp(prefix="onb-test-")
atexit.register(shutil.rmtree, tempfile.tempdir, True)

_HERE = Path(__file__).parent
_REPO_ROOT = _HERE.parent.parent
_SHARED_UTILS = _REPO_ROOT / "shared-utils"
assert _SHARED_UTILS.is_dir()

sys.path.insert(0, str(_SHARED_UTILS))

_spec = importlib.util.spec_from_file_location("embedding_health", _SHARED_UTILS / "embedding_health.py")
assert _spec is not None
mod = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
_spec.loader.exec_module(mod)  # type: ignore

check_cc_sop_index = mod.check_cc_sop_index

SCHEMA = """
CREATE TABLE sops (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, slug TEXT NOT NULL UNIQUE,
  description TEXT, version INTEGER DEFAULT 1, department TEXT,
  task_keywords TEXT, steps TEXT NOT NULL, success_criteria TEXT,
  persona_hints TEXT, deleted_at TEXT
);
CREATE TABLE sop_embeddings (
  sop_id TEXT PRIMARY KEY, embedding BLOB NOT NULL,
  embedding_model TEXT NOT NULL DEFAULT 'gemini-embedding-2',
  embedding_dims INTEGER NOT NULL DEFAULT 3072,
  embedded_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""

GOOGLE_JSON = {"env": {"vars": {"GOOGLE_API_KEY": "fake-google-key-for-test-only-not-real"}}}


def _box(rows: int, *, model: str, dims: int, blob_bytes: int | None = None) -> Path:
    """A CC dir whose `rows` procedures all carry one (model, dims) vector row."""
    cc_dir = Path(tempfile.mkdtemp())
    blob = b"\x00" * (blob_bytes if blob_bytes is not None else dims * 4)
    conn = sqlite3.connect(str(cc_dir / "mission-control.db"))
    conn.executescript(SCHEMA)
    for i in range(rows):
        conn.execute(
            "INSERT INTO sops (id, name, slug, steps) VALUES (?, ?, ?, '[]')",
            (f"sop_{i}", f"SOP {i}", f"sop-{i}"),
        )
        conn.execute(
            "INSERT INTO sop_embeddings (sop_id, embedding, embedding_model, embedding_dims) VALUES (?, ?, ?, ?)",
            (f"sop_{i}", blob, model, dims),
        )
    conn.commit()
    conn.close()
    return cc_dir


def _check(cc_dir: Path, **kw):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
            patch.object(mod, "_attempt_smoke_embed", return_value=(True, "smoke ok (mocked)")):
        res = check_cc_sop_index(cc_dir, GOOGLE_JSON, generative_provider="anthropic", **kw)
    return res, err.getvalue()


class TestWrongWidthIsNotCoverage(unittest.TestCase):
    def test_active_model_with_wrong_dims_fails_and_names_the_bucket(self):
        # Every row is the ACTIVE model — a model-only count says 5/5 covered —
        # but every row is 1536-wide while Google embeds at 3072.
        cc_dir = _box(5, model=mod.GEMINI_EMBED_MODEL, dims=1536, blob_bytes=1536 * 4)
        res, err = _check(cc_dir, expected_sop_count=5)

        self.assertFalse(res["pass"], res)
        self.assertTrue(res["needs_reindex"], res)
        self.assertFalse(res["leg_b_stamp_match"], res)
        self.assertEqual(res["active_model_dim_mismatch"], 5, res)
        self.assertIn("dimension reconciliation", err)
        self.assertIn("invisible to search", " ".join(res["errors"]))

    def test_matching_dims_still_pass(self):
        cc_dir = _box(5, model=mod.GEMINI_EMBED_MODEL, dims=mod.GEMINI_EMBED_DIMS)
        res, _ = _check(cc_dir, expected_sop_count=5)

        self.assertTrue(res["pass"], res)
        self.assertFalse(res["needs_reindex"], res)
        self.assertEqual(res.get("active_model_dim_mismatch", 0), 0, res)

    def test_wrong_model_is_still_the_wrong_model_bucket(self):
        # A row on ANOTHER model must keep reporting the model mismatch, not be
        # reclassified as a width problem (the buckets stay separate).
        cc_dir = _box(5, model="text-embedding-3-small", dims=1536, blob_bytes=1536 * 4)
        res, _ = _check(cc_dir, expected_sop_count=5)

        self.assertFalse(res["pass"], res)
        self.assertEqual(res.get("active_model_dim_mismatch", 0), 0, res)
        self.assertTrue(any("ZERO match the currently-capable model" in e for e in res["errors"]), res["errors"])

    def test_no_dims_column_does_not_invent_a_verdict(self):
        # Legacy DB without embedding_dims: the width question cannot be asked,
        # so leg-b must behave exactly as before rather than fail on a NULL.
        cc_dir = Path(tempfile.mkdtemp())
        conn = sqlite3.connect(str(cc_dir / "mission-control.db"))
        conn.executescript(SCHEMA.replace("embedding_dims INTEGER NOT NULL DEFAULT 3072,", ""))
        for i in range(5):
            conn.execute(
                "INSERT INTO sops (id, name, slug, steps) VALUES (?, ?, ?, '[]')",
                (f"sop_{i}", f"SOP {i}", f"sop-{i}"),
            )
            conn.execute(
                "INSERT INTO sop_embeddings (sop_id, embedding, embedding_model) VALUES (?, ?, ?)",
                (f"sop_{i}", b"\x00" * (mod.GEMINI_EMBED_DIMS * 4), mod.GEMINI_EMBED_MODEL),
            )
        conn.commit()
        conn.close()

        res, _ = _check(cc_dir, expected_sop_count=5)
        self.assertTrue(res["pass"], res)
        self.assertEqual(res.get("active_model_dim_mismatch", 0), 0, res)


if __name__ == "__main__":
    unittest.main(verbosity=2)
