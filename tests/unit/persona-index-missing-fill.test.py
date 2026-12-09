#!/usr/bin/env python3
"""
tests/unit/persona-index-missing-fill.test.py
─────────────────────────────────────────────────────────────────────────────
Order D5: "Every persona can be found by search."

The audit's concrete gap (dec8-fixes/audit/part-04.md row 8, restated in
SPEC-DEC8-ADDENDUM WS14-a / WS20-e): the operator Mac's persona index holds
88 distinct persona ids against 105 keys in persona-categories.json, and 17
personas have NO search data at all. The spec's prescribed fix path
(`embedding_engine.py --reembed-local`) can never close that gap: it only
REWRITES rows that already exist, and the section indexer that creates rows
was hardcoded to Gemini with no way to target the missing personas.

Proves, offline (a stub Ollama /api/embed server on a random loopback port;
no Gemini key, no network):
  1. On an index stamped provider='ollama' @768, `--missing-only` indexes
     EXACTLY the personas that have no rows — the 17 missing become 17, the
     88 already-present personas keep their byte-identical last_updated.
  2. New rows are stamped with the INDEX's own provider/model/dim
     (ollama/embeddinggemma-2:740m/768) — never gemini/3072 — so a local-mode
     index can never be corrupted into a mixed-model index.
  3. `--missing-only` with nothing missing indexes nothing and exits 0.
  4. An index stamped with a DIFFERENT local model than this box's
     OLLAMA_EMBED_MODEL is refused (exit 4) instead of silently mixing two
     vector spaces.
  5. A Gemini-stamped index still gets Gemini rows (the historical contract
     is unchanged; with no key it fails loud at exit 4, never fake vectors).
  6. `embedding_engine.py --status` reports persona coverage on an index with
     a gap, so the shortfall is visible from the engine itself.

Every case fails on the pre-change tree: `--missing-only` does not exist, and
the indexer's embedder is Gemini-only, so no local-Mac index could ever gain
a row.

Run: python3 tests/unit/persona-index-missing-fill.test.py -v
"""
from __future__ import annotations

import atexit
import contextlib
import hashlib
import http.server
import importlib.util
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

tempfile.tempdir = tempfile.mkdtemp(prefix="onb-d5-test-")
atexit.register(shutil.rmtree, tempfile.tempdir, True)
os.environ.setdefault("OPENCLAW_SANDBOX", "1")
os.environ.setdefault("OPENCLAW_PLATFORM", "mac")
GEMMA = "embeddinggemma-2:740m"
OTHER = "other-embed-model"
os.environ["OLLAMA_EMBED_MODEL"] = GEMMA
os.environ["OLLAMA_EMBED_DIM"] = "768"

REPO = Path(__file__).resolve().parent.parent.parent
SU = REPO / "shared-utils"
INDEXER = REPO / "23-ai-workforce-blueprint" / "scripts" / "gemini-section-indexer.py"
sys.path.insert(0, str(SU))


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


def _bow(text: str, dims: int = 768) -> list:
    v = [0.0] * dims
    for w in text.lower().split():
        v[int(hashlib.md5(w.encode()).hexdigest(), 16) % dims] += 1.0
    return v


class _Stub(http.server.BaseHTTPRequestHandler):
    dims = 768
    calls = 0

    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _Stub.calls += 1
        out = json.dumps({"embeddings": [_bow(body["input"], _Stub.dims)]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *a):
        pass


SERVER = URL = None


def setUpModule():
    global SERVER, URL
    SERVER = http.server.HTTPServer(("127.0.0.1", 0), _Stub)
    threading.Thread(target=SERVER.serve_forever, daemon=True).start()
    URL = f"http://127.0.0.1:{SERVER.server_address[1]}"
    os.environ["OLLAMA_EMBED_URL"] = URL


def tearDownModule():
    SERVER.shutdown()
    SERVER.server_close()


SECTION_BODY = (
    "## Section 1 Context\n"
    + ("word " * 60) + "\n"
    "## Section 3 Coaching Framework\n"
    + ("coaching question framework " * 60) + "\n"
    "## Section 4 Agent Governance Framework\n"
    + ("governance execution protocol " * 60) + "\n"
)


def _write_personas(root: Path, ids):
    root.mkdir(parents=True, exist_ok=True)
    for pid in ids:
        d = root / pid
        d.mkdir(exist_ok=True)
        (d / "persona-blueprint.md").write_text(SECTION_BODY, encoding="utf-8")


def _schema(c):
    c.execute(
        "CREATE TABLE embeddings (id TEXT PRIMARY KEY, file_path TEXT, chunk_index INTEGER, "
        "content TEXT, vector BLOB, last_updated REAL, provider TEXT, model TEXT, dim INTEGER, "
        "section_number INTEGER, mode TEXT, persona_id TEXT, author TEXT, book_title TEXT, "
        "section_name TEXT, domain_tags TEXT, source_type TEXT, source_depth TEXT, "
        "confidence REAL, schema_version INTEGER, persona_version INTEGER, unit_type TEXT, "
        "unit_metadata TEXT, content_hash TEXT)")


def _seed_index(db: str, present_ids, model=GEMMA, dim=768, ts=1700000000.0):
    """An index as a local-mode box holds it: section rows, one per section,
    stamped provider='ollama'. Every section row of a present persona carries
    the SAME ts so 'untouched' is provable."""
    c = sqlite3.connect(db)
    _schema(c)
    import numpy as np
    for pid in present_ids:
        for n in (1, 3, 4):
            rid = f"{pid}__section_{n:02d}"
            c.execute(
                "INSERT INTO embeddings (id, file_path, chunk_index, content, vector, "
                "last_updated, provider, model, dim, section_number, mode, persona_id, "
                "unit_type) VALUES (?,?,0,?,?,?,?,?,?,?,?,?,'section')",
                (rid, f"/x/coaching-personas/personas/{pid}/persona-blueprint.md",
                 "existing", np.zeros(dim, dtype=np.float32).tobytes(),
                 ts, "ollama", model, dim, n, "both", pid))
    c.commit()
    c.close()


def _run_indexer(db: str, personas_root: Path, *extra, env_extra=None):
    env = dict(os.environ)
    env["OLLAMA_EMBED_URL"] = URL
    env["OLLAMA_EMBED_MODEL"] = GEMMA
    env["OLLAMA_EMBED_DIM"] = "768"
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, str(INDEXER), "--db", db,
         "--personas-root", str(personas_root), *extra],
        capture_output=True, text=True, env=env, timeout=180,
    )


def _persona_updates(db: str) -> dict:
    c = sqlite3.connect(db)
    rows = c.execute(
        "SELECT persona_id, MAX(last_updated), COUNT(*) FROM embeddings "
        "GROUP BY persona_id").fetchall()
    c.close()
    return {r[0]: (r[1], r[2]) for r in rows}


class TestMissingFill(unittest.TestCase):
    def setUp(self):
        self.db = os.path.join(tempfile.mkdtemp(dir=tempfile.tempdir), "i.sqlite")
        self.pr = Path(tempfile.mkdtemp(dir=tempfile.tempdir)) / "personas"
        self.present = [f"present-{i:02d}" for i in range(5)]
        self.missing = [f"missing-{i:02d}" for i in range(3)]
        _write_personas(self.pr, self.present + self.missing)
        _seed_index(self.db, self.present)

    def test_1_missing_only_fills_exactly_the_missing_and_touches_nothing_else(self):
        before = _persona_updates(self.db)
        r = _run_indexer(self.db, self.pr, "--missing-only")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        after = _persona_updates(self.db)
        for pid in self.present:
            self.assertEqual(before[pid], after[pid],
                             f"{pid} row(s) changed — only missing personas may be added")
        for pid in self.missing:
            self.assertIn(pid, after, f"{pid} was not indexed")
            self.assertEqual(after[pid][1], 3, f"{pid} should get its 3 sections")

    def test_2_new_rows_carry_the_index_stamp_never_gemini(self):
        r = _run_indexer(self.db, self.pr, "--missing-only")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        c = sqlite3.connect(self.db)
        bad = c.execute(
            "SELECT provider, model, dim, COUNT(*) FROM embeddings "
            "WHERE persona_id LIKE 'missing-%' GROUP BY 1,2,3").fetchall()
        c.close()
        self.assertEqual(bad, [("ollama", GEMMA, 768, 9)],
                         "new rows must be ollama/768, never gemini/3072")

    def test_3_nothing_missing_is_a_no_op(self):
        _write_personas(self.pr, [])  # all three missing dirs still exist
        full = list(self.present) + list(self.missing)
        _write_personas(self.pr, full)
        r = _run_indexer(self.db, self.pr, "--missing-only")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        calls_before = _Stub.calls
        r2 = _run_indexer(self.db, self.pr, "--missing-only")
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertIn("nothing missing", r2.stdout)
        self.assertEqual(_Stub.calls, calls_before,
                         "a whole set must embed nothing")

    def test_4_a_different_local_model_is_refused_not_mixed(self):
        other_db = os.path.join(os.path.dirname(self.db), "other.sqlite")
        _seed_index(other_db, self.present, model=OTHER, dim=768)
        r = _run_indexer(other_db, self.pr, "--missing-only")
        self.assertEqual(r.returncode, 4, r.stdout + r.stderr)
        self.assertIn("refusing to add rows from a second model", r.stderr.lower())
        c = sqlite3.connect(other_db)
        n_other = c.execute(
            "SELECT COUNT(*) FROM embeddings WHERE model=?", (OTHER,)).fetchone()[0]
        c.close()
        self.assertEqual(n_other, 15, "index must be untouched after the refusal")

    def test_5_gemini_stamp_still_targets_gemini(self):
        gdb = os.path.join(os.path.dirname(self.db), "g.sqlite")
        _seed_index(gdb, self.present, model="gemini-embedding-2", dim=3072)
        r = _run_indexer(gdb, self.pr, "--missing-only")
        # No Gemini key in this environment: the run must FAIL LOUD (exit 4),
        # never write fake 768 rows into a 3072 index.
        self.assertEqual(r.returncode, 4, r.stdout + r.stderr)
        c = sqlite3.connect(gdb)
        n = c.execute("SELECT COUNT(*) FROM embeddings").fetchone()[0]
        dims = {row[0] for row in c.execute("SELECT DISTINCT dim FROM embeddings")}
        c.close()
        self.assertEqual(n, 15)
        self.assertEqual(dims, {3072}, "no 768 row may land in a 3072 index")

    def test_6_status_reports_persona_coverage(self):
        # The coverage denominator is the box's own persona-categories.json,
        # which lives beside the index.
        cats = Path(os.path.dirname(self.db)) / "persona-categories.json"
        cats.write_text(json.dumps({"personas": {
            **{p: {} for p in self.present},
            **{p: {} for p in self.missing},
        }}), encoding="utf-8")
        ee = _load("embedding_engine", SU / "embedding_engine.py")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = ee.cmd_status(db_path=self.db)
        self.assertEqual(rc, 0)
        text = out.getvalue()
        self.assertIn("Persona coverage", text,
                      "status must report persona coverage so a gap is visible")
        self.assertIn("5/8", text,
                      f"status must print have/want for this fixture; got:\n{text}")
        self.assertIn("--missing-only", text,
                      "status must name the fill command when a gap exists")


if __name__ == "__main__":
    unittest.main(verbosity=2)
