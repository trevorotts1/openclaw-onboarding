#!/usr/bin/env python3
"""CANARY R3 F1 (rerun2 item 1): no configured agent may carry a retiring row.

Fixture uses real box shape from 2026-12-11 rerun logs:
  <root>/openclaw.json  agents.entries incl. dept-healer, dept-audio
  <root>/state/openclaw.sqlite  agent_deletion_journal rows exactly as saved
  in gw-journal-rows-removed-20261211.json (phase='retiring',
  cleanup_completed=1, delete_files=0, created_at epoch ms).

Stub gateway mirrors test_canary_convert_finish.STUB and also writes a
journal row on agents.delete (as real gateway does), so converter fold
must finish retirement atomically.

Run: python3 -I tests/unit/canary-r3-f1-retiring-atomic.test.py
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "23-ai-workforce-blueprint" / "scripts"
CONVERTER = SCRIPTS / "core-company-convert.py"
UPDATER = REPO / "update-skills.sh"

sys.path.insert(0, str(SCRIPTS))
from test_wfc_core09_convert import build_tree  # noqa: E402

STUB = r'''#!%(python)s
import json, os, sqlite3, sys, time
ROOT = os.environ["STUB_BOX"]
CFG = os.path.join(ROOT, "openclaw.json")
JOBS = os.environ.get("STUB_JOBS") or ""

def load(p):
    with open(p) as h: return json.load(h)
def save(p, v):
    tmp = p + ".tmp"
    with open(tmp, "w") as h: json.dump(v, h, indent=2)
    os.replace(tmp, p)
def journal_delete(agent):
    db = os.path.join(ROOT, "state", "openclaw.sqlite")
    os.makedirs(os.path.dirname(db), exist_ok=True)
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE IF NOT EXISTS agent_deletion_journal(agent_id TEXT PRIMARY KEY, operation_id TEXT, agent_dir TEXT, workspace_dir TEXT, sessions_dir TEXT, database_paths_json TEXT, cleanup_paths_json TEXT, created_at INTEGER, cleanup_completed INTEGER, delete_files INTEGER, phase TEXT)")
    con.execute("INSERT OR REPLACE INTO agent_deletion_journal VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (agent, "op-" + agent, os.path.join(ROOT, "agents", agent),
         os.path.join(ROOT, "workspace", "departments", agent[5:] if agent.startswith("dept-") else agent),
         os.path.join(ROOT, "agents", agent, "sessions"), "[]", "[]", int(time.time()*1000), 1, 0, "retiring"))
    con.commit(); con.close()
def apply_delete(agent):
    journal_delete(agent)
    cfg = load(CFG); entries = (cfg.get("agents") or {}).get("entries") or {}
    if agent in entries:
        del entries[agent]
        cfg["bindings"] = [b for b in (cfg.get("bindings") or []) if str(b.get("agentId") or "") != agent]
        save(CFG, cfg)
    if JOBS and os.path.isfile(JOBS):
        jobs = [j for j in load(JOBS) if str(j.get("agent") or j.get("agentId") or "") != agent]
        save(JOBS, jobs)

args = sys.argv[1:]
if args[:2] == ["gateway", "call"] and len(args) >= 3 and args[2] == "--help":
    print("Usage: openclaw gateway call [options] <method>"); raise SystemExit(0)
if args[:2] == ["gateway", "call"] and len(args) >= 3:
    method = args[2]
    if method == "health":
        print("{'ok': true}"); raise SystemExit(0)
    if method == "agents.delete":
        params = json.loads(args[args.index("--params") + 1])
        if not isinstance(params, dict) or "agentId" not in params:
            print("Gateway call failed: invalid agents.delete params: must have required property 'agentId'"); raise SystemExit(1)
        apply_delete(params["agentId"]); print("deleted"); raise SystemExit(0)
if args[:2] == ["agents", "delete"] and "--help" in args:
    print("usage: openclaw agents delete [options] <id>"); raise SystemExit(0)
if args[:2] == ["agents", "list"]:
    cfg = load(CFG)
    rows = [dict(v, id=k) for k, v in ((cfg.get("agents") or {}).get("entries") or {}).items()]
    print(json.dumps({"agents": rows})); raise SystemExit(0)
if args[:2] == ["sessions", "list"]:
    print(os.environ.get("STUB_SESSIONS") or "[]"); raise SystemExit(0)
if args[:2] == ["cron", "edit"] and len(args) >= 3 and args[2] == "--help":
    print("usage: openclaw cron edit <id> --agent <agentId>"); raise SystemExit(0)
if args[:2] == ["cron", "list"]:
    if not JOBS or not os.path.isfile(JOBS):
        print("no jobs file"); raise SystemExit(2)
    print(json.dumps({"jobs": load(JOBS), "hasMore": False, "nextOffset": None})); raise SystemExit(0)
if args[:2] == ["cron", "edit"] and len(args) >= 3:
    job_id = args[2]
    if "--agent" not in args:
        print("no agent flag"); raise SystemExit(2)
    head = args[args.index("--agent") + 1]; jobs = load(JOBS)
    for job in jobs:
        if str(job.get("id") or job.get("name")) == job_id:
            job["agent"] = head; save(JOBS, jobs); print("edited"); raise SystemExit(0)
    print("job not found"); raise SystemExit(1)
print("unsupported"); raise SystemExit(2)
'''

JOBS = [
    {"id": "rr1", "name": "rr-repair-desk-nightly", "agent": "dept-rescue-rangers"},
    {"id": "rr2", "name": "rr-check-morning", "agent": "dept-rescue-rangers"},
    {"id": "j1", "name": "client-daily-digest", "agent": "dept-video"},
    {"id": "j2", "name": "client-weekly", "agent": "dept-marketing"},
]


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2), encoding="utf-8")


def journal_rows(root):
    db = Path(root) / "state" / "openclaw.sqlite"
    if not db.is_file():
        return []
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        has = con.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' "
            "AND name='agent_deletion_journal'").fetchone()[0]
        if not has:
            return []
        cols = [r[1] for r in con.execute("PRAGMA table_info(agent_deletion_journal)")]
        rows = [dict(zip(cols, r)) for r in
                con.execute("SELECT * FROM agent_deletion_journal")]
        return rows
    finally:
        con.close()


def configured_ids(root):
    cfg = json.loads((Path(root) / "openclaw.json").read_text())
    return {str(k).lower() for k in
            ((cfg.get("agents") or {}).get("entries") or {})}


def conflicts(root):
    return [r for r in journal_rows(root)
            if str(r.get("agent_id") or "").lower() in configured_ids(root)]


def seed_journal_row(root, agent_id):
    db = Path(root) / "state" / "openclaw.sqlite"
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(db))
    con.execute(
        "CREATE TABLE IF NOT EXISTS agent_deletion_journal"
        "(agent_id TEXT PRIMARY KEY, operation_id TEXT, agent_dir TEXT, "
        "workspace_dir TEXT, sessions_dir TEXT, database_paths_json TEXT, "
        "cleanup_paths_json TEXT, created_at INTEGER, cleanup_completed INTEGER, "
        "delete_files INTEGER, phase TEXT)")
    con.execute(
        "INSERT OR REPLACE INTO agent_deletion_journal VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (agent_id, "51c8ba41-d18e-46ff-9a98-f2e5a50fe2e5",
         str(Path(root) / "agents" / agent_id),
         str(Path(root) / "workspace" / "departments" / agent_id[5:]),
         str(Path(root) / "agents" / agent_id / "sessions"),
         "[]", "[]", 1796943062422, 1, 0, "retiring"))
    con.commit()
    con.close()


class R3F1RetiringAtomic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="canary-r3-f1-"))
        cls.stub = cls.tmp / "bin"
        cls.stub.mkdir()
        cls.base = build_tree(cls.tmp / "base" / ".openclaw", cls.stub)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def fresh(self, name):
        write_json(self.stub / "jobs.json", JOBS)
        dst = self.tmp / name / ".openclaw"
        shutil.copytree(self.base, dst)
        return dst

    def env(self, root):
        env = dict(os.environ)
        env["HOME"] = str(Path(root).parent)
        env["PATH"] = str(self.stub) + os.pathsep + env.get("PATH", "")
        env["STUB_BOX"] = str(root)
        env["STUB_JOBS"] = str(self.stub / "jobs.json")
        return env

    def run_conv(self, root):
        exe = self.stub / "openclaw"
        exe.write_text(STUB % {"python": sys.executable}, encoding="utf-8")
        exe.chmod(0o755)
        return subprocess.run(
            [sys.executable, "-I", str(CONVERTER), "--root", str(root),
             "--apply", "--phase", "convert"],
            capture_output=True, text=True, timeout=600, env=self.env(root))

    def test_converter_never_leaves_retiring_row_for_configured_agent(self):
        # Rerun shape: dept-audio + dept-video configured AND retiring rows.
        # Converter folds dept-video -> row must be finished (gone) atomically
        # with config removal; dept-audio is not foldable here? It IS a shipped
        # specialty in fixture, so it folds too. dept-healer-style kept row:
        # pre-seed a row for dept-presentations (KEPT by name) -> converter must
        # clear that row (only) and keep the agent configured.
        root = self.fresh("conv")
        seed_journal_row(root, "dept-presentations")
        self.assertEqual([r["agent_id"] for r in conflicts(root)],
                         ["dept-presentations"])
        proc = self.run_conv(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("STATUS=consolidated", proc.stdout, proc.stdout + proc.stderr)
        self.assertEqual(conflicts(root), [], journal_rows(root))
        self.assertIn("dept-presentations", configured_ids(root))

    def test_updater_repair_clears_row_for_kept_agent_keeps_config(self):
        # Extract REAL updater helpers verbatim (same pattern as
        # canary-updater-consolidation-safe.test.sh) and run pre-restart repair.
        root = self.fresh("updater")
        cfg = root / "openclaw.json"
        seed_journal_row(root, "dept-presentations")  # kept live agent
        seed_journal_row(root, "dept-graphics")       # folded id, still configured = split state
        # Converter receipt is the authority: dept-graphics retired+done,
        # dept-presentations a live kept agent.
        write_json(root / "workspace" / ".core-company-convert.receipt.json",
                   {"retired": [{"id": "dept-graphics", "done": True}]})
        home = Path(root).parent
        helpers = home / "helpers.inc"
        names = ["_oc_root_dir", "_oc_journal_deleted_ids",
                 "_oc_strip_journal_deleted", "_oc_repair_retiring_conflicts"]
        text = UPDATER.read_text(encoding="utf-8")
        chunks = []
        for fn in names:
            needle = fn + "() {"
            start = text.index(needle)
            end = text.index("\n}\n", start) + 3
            chunks.append(text[start:end])
        helpers.write_text("\n".join(chunks), encoding="utf-8")
        script = (
            'HOME="$1"; export HOME\n'
            'source "$2"\n'
            '_oc_repair_retiring_conflicts "$3"\n'
        )
        proc = subprocess.run(
            ["bash", "-c", script, "x", str(home), str(helpers), str(cfg)],
            capture_output=True, text=True, timeout=120, env=self.env(root))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(conflicts(root), [], journal_rows(root))
        ids = configured_ids(root)
        self.assertIn("dept-presentations", ids,
                      "live kept agent must stay configured; only its row clears")
        self.assertNotIn("dept-graphics", ids,
                         "journal-deleted id must leave config in same repair")


if __name__ == "__main__":
    unittest.main(verbosity=2)
