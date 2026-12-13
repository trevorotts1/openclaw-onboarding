#!/usr/bin/env python3
"""retire-agent.py on throwaway boxes (R2, ORDER-RETIRED-AGENTS.md).

Run::

    python3 -I test_retire_agent.py

Nothing live is read or written: every run points --root at a temp fixture
and PATH holds no openclaw binary (the cron store under test is the state
DB / config store inside the fixture, never a CLI).

Cases:
  refuse    binding + enabled cron and no --force: rc3, tree hashes unchanged
  clean     no binding, only a disabled cron job: rc0 without --force
  forced    --force: folder moved intact, entries+bindings scrubbed from
            openclaw.json/.bak/.last-good, journal row gone, cron exported
  undo      --undo after a forced retire: whole-tree hashes equal the original
  second    a second retire refuses rc2 already-retired, nothing changes
  missing   unknown agent rc2; undo of a not-retired agent rc2
  cfgcron   config-store cron jobs: refuse rc3, forced retire, undo restores
  telegram  telegram account bound to the agent: refuse rc3 without --force;
            forced retire removes only that account from every config copy,
            receipt/stdout carry REDACTED never the token, undo restores the
            shape (token re-entered by operator), live account intact
  guard     no auto path: update-skills.sh / converter never name retire-agent
"""
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import pathlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
SCRIPT = HERE / "retire-agent.py"
TARGET = "dept-video"
CLEAN = "clean-agent"
CFGCRON = "cfgcron-agent"
TG_AGENT = "claudecode-gr"
TG_TOKEN = "FAKE-TOKEN-must-never-appear"
LIVE_TOKEN = "FAKE-LIVE-TOKEN-keep-intact"


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def sha_tree(root):
    out = {}
    root = Path(root)
    for path in sorted(root.rglob("*")):
        if path.is_file() and not path.is_symlink():
            out[str(path.relative_to(root))] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


def db_dump(root):
    """Logical rows of both DB tables. SQLite file bytes never round-trip
    (the header change counter moves on every commit), so the state DB is
    compared as rows; every other file is compared byte-for-byte."""
    db = Path(root) / "state" / "openclaw.sqlite"
    con = sqlite3.connect("file:%s?mode=ro" % db, uri=True)
    try:
        cron = con.execute(
            "SELECT store_key, job_id, job_json, agent_id, sort_order FROM cron_jobs ORDER BY sort_order"
        ).fetchall()
        journal = con.execute(
            "SELECT agent_id, cleanup_completed, phase FROM agent_deletion_journal ORDER BY agent_id"
        ).fetchall()
    finally:
        con.close()
    return cron, journal


# Real live DDL (read-only from ~/.openclaw/state/openclaw.sqlite, 2026-12-13).
# The retired fake schema (status column) is what let retire-agent crash live.
REAL_JOURNAL_DDL = """CREATE TABLE agent_deletion_journal (
  agent_id TEXT PRIMARY KEY,
  operation_id TEXT NOT NULL DEFAULT '',
  agent_dir TEXT NOT NULL,
  workspace_dir TEXT NOT NULL,
  sessions_dir TEXT NOT NULL,
  database_paths_json TEXT NOT NULL DEFAULT '[]',
  cleanup_paths_json TEXT NOT NULL DEFAULT '[]',
  created_at INTEGER NOT NULL,
  cleanup_completed INTEGER NOT NULL DEFAULT 0,
  delete_files INTEGER NOT NULL DEFAULT 1
, phase TEXT) STRICT"""
REAL_CRON_DDL = """CREATE TABLE "cron_jobs" (
  store_key TEXT NOT NULL,
  job_id TEXT NOT NULL,
  declaration_key TEXT,
  owner_agent_id TEXT,
  name TEXT NOT NULL,
  description TEXT,
  enabled INTEGER NOT NULL,
  agent_id TEXT,
  payload_kind TEXT NOT NULL,
  job_json TEXT NOT NULL,
  state_json TEXT NOT NULL DEFAULT '{}',
  runtime_updated_at_ms INTEGER,
  schedule_identity TEXT,
  sort_order INTEGER NOT NULL DEFAULT 0,
  updated_at INTEGER NOT NULL, grant_definition_revision TEXT, grant_definition_generation INTEGER, grant_definition_updated_at INTEGER,
  PRIMARY KEY (store_key, job_id)
) STRICT"""
NOW_MS = 1794000000000


def make_db(root):
    db = Path(root) / "state" / "openclaw.sqlite"
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(db))
    try:
        con.execute(REAL_CRON_DDL)
        con.execute(REAL_JOURNAL_DDL)
        jobs = [
            ("j-main", {"id": "j-main", "name": "main-daily", "agent": "main", "enabled": True}, "main", 0),
            ("j-target-on", {"id": "j-target-on", "name": "target-on", "agent": TARGET, "enabled": True}, TARGET, 1),
            ("j-target-off", {"id": "j-target-off", "name": "target-off", "agentId": CLEAN, "enabled": False}, CLEAN, 2),
        ]
        for jid, job, agent, order in jobs:
            con.execute(
                "INSERT INTO cron_jobs (store_key, job_id, name, enabled, agent_id,"
                " payload_kind, job_json, sort_order, updated_at)"
                " VALUES ('main',?,?,?,?, 'command',?,?,?)",
                (jid, job["name"], 1 if job.get("enabled") else 0, agent,
                 json.dumps(job), order, NOW_MS))
        for aid, phase, done in ((TARGET, "retiring", 0), ("main", "retiring", 1)):
            con.execute(
                "INSERT INTO agent_deletion_journal (agent_id, operation_id, agent_dir,"
                " workspace_dir, sessions_dir, database_paths_json, cleanup_paths_json,"
                " created_at, cleanup_completed, delete_files, phase)"
                " VALUES (?,?, ?,?,?,?,?, ?,?,?,?)",
                (aid, "op-" + aid, "/agents/" + aid, "/ws/" + aid, "/sessions/" + aid,
                 "[]", "[]", NOW_MS, done, 1, phase))
        con.commit()
    finally:
        con.close()
    return db


def base_cfg(cron_jobs=None):
    return {
        "channels": {"telegram": {"enabled": True}},
        "agents": {"entries": {
            "main": {"name": "CEO"},
            TARGET: {"name": "Video", "model": "client-choice"},
            CLEAN: {"name": "Clean"},
            CFGCRON: {"name": "CfgCron"},
        }},
        "bindings": [
            {"agentId": "main", "match": {"channel": "telegram"}},
            {"agentId": TARGET, "match": {"channel": "buzz", "peer": {"id": "v1"}}},
        ],
        "cron": {"jobs": cron_jobs or []},
        "extra": {"keep": "me"},
    }


def telegram_cfg():
    # Live shape (read-only, 2026-12-13): accounts.<id>.{botToken,...}; the
    # agent<->account link is the binding match.accountId. No agentId on row.
    cfg = base_cfg()
    cfg["channels"]["telegram"] = {
        "enabled": True,
        "defaultAccount": "default",
        "accounts": {
            "default": {"botToken": LIVE_TOKEN, "dmPolicy": "pairing",
                        "allowFrom": ["42"]},
            TG_AGENT: {"botToken": TG_TOKEN, "name": "Dispatch Fake",
                       "enabled": True, "dmPolicy": "allowlist",
                       "allowFrom": ["42"], "groupPolicy": "allowlist"},
        },
    }
    cfg["agents"]["entries"][TG_AGENT] = {"name": "Dispatch Fake"}
    cfg["bindings"].append(
        {"agentId": TG_AGENT, "type": "route",
         "match": {"channel": "telegram", "accountId": TG_AGENT}})
    return cfg


def build_box(root, with_db=True, cfg_cron=False, telegram=False):
    root = Path(root)
    cfg = telegram_cfg() if telegram else base_cfg(
        cron_jobs=[{"id": "c1", "name": "cfg-on", "agent": CFGCRON, "enabled": True}] if cfg_cron else [])
    write_json(root / "openclaw.json", cfg)
    # Restorable twins carry the same entry+bindings (the Dec 10-11 lesson).
    write_json(str(root / "openclaw.json") + ".bak", cfg)
    write_json(str(root / "openclaw.json") + ".last-good", cfg)
    if with_db:
        make_db(root)
    for agent_id in ("main", TARGET, CLEAN, CFGCRON, TG_AGENT):
        folder = root / "agents" / agent_id
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "MEMORY.md").write_text("# %s memory\n" % agent_id, encoding="utf-8")
        (folder / "sessions").mkdir(exist_ok=True)
        (folder / "sessions" / "s1.json").write_text('{"agent": "%s"}\n' % agent_id, encoding="utf-8")
    return root


class RetireAgent(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="retire-agent-test-"))
        cls.bin = cls.tmp / "bin"
        cls.bin.mkdir()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def fresh(self, name, **kw):
        root = self.tmp / name / ".openclaw"
        return build_box(root, **kw)

    def run_cmd(self, root, *args):
        env = dict(os.environ)
        env["PATH"] = str(self.bin)
        for key in ("OPENCLAW_ROOT", "OC_ROOT", "OC_CONFIG"):
            env.pop(key, None)
        return subprocess.run(
            [sys.executable, "-I", str(SCRIPT), "--root", str(root)] + list(args),
            capture_output=True, text=True, env=env, timeout=60)

    def test_refuse_no_force_hashes_unchanged(self):
        root = self.fresh("refuse")
        before = sha_tree(root)
        proc = self.run_cmd(root, "--agent", TARGET)
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
        self.assertEqual(sha_tree(root), before)
        self.assertFalse((root / "agents-retired").exists())

    def test_clean_retire_without_force(self):
        root = self.fresh("clean")
        proc = self.run_cmd(root, "--agent", CLEAN)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        cfg = json.loads((root / "openclaw.json").read_text())
        self.assertNotIn(CLEAN, cfg["agents"]["entries"])
        self.assertFalse((root / "agents" / CLEAN).exists())
        self.assertTrue((root / "agents-retired" / CLEAN / "MEMORY.md").is_file())
        self.assertEqual(proc.stdout.count("--undo"), 1, proc.stdout)

    def test_forced_retire_then_undo_round_trip(self):
        root = self.fresh("forced")
        before = {k: v for k, v in sha_tree(root).items() if not k.endswith("openclaw.sqlite")}
        before_db = db_dump(root)
        folder_before = {k: v for k, v in sha_tree(root / "agents" / TARGET).items()}
        proc = self.run_cmd(root, "--agent", TARGET, "--force")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(proc.stdout.count("--undo"), 1, proc.stdout)
        # Folder moved intact (only retire artifacts added beside its files).
        archived = root / "agents-retired" / TARGET
        self.assertFalse((root / "agents" / TARGET).exists())
        got = {k: sha_tree(archived)[k] for k in folder_before}
        self.assertEqual(got, folder_before)
        receipt = json.loads((archived / "retire-receipt.json").read_text())
        self.assertEqual(receipt["agentId"], TARGET)
        self.assertEqual([j["id"] for j in receipt["cronJobsExported"]], ["j-target-on"])
        self.assertEqual(len(receipt["bindingsRemoved"]), 1)
        self.assertTrue((archived / "cron-jobs-export.json").is_file())
        # Every config copy scrubbed; journal row for target gone, main kept.
        for suffix in ("", ".bak", ".last-good"):
            cfg = json.loads(pathlib.Path(str(root / "openclaw.json") + suffix).read_text())
            self.assertNotIn(TARGET, cfg["agents"]["entries"], suffix)
            self.assertFalse([b for b in cfg["bindings"] if b.get("agentId") == TARGET], suffix)
        con = sqlite3.connect(str(root / "state" / "openclaw.sqlite"))
        try:
            rows = con.execute("SELECT agent_id FROM agent_deletion_journal ORDER BY agent_id").fetchall()
            cron = con.execute("SELECT job_id FROM cron_jobs ORDER BY sort_order").fetchall()
        finally:
            con.close()
        self.assertEqual(rows, [("main",)])
        self.assertEqual([r[0] for r in cron], ["j-main", "j-target-off"])
        # Second run refuses already-retired, nothing changes.
        mid = sha_tree(root)
        again = self.run_cmd(root, "--agent", TARGET, "--force")
        self.assertEqual(again.returncode, 2, again.stdout + again.stderr)
        self.assertEqual(sha_tree(root), mid)
        # Undo restores every file byte-for-byte and the DB rows exactly.
        undone = self.run_cmd(root, "--agent", TARGET, "--undo")
        self.assertEqual(undone.returncode, 0, undone.stdout + undone.stderr)
        after = {k: v for k, v in sha_tree(root).items()
                 if not k.endswith("openclaw.sqlite") and not k.startswith("agents-retired/")}
        self.assertEqual(after, before)
        self.assertTrue((root / "agents-retired" / TARGET / "retire-receipt.json").is_file())
        self.assertFalse((root / "agents-retired" / TARGET / "MEMORY.md").exists())
        self.assertEqual(db_dump(root), before_db)

    def test_missing_and_undo_not_retired(self):
        root = self.fresh("missing")
        before = sha_tree(root)
        proc = self.run_cmd(root, "--agent", "no-such-agent")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        proc = self.run_cmd(root, "--agent", "no-such-agent", "--undo")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertEqual(sha_tree(root), before)

    def test_config_cron_store(self):
        root = self.fresh("cfgcron", with_db=False, cfg_cron=True)
        before = sha_tree(root)
        proc = self.run_cmd(root, "--agent", CFGCRON)
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
        self.assertEqual(sha_tree(root), before)
        proc = self.run_cmd(root, "--agent", CFGCRON, "--force")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        cfg = json.loads((root / "openclaw.json").read_text())
        self.assertEqual(cfg["cron"]["jobs"], [])
        proc = self.run_cmd(root, "--agent", CFGCRON, "--undo")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        after = {k: v for k, v in sha_tree(root).items() if not k.startswith("agents-retired/")}
        self.assertEqual(after, before)
        self.assertTrue((root / "agents-retired" / CFGCRON / "retire-receipt.json").is_file())

    def test_telegram_account_refuses_without_force(self):
        root = self.fresh("tgrefuse", telegram=True)
        before = sha_tree(root)
        proc = self.run_cmd(root, "--agent", TG_AGENT)
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
        self.assertIn("telegram account", proc.stdout + proc.stderr)
        self.assertNotIn(TG_TOKEN, proc.stdout + proc.stderr)
        self.assertEqual(sha_tree(root), before)
        self.assertFalse((root / "agents-retired").exists())

    def test_telegram_account_forced_then_undo_shape(self):
        root = self.fresh("tgforced", telegram=True)
        live_before = None
        for suffix in ("", ".bak", ".last-good"):
            cfg0 = json.loads(pathlib.Path(str(root / "openclaw.json") + suffix).read_text())
            row = cfg0["channels"]["telegram"]["accounts"]["default"]
            live_before = row if live_before is None else live_before
            self.assertEqual(row, live_before, suffix)
        proc = self.run_cmd(root, "--agent", TG_AGENT, "--force")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertNotIn(TG_TOKEN, proc.stdout + proc.stderr)
        self.assertNotIn(LIVE_TOKEN, proc.stdout + proc.stderr)
        self.assertIn("gateway", (proc.stdout + proc.stderr).lower())
        # Only retiring account gone from every copy; live account + default intact.
        for suffix in ("", ".bak", ".last-good"):
            cfg = json.loads(pathlib.Path(str(root / "openclaw.json") + suffix).read_text())
            tg = cfg["channels"]["telegram"]
            self.assertNotIn(TG_AGENT, tg["accounts"], suffix)
            self.assertEqual(tg["accounts"]["default"], live_before, suffix)
            self.assertEqual(tg["defaultAccount"], "default", suffix)
            self.assertNotIn(TG_AGENT, cfg["agents"]["entries"], suffix)
            self.assertFalse([b for b in cfg["bindings"] if b.get("agentId") == TG_AGENT], suffix)
        archived = root / "agents-retired" / TG_AGENT
        receipt_text = (archived / "retire-receipt.json").read_text()
        self.assertNotIn(TG_TOKEN, receipt_text)
        self.assertNotIn(LIVE_TOKEN, receipt_text)
        receipt = json.loads(receipt_text)
        removed = receipt["telegramAccountsRemoved"]
        self.assertEqual([r["account"] for r in removed], [TG_AGENT])
        self.assertEqual(removed[0]["entry"]["botToken"], "REDACTED")
        self.assertEqual(removed[0]["entry"]["name"], "Dispatch Fake")
        self.assertIn("re-enter", receipt_text.lower())
        # Undo restores entry shape + bindings + entry; token placeholder stays
        # (operator must re-enter the real token) -- never the original value.
        undone = self.run_cmd(root, "--agent", TG_AGENT, "--undo")
        self.assertEqual(undone.returncode, 0, undone.stdout + undone.stderr)
        self.assertNotIn(TG_TOKEN, undone.stdout + undone.stderr)
        cfg = json.loads((root / "openclaw.json").read_text())
        tg = cfg["channels"]["telegram"]
        self.assertIn(TG_AGENT, tg["accounts"])
        self.assertEqual(tg["accounts"][TG_AGENT]["botToken"], "REDACTED")
        self.assertEqual(tg["accounts"][TG_AGENT]["name"], "Dispatch Fake")
        self.assertEqual(tg["accounts"]["default"], live_before)
        self.assertIn(TG_AGENT, cfg["agents"]["entries"])
        self.assertTrue([b for b in cfg["bindings"] if b.get("agentId") == TG_AGENT])

    def test_no_auto_path_guard(self):
        updater = (REPO / "update-skills.sh").read_text(errors="replace")
        converter = (REPO / "23-ai-workforce-blueprint/scripts/core-company-convert.py").read_text(errors="replace")
        self.assertNotIn("retire-agent", updater)
        self.assertNotIn("retire-agent", converter)


if __name__ == "__main__":
    unittest.main(verbosity=2)
