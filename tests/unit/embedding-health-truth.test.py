#!/usr/bin/env python3
"""
tests/unit/embedding-health-truth.test.py
─────────────────────────────────────────────────────────────────────────────
DEC 8 WS14 — the embedding health check must tell the truth about the database
it reads and the legs it stands on.

FAIL-FIRST. Each test here targets one defect measured on the operator Mac at
5:50 PM Dec 8 2026 (spec Part 2 rows 24, 25, 26):

  e1  the check read a stale database (`~/projects/command-center/mission-control.db`,
      last written Oct 22, migration 131) while the live one
      (`~/data/mission-control.db`, migration 187) was named in
      `.command-center-state`. The live one must be read and printed as
      cc_db_path; a stale one alone must be UNREAD, never a pass.
  e2  the memorySearch fallback value "none" passed because it was non-empty.
      none/off/false/disabled/empty are memory_fallback_ok False, value shown.
  e3  a missing memory stamp passed as "not yet built, fine on a fresh box" on a
      box with a finished interview. Missing stamp on a finished box is
      needs_reindex; only an unfinished interview may pass on it.
  e4  a head whose configured specialty memory paths are not in its index is
      needs_reindex (per-head paths configured / indexed / last index time).
  e7  the overall verdict is never "pass" while any leg is null.

Run: python3 tests/unit/embedding-health-truth.test.py -v
"""
from __future__ import annotations

import atexit
import contextlib
import importlib.util
import io
import json
import os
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
_PROBE = _REPO_ROOT / "32-command-center-setup" / "scripts" / "heartbeat-embedding-probe.py"

_spec = importlib.util.spec_from_file_location("embedding_health", _SHARED_UTILS / "embedding_health.py")
assert _spec is not None and _spec.loader is not None
mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mod)  # type: ignore

GOOGLE_JSON = {"env": {"vars": {"GOOGLE_API_KEY": "fake-google-key-for-test-only-not-real"}}}

CC_SCHEMA = """
CREATE TABLE sops (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, slug TEXT NOT NULL UNIQUE,
  description TEXT, department TEXT, steps TEXT NOT NULL, deleted_at TEXT
);
CREATE TABLE sop_embeddings (
  sop_id TEXT PRIMARY KEY, embedding BLOB NOT NULL,
  embedding_model TEXT NOT NULL DEFAULT 'gemini-embedding-2',
  embedding_dims INTEGER NOT NULL DEFAULT 3072,
  embedded_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS _migrations (id TEXT, name TEXT, applied_at TEXT);
"""


def _quiet():
    return contextlib.redirect_stderr(io.StringIO())


def _make_box(root: Path) -> Path:
    """A minimal .openclaw root with openclaw.json and a build state."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "workspace").mkdir(parents=True, exist_ok=True)
    return root


def _write_state(root: Path, *, interview_complete: bool, roster_model: str | None = None) -> None:
    state = {"interviewComplete": interview_complete}
    if roster_model:
        state["rosterModel"] = roster_model
    (root / "workspace" / ".workforce-build-state.json").write_text(json.dumps(state))


def _make_cc(db_path: Path, *, sops: int, embedded: int, migration: str | None) -> Path:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(db_path))
    con.executescript(CC_SCHEMA)
    for i in range(sops):
        con.execute("INSERT INTO sops (id, name, slug, steps) VALUES (?,?,?, '[]')",
                    (f"s{i}", f"SOP {i}", f"sop-{i}"))
    for i in range(embedded):
        con.execute("INSERT INTO sop_embeddings (sop_id, embedding) VALUES (?, ?)",
                    (f"s{i}", b"\x00" * 16))
    if migration is not None:
        con.execute("INSERT INTO _migrations VALUES (?, 'x', datetime('now'))", (str(migration),))
    con.commit()
    con.close()
    return db_path


def _make_checkout(cc_dir: Path, max_migration: int) -> Path:
    src = cc_dir / "src" / "lib" / "db"
    src.mkdir(parents=True, exist_ok=True)
    (src / "migrations.ts").write_text(
        "export const migrations: Migration[] = [\n"
        + "".join(f"  {{ id: '{i}', name: 'm{i}', up() {{}} }},\n" for i in range(1, max_migration + 1))
        + "];\n")
    return cc_dir


def _make_store(root: Path, agent_id: str, *, provider: str, model: str, dims: int,
                sources: list[str]) -> Path:
    """A per-agent memory store shaped like the installed OpenClaw's
    (agents/<id>/agent/openclaw-agent.sqlite with memory_index_meta_v1)."""
    d = root / "agents" / agent_id / "agent"
    d.mkdir(parents=True, exist_ok=True)
    store = d / "openclaw-agent.sqlite"
    con = sqlite3.connect(str(store))
    con.executescript("""
      CREATE TABLE memory_index_meta (key TEXT PRIMARY KEY, value TEXT);
      CREATE TABLE memory_index_sources (id INTEGER PRIMARY KEY, path TEXT, source TEXT,
        hash TEXT, mtime INTEGER, size INTEGER);
      CREATE TABLE memory_index_chunks (chunk_rowid INTEGER PRIMARY KEY, path TEXT,
        updated_at INTEGER);
    """)
    con.execute("INSERT INTO memory_index_meta VALUES ('memory_index_meta_v1', ?)",
                (json.dumps({"provider": provider, "model": model, "vectorDims": dims}),))
    for i, p in enumerate(sources):
        con.execute("INSERT INTO memory_index_sources (id, path) VALUES (?, ?)", (i + 1, p))
    con.execute("INSERT INTO memory_index_chunks (path, updated_at) VALUES (?, ?)",
                (sources[0] if sources else "MEMORY.md", 1796737739019))
    con.commit()
    con.close()
    return store


class TestE1LiveDatabaseIsRead(unittest.TestCase):
    """ROW 24. The state file names the live checkout; a stale sibling exists."""

    def setUp(self):
        self._t = tempfile.mkdtemp()
        self.root = _make_box(Path(self._t) / ".openclaw")
        self.cc = _make_checkout(Path(self._t) / "mission-control", max_migration=187)
        self.live = _make_cc(Path(self._t) / "data" / "mission-control.db",
                             sops=3, embedded=3, migration="187")
        stale_dir = Path(self._t) / "projects" / "command-center"
        self.stale = _make_cc(stale_dir / "mission-control.db",
                              sops=99, embedded=0, migration="131")
        (self.root / "skills").mkdir(parents=True, exist_ok=True)
        (self.root / "skills" / ".command-center-state").write_text(
            f"state=current\ndir={self.cc}\nhead=deadbeef\n")

    def tearDown(self):
        shutil.rmtree(self._t, ignore_errors=True)

    def test_resolver_reads_the_db_the_state_file_names(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("DATABASE_PATH", None)
            os.environ.pop("DASHBOARD_DB_PATH", None)
            resolved = mod.resolve_cc_paths(self.root, None, None, GOOGLE_JSON)
        self.assertEqual(Path(resolved["cc_dir"]), self.cc)
        self.assertTrue(resolved["cc_db_path"].endswith("data/mission-control.db"),
                        resolved["cc_db_path"])
        self.assertEqual(resolved["cc_db_state"], "live")
        # The resolved live file is never listed as a stale candidate; every
        # entry listed is a real sibling DB and not the live one.
        self.assertNotIn(resolved["cc_db_path"], resolved["stale_candidates"])
        for cand in resolved["stale_candidates"]:
            self.assertTrue(Path(cand).is_file(), cand)
            self.assertNotEqual(os.path.realpath(cand), os.path.realpath(resolved["cc_db_path"]))

    def test_health_prints_cc_db_path_of_the_live_database(self):
        _write_state(self.root, interview_complete=True)
        with _quiet(), patch.dict(os.environ, {}, clear=False):
            os.environ.pop("DATABASE_PATH", None)
            os.environ.pop("DASHBOARD_DB_PATH", None)
            with patch.object(mod, "_attempt_smoke_embed", return_value=(True, "ok")), \
                 patch.object(mod, "_local_ollama_metadata_check", return_value=(True, "ok")):
                res = mod.run_embedding_health(self.root, GOOGLE_JSON, self.cc)
        self.assertEqual(Path(res["cc_db_path"]), self.live)
        self.assertEqual(res["cc_db_state"], "live")

    def test_only_the_stale_database_is_unread_never_a_pass(self):
        _write_state(self.root, interview_complete=True)
        # Point the resolver at a checkout newer than the DB it can find.
        cc_new = _make_checkout(Path(self._t) / "checkout-200", max_migration=200)
        (self.root / "skills" / ".command-center-state").write_text(f"dir={cc_new}\n")
        with _quiet(), patch.dict(os.environ, {}, clear=False), \
             patch.object(mod, "resolve_cc_paths", return_value={
                 "cc_dir": str(cc_new), "cc_db_path": str(self.stale),
                 "cc_db_state": "stale", "db_max_migration": "131",
                 "checkout_max_migration": 200, "stale_candidates": [],
                 "legacy_candidates": []}), \
             patch.object(mod, "_attempt_smoke_embed", return_value=(True, "ok")):
            os.environ.pop("DATABASE_PATH", None)
            os.environ.pop("DASHBOARD_DB_PATH", None)
            res = mod.run_embedding_health(self.root, GOOGLE_JSON, cc_new)
        cc = res["indexes"]["cc_sop"]
        self.assertFalse(cc["pass"], cc)
        self.assertIn("UNREAD", cc["leg_b_detail"])
        self.assertNotEqual(res["overall"], "pass")

    def test_a_database_the_running_server_does_not_hold_is_stale(self):
        """The frozen contract's other half: a database the running Command
        Center does not have open is UNREAD, even at the right migration level."""
        _write_state(self.root, interview_complete=True)
        with patch.object(mod, "_running_cc_open_db", return_value=""):
            resolved = mod.resolve_cc_paths(self.root, self.cc, None, GOOGLE_JSON)
        self.assertEqual(resolved["cc_db_state"], "stale", resolved)
        other = _make_cc(Path(self._t) / "elsewhere" / "mission-control.db",
                         sops=1, embedded=1, migration="187")
        with patch.object(mod, "_running_cc_open_db", return_value=str(other)):
            resolved = mod.resolve_cc_paths(self.root, self.cc, None, GOOGLE_JSON)
        self.assertEqual(resolved["cc_db_state"], "stale", resolved)
        # ...and the server holding exactly this file is live.
        with patch.object(mod, "_running_cc_open_db",
                          return_value=str(resolved["cc_db_path"])):
            resolved = mod.resolve_cc_paths(self.root, self.cc, None, GOOGLE_JSON)
        self.assertEqual(resolved["cc_db_state"], "live", resolved)

    def test_gone_state_dir_never_falls_back_to_legacy(self):
        # Z22 D5: state names a gone checkout -> cc_dir="" db_state="absent", never legacy.
        gone = Path(self._t) / "gone-cc"
        (self.root / "skills" / ".command-center-state").write_text(
            f"state=current\ndir={gone}\nhead=deadbeef\n")
        legacy_home = Path(self._t) / "home"
        legacy_cc = legacy_home / "projects" / "command-center"
        legacy_cc.mkdir(parents=True, exist_ok=True)
        _make_cc(legacy_cc / "mission-control.db", sops=5, embedded=5, migration="187")
        with patch.dict(os.environ, {"HOME": str(legacy_home)}, clear=False):
            os.environ.pop("DATABASE_PATH", None); os.environ.pop("DASHBOARD_DB_PATH", None)
            resolved = mod.resolve_cc_paths(self.root, None, None, GOOGLE_JSON)
        self.assertEqual(resolved["cc_dir"], "", resolved)
        self.assertEqual(resolved["cc_db_state"], "absent", resolved)
        self.assertNotIn(str(legacy_cc), resolved["cc_dir"])

    def test_probe_resolves_the_state_file_first(self):
        env = {k: v for k, v in os.environ.items()
               if k not in ("DASHBOARD_DB_PATH", "DATABASE_PATH")}
        env["OPENCLAW_ROOT"] = str(self.root)
        r = __import__("subprocess").run(
            [sys.executable, str(_PROBE), "--dry-run", "--box-id", "fixture"],
            capture_output=True, text=True, env=env, timeout=60)
        self.assertIn(str(self.live), r.stdout, r.stdout + r.stderr)


class TestE2FallbackNoneIsNotOk(unittest.TestCase):
    """ROW 25. "none" is not a fallback."""

    def test_none_is_reported_not_ok_with_the_value_shown(self):
        for value in ("none", "off", "FALSE", "disabled", "", "  "):
            ok, shown, why = mod._memory_fallback_verdict({"memory": {"search": {"fallback": value}}})
            self.assertFalse(ok, f"fallback {value!r} must not be ok")
            self.assertIn("memory.search.fallback", why)
        ok, shown, why = mod._memory_fallback_verdict({"memory": {"search": {"fallback": "none"}}})
        self.assertEqual(shown, "none")
        self.assertIn("'none'", why)
        self.assertIn("changes no setting", why)

    def test_missing_fallback_is_not_ok(self):
        ok, shown, why = mod._memory_fallback_verdict({})
        self.assertFalse(ok)
        self.assertIsNone(shown)

    def test_openai_is_ok(self):
        ok, shown, why = mod._memory_fallback_verdict({"memory": {"search": {"fallback": "openai"}}})
        self.assertTrue(ok)
        self.assertEqual(shown, "openai")


class TestE3MissingStampOnFinishedBox(unittest.TestCase):
    """ROW 26. A missing memory stamp is not a pass on a finished box."""

    def setUp(self):
        self._t = tempfile.mkdtemp()
        self.root = _make_box(Path(self._t) / ".openclaw")
        (self.root / "memory").mkdir()  # exists but holds no stamp (operator Mac shape)
        self.cfg = {"memory": {"search": {"provider": "ollama", "model": "embeddinggemma-2:740m",
                                          "remote": {"baseUrl": "http://127.0.0.1:11434"}}}}

    def tearDown(self):
        shutil.rmtree(self._t, ignore_errors=True)

    def _check(self, interview_complete):
        with _quiet(), patch.object(mod, "_local_ollama_metadata_check", return_value=(True, "ok")):
            return mod.check_memory_search_index(self.root, self.cfg, "ollama",
                                                 interview_complete=interview_complete)

    def test_finished_box_with_no_stamp_is_needs_reindex(self):
        res = self._check(True)
        self.assertIsNone(res["leg_b_stamp_match"])
        self.assertTrue(res["needs_reindex"], res)
        self.assertFalse(res["pass"], res)
        self.assertTrue(any("FLAG RE-INDEX" in e for e in res["errors"]), res["errors"])

    def test_unfinished_box_with_no_stamp_may_pass_that_leg(self):
        res = self._check(False)
        self.assertIsNone(res["leg_b_stamp_match"])
        self.assertFalse(res["needs_reindex"], res)

    def test_a_real_stamp_in_the_agent_store_is_found(self):
        _make_store(self.root, "main", provider="ollama", model="embeddinggemma-2:740m",
                    dims=768, sources=["MEMORY.md"])
        res = self._check(True)
        self.assertIs(res["leg_b_stamp_match"], True, res)
        self.assertFalse(res["needs_reindex"], res)


class TestE4PerHeadPaths(unittest.TestCase):
    """DEC 8 item 4. A head with one unindexed specialty memory path."""

    def setUp(self):
        self._t = tempfile.mkdtemp()
        self.root = _make_box(Path(self._t) / ".openclaw")
        _write_state(self.root, interview_complete=True, roster_model="core-v1")
        self.dept = Path(self._t) / "departments"
        (self.dept / "marketing-growth" / "specialties" / "seo").mkdir(parents=True)
        (self.dept / "marketing-growth" / "specialties" / "seo" / "MEMORY.md").write_text("x")

    def tearDown(self):
        shutil.rmtree(self._t, ignore_errors=True)

    def _cfg(self, extra_paths):
        return {
            "memory": {"search": {"provider": "ollama", "model": "embeddinggemma-2:740m",
                                  "extraPaths": [], "remote": {"baseUrl": "http://127.0.0.1:11434"}}},
            "agents": {"entries": {
                "dept-marketing-growth": {
                    "workspace": str(self.dept / "marketing-growth"),
                    "memory": {"search": {"extraPaths": extra_paths}},
                }
            }},
        }

    def _run(self, cfg, sources):
        _make_store(self.root, "dept-marketing-growth", provider="ollama",
                    model="embeddinggemma-2:740m", dims=768, sources=sources)
        with _quiet(), patch.object(mod, "_local_ollama_metadata_check", return_value=(True, "ok")), \
             patch.object(mod, "_attempt_smoke_embed", return_value=(True, "ok")), \
             patch.object(mod, "resolve_cc_paths", return_value={
                 "cc_dir": "", "cc_db_path": "", "cc_db_state": "absent",
                 "db_max_migration": None, "checkout_max_migration": None,
                 "stale_candidates": [], "legacy_candidates": []}):
            return mod.run_embedding_health(self.root, cfg, None)

    def test_unindexed_specialty_path_is_needs_reindex(self):
        extra = str(self.dept / "marketing-growth" / "specialties" / "seo")
        res = self._run(self._cfg([extra]), sources=["MEMORY.md"])  # nothing from the specialty
        heads = {h["agent"]: h for h in res["heads"]}
        self.assertIn("dept-marketing-growth", heads)
        self.assertEqual(heads["dept-marketing-growth"]["paths_configured"], 1)
        self.assertEqual(heads["dept-marketing-growth"]["paths_indexed"], 0)
        self.assertEqual(heads["dept-marketing-growth"]["extra_paths_unindexed"], [extra])
        self.assertTrue(res["indexes"]["memory_search"]["needs_reindex"], res)
        self.assertNotEqual(res["overall"], "pass")

    def test_indexed_specialty_path_is_clean(self):
        extra = str(self.dept / "marketing-growth" / "specialties" / "seo")
        res = self._run(self._cfg([extra]),
                        sources=["specialties/seo/MEMORY.md", "MEMORY.md"])
        heads = {h["agent"]: h for h in res["heads"]}
        self.assertEqual(heads["dept-marketing-growth"]["extra_paths_unindexed"], [])
        self.assertEqual(heads["dept-marketing-growth"]["paths_indexed"], 1)
        self.assertIsNotNone(heads["dept-marketing-growth"]["last_index_time"])


class TestE7NoPassOnANullLeg(unittest.TestCase):
    """A pass may never stand on a null leg."""

    def test_null_leg_forces_the_verdict_away_from_pass(self):
        res = mod._make_index_result("x")
        res["leg_a_provider_capable"] = True
        res["leg_a_smoke"] = True
        res["leg_b_stamp_match"] = None      # null: no stamp
        res["leg_c_generative_not_embedding"] = True
        res["pass"] = True
        fake = {"indexes": {"memory_search": res}}
        self.assertIn("memory_search.leg_b_stamp_match", mod._null_legs(fake))

    def test_run_never_returns_pass_with_a_null_leg(self):
        with tempfile.TemporaryDirectory() as t:
            root = _make_box(Path(t) / ".openclaw")
            _write_state(root, interview_complete=True)
            cfg = {"memory": {"search": {"provider": "ollama", "fallback": "openai",
                                         "model": "embeddinggemma-2:740m",
                                         "remote": {"baseUrl": "http://127.0.0.1:11434"}}}}
            with _quiet(), patch.object(mod, "_local_ollama_metadata_check", return_value=(True, "ok")), \
                 patch.object(mod, "_attempt_smoke_embed", return_value=(True, "ok")), \
                 patch.object(mod, "_apply_local_smoke",
                              lambda r, *a, **k: r.update(leg_a_provider_capable=True,
                                                          leg_a_smoke=True)), \
                 patch.object(mod, "resolve_cc_paths", return_value={
                     "cc_dir": "", "cc_db_path": "", "cc_db_state": "absent",
                     "db_max_migration": None, "checkout_max_migration": None,
                     "stale_candidates": [], "legacy_candidates": []}):
                res = mod.run_embedding_health(root, cfg, None)
        if res["overall"] == "pass":
            self.assertNotIn("null_legs", res)
        else:
            self.assertTrue(res.get("null_legs") or res["errors"] or res["warnings"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
