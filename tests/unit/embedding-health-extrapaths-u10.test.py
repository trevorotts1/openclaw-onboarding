#!/usr/bin/env python3
"""embedding-health false-negative repairs (2026-12-31 roll).

  * a directory extraPath inside an agent's own workspace is stored relative
    (memory/ROSTER.md): it is covered, not UNINDEXED;
  * a master-files memory dir whose files are indexed as memory/TOOLS.md is covered;
  * a missing or empty extraPath directory is skipped, not counted unindexed;
  * an agent whose memory.search.provider is none (fts-only) is skipped;
  * a true unindexed specialty path still fails (control);
  * GOOGLE_AI_STUDIO_API_KEY (shell or the Command Center .env.local) is an
    accepted Google key name;
  * a legacy agents/main store that is not configured is not preferred over the
    configured agents' stores when the stamp is read.

Run: python3 tests/unit/embedding-health-extrapaths-u10.test.py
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

tempfile.tempdir = tempfile.mkdtemp(prefix="onb-test-")
atexit.register(shutil.rmtree, tempfile.tempdir, True)

_HERE = Path(__file__).parent
_REPO_ROOT = _HERE.parent.parent
_SHARED_UTILS = _REPO_ROOT / "shared-utils"

_spec = importlib.util.spec_from_file_location("embedding_health", _SHARED_UTILS / "embedding_health.py")
assert _spec is not None and _spec.loader is not None
mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mod)  # type: ignore

SCHEMA = """
CREATE TABLE sops (id TEXT PRIMARY KEY, name TEXT NOT NULL, slug TEXT NOT NULL UNIQUE,
  description TEXT, version INTEGER DEFAULT 1, department TEXT, task_keywords TEXT,
  steps TEXT NOT NULL, success_criteria TEXT, persona_hints TEXT, deleted_at TEXT);
CREATE TABLE sop_embeddings (sop_id TEXT PRIMARY KEY, embedding BLOB NOT NULL,
  embedding_model TEXT NOT NULL DEFAULT 'gemini-embedding-2',
  embedding_dims INTEGER NOT NULL DEFAULT 3072,
  embedded_at TEXT NOT NULL DEFAULT (datetime('now')));
"""


def _quiet():
    return contextlib.redirect_stderr(io.StringIO())


def _make_store(root: Path, agent_id: str, *, provider: str, model: str, dims: int,
                sources: list[str]) -> Path:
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


class TestExtraPathCoverage(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.root = Path(self.t) / ".openclaw"
        self.root.mkdir(parents=True)

    def tearDown(self):
        shutil.rmtree(self.t, ignore_errors=True)

    def test_workspace_internal_memory_dir_is_covered(self):
        ws = self.root / "workspace" / "departments" / "general-task"
        (ws / "memory").mkdir(parents=True)
        (ws / "memory" / "ROSTER.md").write_text("roster\n")
        extra = str(ws / "memory")
        self.assertTrue(mod._extra_path_covered(extra, ["memory/ROSTER.md"], self.root, str(ws)))
        self.assertFalse(mod._extra_path_covered(extra, ["MEMORY.md"], self.root, str(ws)))

    def test_symlinked_workspace_memory_dir_is_covered(self):
        real = self.root / "workspace" / "departments" / "operations-delivery" / "general-task"
        (real / "memory").mkdir(parents=True)
        (real / "memory" / "TOOLS.md").write_text("tools\n")
        link = self.root / "workspace" / "departments" / "general-task"
        os.symlink("operations-delivery/general-task", link)
        extra = str(link / "memory")
        self.assertTrue(mod._extra_path_covered(extra, ["memory/TOOLS.md"], self.root, str(link)))
        self.assertTrue(mod._extra_path_covered(extra, ["memory/TOOLS.md"], self.root, str(real)))

    def test_master_files_memory_dir_matches_relative_source(self):
        extra_dir = Path(self.t) / "master-files" / "media-boss-pro" / "departments" / "ai-systems" / "memory"
        extra_dir.mkdir(parents=True)
        (extra_dir / "TOOLS.md").write_text("x" * 100)
        (extra_dir / "USER.md").write_text("y" * 100)
        ws = Path(self.t) / "elsewhere" / "workspace"
        ws.mkdir(parents=True)
        self.assertTrue(mod._extra_path_covered(str(extra_dir), ["memory/TOOLS.md", "memory/USER.md"],
                                                self.root, str(ws)))
        self.assertFalse(mod._extra_path_covered(str(extra_dir), ["MEMORY.md"], self.root, str(ws)))

    def test_empty_and_missing_dirs_are_not_unindexed(self):
        ws = self.root / "workspace" / "departments" / "finance-legal"
        (ws / "memory").mkdir(parents=True)
        (ws / "memory" / "zero.md").write_text("")
        self.assertTrue(mod._extra_path_covered(str(ws / "memory"), ["MEMORY.md"], self.root, str(ws)))
        self.assertTrue(mod._extra_path_covered(str(ws / "absent" / "memory"), ["MEMORY.md"], self.root, str(ws)))


class TestProviderNoneSkipped(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.root = Path(self.t) / ".openclaw"
        (self.root / "workspace").mkdir(parents=True)
        (self.root / "workspace" / ".workforce-build-state.json").write_text(
            json.dumps({"interviewComplete": True, "rosterModel": "core-v1"}))
        self.dept = Path(self.t) / "departments"
        (self.dept / "staff" / "memory").mkdir(parents=True)

    def tearDown(self):
        shutil.rmtree(self.t, ignore_errors=True)

    def test_agent_with_provider_none_is_skipped(self):
        cfg = {
            "memory": {"search": {"provider": "ollama", "remote": {"baseUrl": "http://127.0.0.1:11434"}}},
            "agents": {"entries": {
                "dept-staff-bb": {
                    "workspace": str(self.dept / "staff"),
                    "memory": {"search": {"provider": "none",
                                          "extraPaths": [str(self.dept / "staff" / "memory")]}},
                },
                "dept-kept": {
                    "workspace": str(self.dept / "staff"),
                    "memory": {"search": {"extraPaths": [str(self.dept / "staff" / "memory")]}},
                },
            }},
        }
        heads = {h["agent"]: h for h in mod._report_heads(self.root, cfg)}
        self.assertNotIn("dept-staff-bb", heads)
        self.assertIn("dept-kept", heads)


class TestApiKeyAliases(unittest.TestCase):
    def test_alias_resolves_from_extra_env_and_shell(self):
        with patch.dict(os.environ, {}, clear=True), \
             patch.object(mod, "_get_gateway_env_file", return_value={}):
            self.assertEqual(
                mod._get_api_key("GOOGLE_API_KEY", {},
                                 extra_env={"GOOGLE_AI_STUDIO_API_KEY": "fake-alias-key"}),
                "fake-alias-key")
            os.environ["GOOGLE_AI_STUDIO_API_KEY"] = "fake-shell-alias"
            self.assertEqual(mod._get_api_key("GOOGLE_API_KEY", {}), "fake-shell-alias")

    def test_cc_sop_leg_a_finds_key_in_cc_env_local(self):
        cc = Path(tempfile.mkdtemp(dir=tempfile.tempdir))
        (cc / ".env.local").write_text("GOOGLE_AI_STUDIO_API_KEY=fake-cc-key\n")
        con = sqlite3.connect(str(cc / "mission-control.db"))
        con.executescript(SCHEMA)
        con.execute("INSERT INTO sops (id, name, slug, steps) VALUES ('s1','SOP 1','sop-1','[]')")
        con.commit()
        con.close()
        with patch.dict(os.environ, {}, clear=True), \
             patch.object(mod, "_get_gateway_env_file", return_value={}), \
             patch.object(mod, "_attempt_smoke_embed", return_value=(True, "ok")), \
             patch.object(mod, "_read_cc_sop_stamp", return_value=None), \
             _quiet():
            res = mod.check_cc_sop_index(cc, {}, generative_provider="anthropic",
                                         expected_sop_count=1,
                                         db_path_override=str(cc / "mission-control.db"),
                                         cc_db_state="live")
        self.assertTrue(res["leg_a_provider_capable"], res)
        self.assertFalse(any("no embedding-capable key" in e for e in res["errors"]), res["errors"])


class TestLegacyMainStampNotPreferred(unittest.TestCase):
    def test_configured_agent_store_stamp_wins_over_unconfigured_main(self):
        t = tempfile.mkdtemp()
        try:
            root = Path(t) / ".openclaw"
            root.mkdir(parents=True)
            _make_store(root, "main", provider="gemini", model="gemini-embedding-2", dims=3072,
                        sources=["MEMORY.md"])
            dept = Path(t) / "departments" / "general-task"
            (dept / "memory").mkdir(parents=True)
            (dept / "memory" / "ROSTER.md").write_text("roster\n")
            _make_store(root, "dept-general-task", provider="ollama",
                        model="embeddinggemma-2:740m", dims=768, sources=["memory/ROSTER.md"])
            cfg = {
                "memory": {"search": {"provider": "ollama", "model": "embeddinggemma-2:740m",
                                      "remote": {"baseUrl": "http://127.0.0.1:11434"}}},
                "agents": {"entries": {
                    "dept-general-task": {
                        "workspace": str(dept),
                        "memory": {"search": {"extraPaths": [str(dept / "memory")]}},
                    },
                }},
            }
            with _quiet(), patch.object(mod, "_local_ollama_metadata_check", return_value=(True, "ok")), \
                 patch.dict(os.environ, {}, clear=True), \
                 patch.object(mod, "_get_gateway_env_file", return_value={}):
                res = mod.check_memory_search_index(root, cfg, "ollama", interview_complete=True)
            self.assertIs(res["leg_b_stamp_match"], True, res)
            self.assertIn("ollama", res["leg_b_detail"], res)
        finally:
            shutil.rmtree(t, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
